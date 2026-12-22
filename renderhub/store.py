"""Job queue: what has to be rendered, who is rendering it, and what each PC gets next."""
import contextlib
import datetime
import json
import math
import os
import re
import sqlite3
import threading
import time
import uuid

from .common import MAX_FRAMES, compact_frames, parse_frames, safe_name

OFFLINE_AFTER = 90        # seconds without contact before a PC's work is handed to others
LOST_AFTER = 25           # seconds before a task the PC does not know about is handed on
MAX_ATTEMPTS = 3          # tries per frame before it is marked failed
WORKER_STRIKES = 2        # failed runs in a row before a PC is kept off a render
TRY_AGAIN = 180           # seconds until a PC that could not reach the shared folder tries that render again
MAX_TRIES = 40            # so often, which is two hours. After that the PC is left out
KEEP_JOBS = 200           # the dashboard lists this many renders. Older finished ones are forgotten
KEEP_THUMBS = 600         # previews per render. A long animation keeps every second one from then on
MAX_GAPS = 1000           # single frames in one go: Windows allows only so many characters in a command
HELPER_WAIT = 60          # seconds the lead PC waits for helpers to join one large still
TARGET_RUN = {"max": 480, "unreal": 720, "vantage": 300}   # seconds of work to hand out at a time
FIRST_RUN = {"max": 2, "unreal": 24, "vantage": 12}         # frames to hand out before a PC's speed is known
MIN_RUN = {"max": 1, "unreal": 8, "vantage": 4}
UNBROKEN = ("unreal", "vantage")           # these take one range of frames at a time, without gaps
PROGRAMS = {"max": "3ds Max", "unreal": "Unreal Engine", "vantage": "Vantage"}
SCENES = {"max": ".max", "unreal": ".uproject", "vantage": ".vrscene"}
MODES = {("max", "frames"), ("max", "views"), ("max", "strips"), ("max", "together"), ("unreal", "frames"),
         ("vantage", "frames"), ("vantage", "views")}
RENDERERS = ("vray", "vray_gpu", "corona")
OPTIONS = {"store": "", "lead": "", "limit_max": 0, "limit_vantage": 0, "keep_days": 14}
MAX_CELLS = 1500          # squares in the dashboard's frame map; longer animations are grouped
FULL_PATH = re.compile(r"^(\\\\[^\\]+\\[^\\]+|[A-Za-z]:\\|/)")
STALL_MINUTES = {"frames": 120, "views": 720, "strips": 720, "together": 1440}   # a large still can take hours

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS workers(id TEXT PRIMARY KEY, name TEXT, info TEXT DEFAULT '{}', stats TEXT DEFAULT '{}',
  enabled INT DEFAULT 1, idle_only INT DEFAULT 0, hours TEXT DEFAULT '', last_seen REAL DEFAULT 0, created REAL);
CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, kind TEXT, mode TEXT, params TEXT,
  priority INT DEFAULT 50, min_vram INT DEFAULT 0, status TEXT DEFAULT 'queued', note TEXT DEFAULT '',
  created REAL, started REAL, finished REAL);
CREATE TABLE IF NOT EXISTS units(job_id INT, idx INT, label TEXT, frame INT, seg INT DEFAULT 0, status TEXT DEFAULT 'pending',
  attempts INT DEFAULT 0, worker_id TEXT, task_id TEXT, seconds REAL, file TEXT, error TEXT, PRIMARY KEY(job_id, idx));
CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, job_id INT, worker_id TEXT, role TEXT, units TEXT, status TEXT,
  started REAL, finished REAL, progress REAL DEFAULT 0, message TEXT DEFAULT '', error TEXT DEFAULT '', device TEXT DEFAULT 'gpu');
CREATE TABLE IF NOT EXISTS blocks(job_id INT, worker_id TEXT, reason TEXT, until REAL, tries INT DEFAULT 0, PRIMARY KEY(job_id, worker_id));
CREATE TABLE IF NOT EXISTS thumbs(job_id INT, idx INT, ts REAL, PRIMARY KEY(job_id, idx));
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, level TEXT, text TEXT);
CREATE INDEX IF NOT EXISTS u_status ON units(job_id, status);
CREATE INDEX IF NOT EXISTS t_status ON tasks(status);
CREATE INDEX IF NOT EXISTS t_job ON tasks(job_id);
CREATE INDEX IF NOT EXISTS p_time ON thumbs(job_id, ts);
"""


CARD = {"name": "", "total": 0.0, "driver": "", "used": 0.0, "load": 0.0, "temp": 0.0, "power": 0.0}
DONE = [{"idx": 0, "seconds": 0.0, "file": ""}]
SYNC = {"name": "", "run": "", "ready": False, "task": {"id": "", "progress": 0.0, "message": "", "done": DONE},
        "info": {"gpus": [CARD], "vram": 0, "ram": 0, "cores": 0, "version": "", "software": {"*": [""]}, "helpers": [""], "checked": {"*": False}, "demo": False},
        "stats": {"gpus": [CARD], "cpu": 0.0, "idle": False}}
FINISH = {"id": "", "status": "", "reason": "", "error": "", "done": DONE}


class UserError(Exception):
    pass


def shaped(value, like):
    """What a PC sends, put into the expected shape, so that one confused PC can't break the dashboard for everyone."""
    if isinstance(like, dict):
        value = value if isinstance(value, dict) else {}
        if "*" in like:
            return {str(k)[:60]: shaped(v, like["*"]) for k, v in list(value.items())[:50]}
        return {k: shaped(value.get(k), v) for k, v in like.items()}
    if isinstance(like, list):
        return [shaped(v, like[0]) for v in value[:5000]] if isinstance(value, list) else []
    if isinstance(like, bool):
        return bool(value)
    if isinstance(like, str):
        return value[:1000] if isinstance(value, str) else ""
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else None


def within_hours(hours, now=None):
    """hours is '' (always) or 'HH:MM-HH:MM', which may run past midnight."""
    if not hours:
        return True
    a, b = hours.split("-")
    now = now or datetime.datetime.now().strftime("%H:%M")
    return a <= now < b if a <= b else (now >= a or now < b)


class Store:
    def __init__(self, path):
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        try:
            self.db.execute("PRAGMA journal_mode=WAL")
            if self.db.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError("The database is damaged.")
            self.db.executescript(SCHEMA)
            for table, column in (("tasks", "device TEXT DEFAULT 'gpu'"), ("blocks", "until REAL"), ("blocks", "tries INT DEFAULT 0")):    # made by an earlier version
                if column.split()[0] not in [c["name"] for c in self.db.execute("PRAGMA table_info(%s)" % table)]:
                    self.db.execute("ALTER TABLE %s ADD COLUMN %s" % (table, column))
            self.db.execute("UPDATE units SET status='pending', task_id=NULL WHERE status='leased' AND NOT EXISTS "
                            "(SELECT 1 FROM tasks t WHERE t.id=units.task_id AND t.status='running')")
        except sqlite3.Error:
            self.db.close()
            raise
        self.born = time.time()
        self.tallies = {}               # {render: ({state: pictures}, {PC: [pictures, seconds, pictures with a time]})}, counted once and then kept up to date
        self.runs = {}                  # {PC: the programs that reported under this name}, to notice two PCs with one identity
        self.helper_wait = {}
        self.local_copies = None        # folder for scene copies while only this PC may connect

    # -- small helpers -------------------------------------------------
    @contextlib.contextmanager
    def whole(self):
        """Everything in here is saved in one piece or not at all, so a power cut leaves nothing half done."""
        with self.lock:
            if self.db.in_transaction:
                yield
                return
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield
                self.db.execute("COMMIT")
            except BaseException:
                self.tallies.clear()
                if self.db.in_transaction:
                    self.db.execute("ROLLBACK")
                raise

    def copy_to(self, path):
        """A spare copy of the whole database, made while it is in use."""
        spare = sqlite3.connect(path + ".new")
        try:
            with self.lock:
                self.db.backup(spare)
        finally:
            spare.close()
        os.replace(path + ".new", path)

    def q(self, sql, *args):
        with self.lock:                             # here, so that no caller can forget it: SQLite may crash when two threads use it at once
            return self.db.execute(sql, args).fetchall()

    def one(self, sql, *args):
        with self.lock:
            return self.db.execute(sql, args).fetchone()

    def run(self, sql, *args):
        with self.lock:
            return self.db.execute(sql, args)

    def setting(self, key, default=None):
        with self.lock:
            row = self.one("SELECT value FROM settings WHERE key=?", key)
            return json.loads(row["value"]) if row else default

    def set_setting(self, key, value):
        with self.lock:
            self.run("INSERT OR REPLACE INTO settings VALUES(?,?)", key, json.dumps(value))

    def options(self):
        return dict(OPTIONS, **(self.setting("options") or {}))

    def set_options(self, d):
        o = self.options()
        if "store" in d:
            o["store"] = str(d["store"] or "").strip().rstrip("\\/")
            if o["store"] and (not FULL_PATH.match(o["store"]) or '"' in o["store"]):
                raise UserError("Give the full path of the folder, for example \\\\NAS\\RenderHub.")
        if "lead" in d:
            o["lead"] = str(d["lead"] or "")
            if o["lead"] and not self.one("SELECT 1 FROM workers WHERE id=?", o["lead"]):
                raise UserError("That PC is no longer in the farm.")
        for key, high in (("limit_max", 999), ("limit_vantage", 999), ("keep_days", 365)):
            if key in d:
                try:
                    o[key] = int(d[key] or 0)
                except (TypeError, ValueError, OverflowError):
                    raise UserError("Licences and days have to be whole numbers.")
                if not 0 <= o[key] <= high:
                    raise UserError("That number has to be between 0 and %d." % high)
        self.set_setting("options", o)
        return o

    def event(self, text, level="info"):
        self.run("INSERT INTO events(ts,level,text) VALUES(?,?,?)", time.time(), level, text)
        self.run("DELETE FROM events WHERE id < (SELECT MAX(id) FROM events) - 500")

    def worker_name(self, wid):
        row = self.one("SELECT name FROM workers WHERE id=?", wid)
        return row["name"] if row else "a removed PC"

    # -- creating renders ----------------------------------------------
    def create_job(self, d):
        kind, mode = str(d.get("kind")), str(d.get("mode"))
        if (kind, mode) not in MODES:
            raise UserError("Choose what to render.")
        p = {k: str(d.get(k) or "").strip() for k in
             ("scene", "output", "format", "camera", "version", "map", "sequence", "preset", "renderer")}
        for key, value in p.items():
            if re.search(r'["\x00-\x1f]', value):
                raise UserError("Quotation marks and line breaks are not allowed in the %s field." % key)
        name = re.sub(r"[\x00-\x1f]+", " ", str(d.get("name") or "")).strip()[:80]
        if not name:
            raise UserError("Give the render a name.")
        ext = SCENES[kind]
        if not p["scene"].lower().endswith(ext):
            raise UserError("The %s has to be a %s file." % ("project" if kind == "unreal" else "scene", ext))
        for key, what in (("scene", "scene"), ("output", "output folder")):
            if not FULL_PATH.match(p[key]):
                raise UserError("Give the full path of the %s, for example \\\\SERVER\\Projects\\..." % what)
        p["format"] = p["format"].lower().lstrip(".") or "exr"
        if p["format"] not in ("exr", "png", "jpg", "tif", "tga"):
            raise UserError("Choose EXR, PNG, JPG, TIF or TGA.")
        try:
            for key, low, high in (("width", 0, 32768), ("height", 0, 32768), ("chunk", 0, 5000), ("min_vram", 0, 1024), ("min_ram", 0, 4096),
                                   ("priority", 0, 100), ("strips", 2, 64), ("overlap", 0, 512),
                                   ("frame", 0, 10 ** 7), ("timeout", 5, 2880)):
                if key in ("strips", "overlap") and mode != "strips":
                    continue
                default = {"priority": 50, "strips": 10, "overlap": 16, "timeout": STALL_MINUTES[mode]}.get(key, 0)
                value = d.get(key)
                value = default if value in (None, "") else int(value)
                if not low <= value <= high:
                    raise UserError("The value for %s has to be between %d and %d." % (key.replace("_", " "), low, high))
                p[key] = value
        except (TypeError, ValueError, OverflowError):
            raise UserError("Sizes, frames and memory have to be whole numbers.")
        if bool(p["width"]) != bool(p["height"]):
            raise UserError("Enter both width and height, or leave both empty to use the scene's size.")
        p["skip_existing"] = bool(d.get("skip_existing"))
        p["whole_ranges"] = bool(d.get("whole_ranges"))
        p["local_copy"] = bool(d.get("local_copy"))
        p["processor"] = kind == "max" and bool(d.get("processor"))     # small cards: use the processor instead
        p["stem"] = safe_name(d.get("stem") or name)
        for key in ("names", "scenes", "copy", "folder", "who"):        # only filled in by the panel in 3ds Max
            if d.get(key):
                p[key] = d[key]

        units = []  # (label, frame, seg)
        if mode == "frames":
            try:
                ranges = parse_frames(d.get("frames") or "")
            except ValueError as e:
                raise UserError(str(e))
            p["frames"] = ", ".join(str(r[0]) if len(r) == 1 else "%d-%d%s" % (r[0], r[-1], "x%d" % (r[1] - r[0]) if r[1] - r[0] > 1 else "")
                                    for r in ranges)
            units = [(str(f), f, s) for s, r in enumerate(ranges) for f in r]
        elif mode == "views":
            cams = []
            for line in re.split(r"[\r\n]+", str(d.get("cameras") or "")):
                line = line.strip()
                if line and line not in cams:
                    if '"' in line:
                        raise UserError("Quotation marks are not allowed in camera names.")
                    cams.append(line)
            if not cams:
                raise UserError("Enter the camera names, one per line.")
            named = d.get("names") or {}                    # the panel gives every camera a file name of its own
            if len({(named.get(c) or safe_name(c)).lower() for c in cams}) != len(cams):
                raise UserError("Two camera names would give the same file name. Rename one of them.")
            units = [(c, p["frame"], 0) for c in cams]
        elif mode == "strips":
            units = [("Strip %d" % (i + 1), i + 1, 0) for i in range(p["strips"])] + [("Join strips", None, 1)]
        elif mode == "together":
            with self.lock:
                if not self.one("SELECT 1 FROM workers WHERE id=?", str(d.get("lead") or "")):
                    raise UserError("Choose the PC that leads the render.")
            if p["renderer"] not in RENDERERS:
                raise UserError("Choose the renderer the scene uses.")
            p["lead"] = d["lead"]
            units = [("Image", p["frame"], 0)]
        if kind == "unreal":
            for key, what in (("map", "map"), ("sequence", "Level Sequence"), ("preset", "Movie Render Queue preset")):
                if not re.match(r"^/Game/[^\s'?*]+$", p[key]):
                    raise UserError("Give the %s as an Unreal path that starts with /Game/ and has no spaces." % what)
        elif kind == "max" and not p["version"]:
            raise UserError("Choose the 3ds Max version.")
        with self.whole():
            jid = self.run("INSERT INTO jobs(name,kind,mode,params,priority,min_vram,created) VALUES(?,?,?,?,?,?,?)",
                           name, kind, mode, json.dumps(p), p["priority"], p["min_vram"], time.time()).lastrowid
            self.db.executemany("INSERT INTO units(job_id,idx,label,frame,seg) VALUES(?,?,?,?,?)",
                                [(jid, i, l, f, s) for i, (l, f, s) in enumerate(units)])
            self.event("%s was added to the queue." % name)
            return jid

    # -- actions from the dashboard --------------------------------------
    def job_action(self, jid, action, value=None):
        with self.whole():
            job = self.one("SELECT * FROM jobs WHERE id=?", jid)
            if not job:
                raise UserError("That render no longer exists.")
            if action == "pause" and job["status"] in ("queued", "running"):
                self.run("UPDATE jobs SET status='paused' WHERE id=?", jid)
            elif action == "resume" and job["status"] == "paused":
                self.run("UPDATE jobs SET status='queued' WHERE id=?", jid)
            elif action == "cancel" and job["status"] in ("queued", "running", "paused"):
                self.run("UPDATE jobs SET status='cancelled', finished=? WHERE id=?", time.time(), jid)
                self.run("UPDATE tasks SET status='cancelled', finished=? WHERE job_id=? AND status='running'", time.time(), jid)
                self.run("UPDATE units SET status='pending', task_id=NULL WHERE job_id=? AND status='leased'", jid)
                self.tallies.pop(jid, None)
                self.event("%s was cancelled." % job["name"])
            elif action == "retry" and job["status"] in ("failed", "cancelled"):
                if json.loads(job["params"]).get("copy_deleted"):
                    raise UserError("The copy of this scene was deleted to save space. Render it again from 3ds Max.")
                self.run("UPDATE units SET status='pending', attempts=0, error=NULL WHERE job_id=? AND status!='done'", jid)
                self.tallies.pop(jid, None)
                self.run("DELETE FROM blocks WHERE job_id=?", jid)
                self.run("UPDATE jobs SET status='queued', finished=NULL, note='' WHERE id=?", jid)
                self.helper_wait.pop(jid, None)
                self.event("%s was put back in the queue." % job["name"])
            elif action == "priority":
                try:
                    value = max(0, min(100, int(value)))
                except (TypeError, ValueError, OverflowError):
                    raise UserError("The priority has to be a number from 0 to 100.")
                self.run("UPDATE jobs SET priority=? WHERE id=?", value, jid)
            elif action == "delete" and job["status"] in ("done", "failed", "cancelled"):
                self.forget(jid)
            else:
                raise UserError("That can't be done while the render is %s." % job["status"])

    def forget(self, jid):
        for table in ("units", "tasks", "blocks", "thumbs"):
            self.run("DELETE FROM %s WHERE job_id=?" % table, jid)
        self.run("DELETE FROM jobs WHERE id=?", jid)
        self.tallies.pop(jid, None)

    def forget_old(self):
        """Finished renders that the dashboard has no room for any more. Their pictures stay where they are."""
        with self.whole():
            for j in self.q("SELECT id FROM jobs WHERE status IN ('done','failed','cancelled') ORDER BY finished DESC LIMIT -1 OFFSET ?", KEEP_JOBS):
                self.forget(j["id"])

    def worker_action(self, wid, d):
        with self.whole():
            if not self.one("SELECT 1 FROM workers WHERE id=?", wid):
                raise UserError("That PC is no longer in the farm.")
            if d.get("remove"):
                self.requeue_worker(wid, "The PC was removed.")
                self.run("DELETE FROM workers WHERE id=?", wid)
                return
            if "enabled" in d:
                self.run("UPDATE workers SET enabled=? WHERE id=?", int(bool(d["enabled"])), wid)
            if "idle_only" in d:
                self.run("UPDATE workers SET idle_only=? WHERE id=?", int(bool(d["idle_only"])), wid)
            if "hours" in d:
                hours = str(d["hours"] or "").replace(" ", "")
                if hours and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d", hours):
                    raise UserError("Write the hours like 19:00-08:00, or leave them empty.")
                self.run("UPDATE workers SET hours=? WHERE id=?", hours, wid)

    # -- talking to the PCs ----------------------------------------------
    def sync(self, wid, d):
        """A PC reports in. Returns its next task, if any, and whether to stop the current one."""
        d = shaped(d, SYNC)
        with self.whole():
            now = time.time()
            row = self.one("SELECT * FROM workers WHERE id=?", wid)
            name = d["name"][:60] or "PC"
            if d["run"]:
                seen = self.runs.setdefault(wid, [])
                if d["run"] in seen[:-1]:           # another program has used this identity since, and yet this one is still there
                    self.event("%s carried the same identity as another PC, as happens when one is copied from the other. It gets its own now." % name)
                    return {"task": None, "stop": True, "idle_only": False, "twin": True}
                if d["run"] not in seen:
                    seen.append(d["run"])
                    del seen[:-10]
            if not row:
                self.run("INSERT INTO workers(id,name,created) VALUES(?,?,?)", wid, name, now)
                self.event("%s joined the farm." % name)
            elif now - row["last_seen"] > OFFLINE_AFTER and row["last_seen"]:
                self.event("%s is back online." % name)
            self.run("UPDATE workers SET name=?, info=?, stats=?, last_seen=? WHERE id=?",
                     name, json.dumps(d["info"]), json.dumps(d["stats"]), now, wid)
            current = d["task"]
            tid = current["id"]
            for t in self.q("SELECT * FROM tasks WHERE worker_id=? AND status='running'", wid):
                if t["id"] != tid and now - t["started"] > LOST_AFTER:
                    self.lose_task(t, "The PC restarted during the render.")
            stop = False
            if tid:
                t = self.one("SELECT t.*, j.status AS jstatus FROM tasks t LEFT JOIN jobs j ON j.id=t.job_id WHERE t.id=? AND t.worker_id=?", tid, wid)
                if t:
                    self.mark_done(t, current["done"])          # finished pictures count in any case
                if not t or t["jstatus"] not in ("queued", "running", "paused") or not (t["status"] == "running" or t["status"] == "lost" and self.take_back(t, name)):
                    stop = True
                else:
                    self.run("UPDATE tasks SET progress=?, message=? WHERE id=?", current["progress"] or 0, current["message"][:200] or "Rendering", tid)
                    if t["role"] == "helper":
                        stop = t["jstatus"] == "paused" or not self.one(
                            "SELECT 1 FROM units WHERE job_id=? AND status IN ('pending','leased')", t["job_id"])
                if t:
                    self.settle(t["job_id"])
            self.check_offline(now)
            task = None
            if d["ready"] and not tid:
                task = self.claim(wid)
            w = self.one("SELECT * FROM workers WHERE id=?", wid)
            return {"task": task, "stop": stop, "idle_only": bool(w["idle_only"])}

    def take_back(self, t, name):
        """The PC was only out of touch and still renders its part. It goes on, unless somebody else has started on it by now."""
        rows = self.q("SELECT * FROM units WHERE job_id=? AND idx IN (SELECT value FROM json_each(?)) ORDER BY idx", t["job_id"], t["units"])
        if any(u["status"] == "leased" or u["status"] == "done" and u["task_id"] != t["id"] for u in rows):
            return False
        for n, u in enumerate(u for u in rows if u["status"] != "done"):
            self.run("UPDATE units SET status='leased', task_id=?, worker_id=?, error=NULL, attempts=? WHERE job_id=? AND idx=?",
                     t["id"], t["worker_id"], max(0, u["attempts"] - (n == 0 and bool(t["message"]))), t["job_id"], u["idx"])
        self.tallies.pop(t["job_id"], None)
        self.run("UPDATE tasks SET status='running', finished=NULL, error='' WHERE id=?", t["id"])
        self.event("%s was only out of touch and goes on with its part." % name)
        return True

    def check_offline(self, now):
        if now - self.born < OFFLINE_AFTER:         # the controller itself was away, so give everyone the time to report in
            return
        for w in self.q("SELECT DISTINCT w.* FROM workers w JOIN tasks t ON t.worker_id=w.id AND t.status='running' "
                        "WHERE w.last_seen<?", now - OFFLINE_AFTER):
            self.event("%s stopped responding. Its work goes to the other PCs." % w["name"], "warning")
            self.requeue_worker(w["id"], "The PC stopped responding.")

    def requeue_worker(self, wid, why):
        for t in self.q("SELECT * FROM tasks WHERE worker_id=? AND status='running'", wid):
            self.lose_task(t, why)

    def lose_task(self, t, why):
        self.run("UPDATE tasks SET status='lost', finished=?, error=? WHERE id=?", time.time(), why, t["id"])
        self.release(t, why, charge=bool(t["message"]))     # without one, the PC never even got the task
        self.settle(t["job_id"])

    def release(self, t, why, charge):
        """Give unfinished frames back. Only the frame being rendered counts as a failed try."""
        left = self.q("SELECT * FROM units WHERE job_id=? AND task_id=? AND status='leased' ORDER BY idx", t["job_id"], t["id"])
        for n, u in enumerate(left):
            attempts = u["attempts"] + (1 if charge and n == 0 else 0)
            status = "failed" if attempts >= MAX_ATTEMPTS else "pending"
            self.run("UPDATE units SET status=?, attempts=?, error=?, task_id=NULL WHERE job_id=? AND idx=?",
                     status, attempts, why[:500] if attempts else None, u["job_id"], u["idx"])
            self.moved(t["job_id"], "leased", status)

    def mark_done(self, t, done):
        """done: [{idx, seconds, file}]"""
        for u in done:
            old = self.one("SELECT status FROM units WHERE job_id=? AND idx=?", t["job_id"], u["idx"])
            if not old or old["status"] == "done":
                continue
            self.run("UPDATE units SET status='done', worker_id=?, seconds=?, file=?, error=NULL, task_id=? WHERE job_id=? AND idx=?",
                     t["worker_id"], u["seconds"], u["file"] or None, t["id"], t["job_id"], u["idx"])
            self.moved(t["job_id"], old["status"], "done", t["worker_id"], u["seconds"])

    # -- counting ----------------------------------------------------------
    def tally(self, jid):
        """({state: pictures}, {PC: [pictures, seconds, pictures with a time]}) of one render."""
        if jid not in self.tallies:
            self.tallies[jid] = (
                {r["status"]: r["n"] for r in self.q("SELECT status, COUNT(*) n FROM units WHERE job_id=? GROUP BY status", jid)},
                {r["worker_id"]: [r["n"], r["s"], r["t"]] for r in self.q(
                    "SELECT worker_id, COUNT(*) n, TOTAL(MAX(seconds,0)) s, TOTAL(seconds>0) t FROM units WHERE job_id=? AND status='done' GROUP BY worker_id", jid)})
        return self.tallies[jid]

    def moved(self, jid, old, new, wid=None, seconds=None):
        """One picture went from one state to another."""
        if jid not in self.tallies:
            return
        states, pcs = self.tallies[jid]
        states[old] = states.get(old, 0) - 1
        states[new] = states.get(new, 0) + 1
        if new == "done":
            mine, timed = pcs.setdefault(wid, [0, 0, 0]), (seconds or 0) > 0
            mine[0] += 1
            mine[1] += seconds if timed else 0
            mine[2] += timed

    def finish(self, wid, d):
        d = shaped(d, FINISH)
        with self.whole():
            t = self.one("SELECT * FROM tasks WHERE id=? AND worker_id=?", d["id"], wid)
            job = t and self.one("SELECT * FROM jobs WHERE id=?", t["job_id"])
            if not job:
                return
            self.mark_done(t, d["done"])     # finished files count even if the task was handed on
            if d["status"] == "more" or t["status"] != "running":       # "more": so many pictures that they come in several messages
                self.settle(t["job_id"])
                return
            status, error = d["status"] if d["status"] in ("done", "cancelled") else "failed", d["error"]
            self.run("UPDATE tasks SET status=?, finished=?, error=?, progress=? WHERE id=?",
                     status, time.time(), error, 1 if status == "done" else t["progress"], t["id"])
            name = self.worker_name(wid)
            active = job["status"] in ("queued", "running", "paused")
            if status == "failed" and active:
                reason, line = d["reason"], error.splitlines()[0] if error.strip() else ""
                if reason == "reach":                                   # the NAS is away: nobody's fault, and it may be back soon
                    if not self.blocked(job["id"]):
                        self.event("%s has to wait. %s: %s" % (job["name"], name, line), "warning")
                    self.block(job["id"], wid, error, TRY_AGAIN)
                    self.release(t, error, charge=False)
                    return self.settle(t["job_id"])
                self.event("%s: %s could not finish its part. %s" % (job["name"], name, line), "error")
                if reason == "memory" and t["device"] == "gpu":
                    self.raise_memory(job, wid)
                    self.release(t, error, charge=False)
                elif reason == "setup":
                    self.block(job["id"], wid, error)
                    self.release(t, error, charge=False)
                else:
                    self.release(t, error, charge=True)
                    recent = self.q("SELECT status FROM tasks WHERE job_id=? AND worker_id=? AND status IN ('done','failed') "
                                    "ORDER BY finished DESC LIMIT ?", job["id"], wid, WORKER_STRIKES)
                    if len(recent) == WORKER_STRIKES and all(r["status"] == "failed" for r in recent):
                        self.block(job["id"], wid, error)
            else:
                self.release(t, error or "Stopped.", charge=False)
                if status == "done":
                    self.run("DELETE FROM blocks WHERE job_id=? AND worker_id=? AND until IS NOT NULL", job["id"], wid)
            self.settle(t["job_id"])

    def block(self, jid, wid, reason, pause=None):
        """Keeps this PC off a render: for good, or with a pause in seconds until it tries again."""
        old = self.one("SELECT tries FROM blocks WHERE job_id=? AND worker_id=?", jid, wid)
        tries = (old["tries"] if old else 0) + 1
        self.run("INSERT OR REPLACE INTO blocks(job_id,worker_id,reason,until,tries) VALUES(?,?,?,?,?)", jid, wid, reason[:500],
                 time.time() + pause if pause and tries < MAX_TRIES else None, tries)

    def blocked(self, jid):
        """{PC: block} for the PCs that are kept off this render right now."""
        return {b["worker_id"]: b for b in self.q("SELECT * FROM blocks WHERE job_id=? AND (until IS NULL OR until>?)", jid, time.time())}

    def raise_memory(self, job, wid):
        """The scene did not fit on this card: from now on only offer the render to bigger ones."""
        mine = self.vram(self.one("SELECT * FROM workers WHERE id=?", wid))
        if json.loads(job["params"]).get("processor") and mine:
            self.run("UPDATE jobs SET min_vram=MAX(min_vram,?) WHERE id=?", mine + 1, job["id"])
            self.event("%s does not fit in %d GB. PCs with cards that size now render it on the processor." % (job["name"], mine), "warning")
            return
        bigger = [w for w in self.q("SELECT * FROM workers") if self.vram(w) > mine]
        self.block(job["id"], wid, "The scene does not fit in this card's memory.")
        if mine and bigger:
            self.run("UPDATE jobs SET min_vram=MAX(min_vram,?) WHERE id=?", mine + 1, job["id"])
            self.event("%s does not fit in %d GB. Only cards with more memory will render it now." % (job["name"], mine), "warning")

    def settle(self, jid):
        """Close the render once nothing is left to do."""
        job = self.one("SELECT * FROM jobs WHERE id=?", jid)
        if not job or job["status"] not in ("queued", "running", "paused"):
            return
        c = dict(self.tally(jid)[0])
        if job["mode"] == "strips" and c.get("failed") and self.one(
                "SELECT 1 FROM units WHERE job_id=? AND seg=0 AND status='failed'", jid) and not c.get("leased"):
            left = self.one("SELECT COUNT(*) n FROM units WHERE job_id=? AND seg=0 AND status='pending'", jid)["n"]
            if not left:   # joining makes no sense with a strip missing
                c.pop("pending", None)
        if c.get("pending") or c.get("leased"):
            if c.get("pending") and not c.get("leased") and self.everyone_blocked(job):
                self.close(job, "failed", "Every PC that could render this has failed. Open the log to see why.")
            return
        if c.get("failed"):
            self.close(job, "failed", "%d of %d parts failed." % (c["failed"], sum(c.values())))
        else:
            self.close(job, "done", "")

    def close(self, job, status, note):
        self.run("UPDATE jobs SET status=?, note=?, finished=? WHERE id=?", status, note, time.time(), job["id"])
        self.helper_wait.pop(job["id"], None)
        self.event("%s is finished." % job["name"] if status == "done" else "%s stopped: %s" % (job["name"], note),
                   "good" if status == "done" else "error")

    def everyone_blocked(self, job):
        blocked = {w for w, b in self.blocked(job["id"]).items() if b["until"] is None}
        able = [w for w in self.q("SELECT * FROM workers") if not self.unfit(job, w)]
        return bool(blocked) and not [w for w in able if w["id"] not in blocked]

    # -- deciding who renders what ---------------------------------------
    @staticmethod
    def vram(w):
        return int(json.loads(w["info"] or "{}").get("vram") or 0) if w else 0

    def unfit(self, job, w):
        """Why this PC can never take this render, or None."""
        info, p = json.loads(w["info"] or "{}"), json.loads(job["params"])
        versions = (info.get("software") or {}).get(job["kind"]) or []
        soft = PROGRAMS[job["kind"]]
        if not versions:
            return "%s is not installed" % soft
        if job["kind"] == "vantage" and not (info.get("checked") or {}).get("vantage"):
            return "Vantage has not passed Check this PC yet"
        if p.get("version") and p["version"] not in versions:
            return "%s %s is not installed" % (soft, p["version"])
        if self.device(job, w) == "cpu":
            if p.get("min_ram") and (info.get("ram") or 0) < p["min_ram"]:
                return "needs %d GB of graphics memory, or %d GB of RAM" % (job["min_vram"], p["min_ram"])
        elif job["min_vram"] and self.vram(w) < job["min_vram"]:
            return "needs %d GB of graphics memory" % job["min_vram"]
        return None

    def device(self, job, w):
        """V-Ray GPU can run the same engine on the processor, where the limit is normal RAM."""
        return "cpu" if json.loads(job["params"]).get("processor") and self.vram(w) < job["min_vram"] else "gpu"

    def available(self, w, now=None):
        return w["enabled"] and within_hours(w["hours"]) and (now or time.time()) - w["last_seen"] < OFFLINE_AFTER

    def claim(self, wid):
        w = self.one("SELECT * FROM workers WHERE id=?", wid)
        if not self.available(w):
            return None
        for job in self.q("SELECT * FROM jobs WHERE status IN ('queued','running') ORDER BY priority DESC, id"):
            if self.unfit(job, w) or wid in self.blocked(job["id"]):
                continue
            if self.licences_used_up(job["kind"], keep=self.lead_waits(job, wid)):
                continue
            if job["mode"] == "together":
                got = self.claim_together(job, w)
                if got == "wait":
                    return None
                if got:
                    return got
                continue
            units = self.pick_units(job, w)
            if units:
                return self.start_task(job, w, "join" if units[0]["label"] == "Join strips" else "render", units)
        return None

    def licences_used_up(self, kind, keep=0):
        """How many PCs may run this program at once is a setting, because each of them needs a licence."""
        limit = self.options().get("limit_" + kind) or 0
        return bool(limit) and self.one("SELECT COUNT(*) n FROM tasks t JOIN jobs j ON j.id=t.job_id WHERE t.status='running' AND j.kind=?",
                                        kind)["n"] >= limit - keep

    def lead_waits(self, job, wid):
        """1 when a helper asks before the leading PC has started: that PC's licence must stay free."""
        return int(job["mode"] == "together" and json.loads(job["params"])["lead"] != wid and
                   not self.one("SELECT 1 FROM tasks WHERE job_id=? AND role='lead' AND status='running'", job["id"]))

    def speeds(self, job):
        """Average seconds per picture for every PC that has finished one."""
        return {w: seconds / timed for w, (_, seconds, timed) in self.tally(job["id"])[1].items() if timed}

    def too_slow_for_the_rest(self, job, w):
        """Near the end, a slow PC would still be busy with its frame long after the others could have done it."""
        speeds = self.speeds(job)
        others = [r["worker_id"] for r in self.q(
            "SELECT DISTINCT worker_id FROM tasks WHERE job_id=? AND status='running' AND worker_id!=?", job["id"], w["id"])]
        rate = sum(1.0 / speeds[o] for o in others if o in speeds)
        if not rate:
            return False
        left = self.tally(job["id"])[0].get("pending", 0)
        if w["id"] in speeds:
            return speeds[w["id"]] > (left + len(others)) / rate
        return self.device(job, w) == "cpu" and left <= len(others)

    def pick_units(self, job, w):
        p = json.loads(job["params"])
        if self.too_slow_for_the_rest(job, w):
            return []
        if job["mode"] == "strips":
            row = self.one("SELECT * FROM units WHERE job_id=? AND seg=0 AND status='pending' ORDER BY idx LIMIT 1", job["id"])
            if not row and not self.one("SELECT 1 FROM units WHERE job_id=? AND seg=0 AND status!='done'", job["id"]):
                row = self.one("SELECT * FROM units WHERE job_id=? AND seg=1 AND status='pending'", job["id"])
            return [row] if row else []
        if job["mode"] == "views":
            return self.q("SELECT * FROM units WHERE job_id=? AND status='pending' ORDER BY idx LIMIT 1", job["id"])
        first = self.one("SELECT * FROM units WHERE job_id=? AND status='pending' ORDER BY idx LIMIT 1", job["id"])
        if not first:
            return []
        size = 10 ** 9 if p.get("whole_ranges") else p.get("chunk") or self.auto_size(job, w)
        rows = self.q("SELECT * FROM units WHERE job_id=? AND seg=? AND idx>=? AND status='pending' ORDER BY idx LIMIT ?",
                      job["id"], first["seg"], first["idx"], min(size, MAX_FRAMES))
        run, gaps = [rows[0]], 0
        for r in rows[1:]:                      # Unreal renders one unbroken range at a time
            gap = r["frame"] - run[-1]["frame"]
            gaps += gap != 1
            if r["idx"] != run[-1]["idx"] + 1 or gaps > (0 if job["kind"] in UNBROKEN else MAX_GAPS):
                break
            run.append(r)
        return run

    def auto_size(self, job, w):
        """Faster PCs get more frames, and the last frames are spread thin so nobody finishes late."""
        kind = job["kind"]
        speeds = self.speeds(job)
        mine = speeds.get(w["id"])
        size = max(1, int(TARGET_RUN[kind] / mine)) if mine else 1 if self.device(job, w) == "cpu" else FIRST_RUN[kind]
        left = self.tally(job["id"])[0].get("pending", 0)
        pcs = {x["id"] for x in self.q("SELECT * FROM workers") if self.available(x) and not self.unfit(job, x)} | {w["id"]}
        rates = {x: 1.0 / speeds[x] for x in pcs if x in speeds}
        usual = sum(rates.values()) / len(rates) if rates else 1.0     # stands in for PCs that have not finished a picture yet
        share = rates.get(w["id"], usual) / sum(rates.get(x, usual) for x in pcs)
        return max(MIN_RUN[kind], min(size, math.ceil(left * share)))

    def claim_together(self, job, w):
        """One large still rendered by several PCs at once through the renderer's own distributed rendering."""
        p = json.loads(job["params"])
        unit = self.one("SELECT * FROM units WHERE job_id=?", job["id"])
        helpers = self.q("SELECT * FROM tasks WHERE job_id=? AND role='helper' AND status='running'", job["id"])
        if w["id"] == p["lead"]:
            if unit["status"] != "pending":
                return None
            since = self.helper_wait.setdefault(job["id"], time.time())
            ready = [h for h in helpers if h["message"] == "Helping"]
            others = [x for x in self.q("SELECT * FROM workers WHERE id!=?", w["id"])
                      if self.available(x) and self.can_help(p, x) and not self.unfit(job, x)]
            limit = self.options()["limit_max"]
            wanted = min(len(others), limit - 1) if limit else len(others)
            if len(ready) < wanted and time.time() - since < HELPER_WAIT:
                return "wait"
            return self.start_task(job, w, "lead", [unit])
        if unit["status"] not in ("pending", "leased") or not self.can_help(p, w):
            return None
        lead = self.one("SELECT * FROM workers WHERE id=?", p["lead"])
        busy = self.one("SELECT 1 FROM tasks WHERE worker_id=? AND status='running' AND job_id!=?", p["lead"], job["id"])
        if not lead or not self.available(lead) or busy or p["lead"] in self.blocked(job["id"]):
            return None
        return self.start_task(job, w, "helper", [])

    @staticmethod
    def can_help(p, w):
        return p["renderer"] in (json.loads(w["info"] or "{}").get("helpers") or [])

    def start_task(self, job, w, role, units):
        tid, now, p = uuid.uuid4().hex, time.time(), json.loads(job["params"])
        idxs = [u["idx"] for u in units]
        device = self.device(job, w)
        self.run("INSERT INTO tasks(id,job_id,worker_id,role,units,status,started,device) VALUES(?,?,?,?,?,'running',?,?)",
                 tid, job["id"], w["id"], role, json.dumps(idxs), now, device)
        for i in idxs:
            self.run("UPDATE units SET status='leased', task_id=?, worker_id=? WHERE job_id=? AND idx=?", tid, w["id"], job["id"], i)
            self.moved(job["id"], "pending", "leased")
        self.run("UPDATE jobs SET status='running', started=COALESCE(started,?) WHERE id=?", now, job["id"])
        return {"id": tid, "job": job["id"], "name": job["name"], "kind": job["kind"], "mode": job["mode"], "role": role, "device": device,
                "params": p, "units": [{"idx": u["idx"], "label": u["label"], "frame": u["frame"]} for u in units]}

    # -- what the dashboard shows ----------------------------------------
    def state(self):
        with self.whole():
            now = time.time()
            self.check_offline(now)
            running = {}
            for t in self.q("SELECT t.*, j.name AS jname FROM tasks t JOIN jobs j ON j.id=t.job_id WHERE t.status='running'"):
                running[t["worker_id"]] = t
            workers = []
            for w in self.q("SELECT * FROM workers ORDER BY name COLLATE NOCASE"):
                t, stats = running.get(w["id"]), json.loads(w["stats"])
                online = now - w["last_seen"] < OFFLINE_AFTER
                state = ("offline" if not online else "rendering" if t else "off" if not w["enabled"] else
                         "scheduled" if not within_hours(w["hours"]) else
                         "in_use" if w["idle_only"] and not stats.get("idle") else "ready")
                workers.append({"id": w["id"], "name": w["name"], "info": json.loads(w["info"]), "stats": stats, "state": state,
                                "enabled": bool(w["enabled"]), "idle_only": bool(w["idle_only"]), "hours": w["hours"],
                                "last_seen": w["last_seen"],
                                "task": t and {"job": t["job_id"], "name": t["jname"], "what": self.describe(t),
                                               "progress": t["progress"], "message": t["message"], "started": t["started"], "device": t["device"]}})
            jobs = [self.job_view(j, now) for j in self.q(
                "SELECT * FROM jobs ORDER BY CASE status WHEN 'running' THEN 0 WHEN 'queued' THEN 1 WHEN 'paused' THEN 1 ELSE 2 END, "
                "CASE WHEN status IN ('running','queued','paused') THEN -priority ELSE -finished END, id LIMIT ?", KEEP_JOBS)]
            return {"now": now, "workers": workers, "jobs": jobs, "options": self.options(),
                    "events": [dict(e) for e in self.q("SELECT ts,level,text FROM events ORDER BY id DESC LIMIT 30")]}

    def describe(self, t):
        if t["role"] == "helper":
            return "helping"
        rows = self.q("SELECT label, frame FROM units WHERE job_id=? AND idx IN (SELECT value FROM json_each(?)) ORDER BY idx",
                      t["job_id"], t["units"])
        labels = [r["label"] for r in rows]
        if labels and all(l.isdigit() for l in labels):
            return ("frame " if len(labels) == 1 else "frames ") + compact_frames([int(l) for l in labels])
        return ", ".join(labels[:3])

    def job_view(self, j, now):
        c = self.tally(j["id"])[0]
        total, done = sum(c.values()), c.get("done", 0)
        view = {"id": j["id"], "name": j["name"], "kind": j["kind"], "mode": j["mode"], "status": j["status"], "note": j["note"],
                "priority": j["priority"], "min_vram": j["min_vram"], "created": j["created"], "started": j["started"],
                "finished": j["finished"], "total": total, "done": done, "active": c.get("leased", 0), "failed": c.get("failed", 0),
                "eta": None, "waiting": None, "pic": None}
        pic = self.one("SELECT idx, ts FROM thumbs WHERE job_id=? ORDER BY ts DESC LIMIT 1", j["id"])
        if pic:
            view["pic"] = [pic["idx"], round(pic["ts"], 2)]
        if j["status"] == "running" and done:
            speeds = self.speeds(j)
            rate = sum(1.0 / speeds[r["worker_id"]] for r in self.q("SELECT DISTINCT worker_id FROM tasks WHERE status='running' AND job_id=?", j["id"])
                       if r["worker_id"] in speeds)
            if rate:
                view["eta"] = (total - done - c.get("failed", 0)) / rate
        if j["status"] in ("queued", "running") and not c.get("leased"):
            view["waiting"] = self.why_waiting(j, now)
        return view

    def why_waiting(self, job, now):
        ws = self.q("SELECT * FROM workers")
        if not ws:
            return "No PC has joined the farm yet."
        fit = [w for w in ws if not self.unfit(job, w)]
        if not fit:
            reasons = [self.unfit(job, w) for w in ws]
            return "No PC can take this: %s." % max(set(reasons), key=reasons.count)
        if job["mode"] == "together":
            lead = self.one("SELECT * FROM workers WHERE id=?", json.loads(job["params"])["lead"])
            if not lead or not self.available(lead, now):
                return "Waiting for the lead PC%s to be online and switched on." % (" " + lead["name"] if lead else "")
            return "Waiting for %s and its helpers." % lead["name"]
        blocks, here = self.blocked(job["id"]), [w for w in fit if self.available(w, now)]
        if here and all(w["id"] in blocks for w in here):
            again = [blocks[w["id"]]["reason"] for w in here if blocks[w["id"]]["until"]]
            return "%s The PCs try again every few minutes." % again[0] if again else "%s could not render this. The other PCs that can are offline, switched off or outside their hours." % (
                here[0]["name"] if len(here) == 1 else "%d PCs" % len(here))
        if not here:
            return "The PCs that can render this are offline, switched off or outside their hours."
        if self.licences_used_up(job["kind"]):
            return "Waiting for a %s licence. All the ones you entered in Settings are in use." % PROGRAMS[job["kind"]]
        return "Waiting for a free PC."

    def job_detail(self, jid):
        with self.lock:
            j = self.one("SELECT * FROM jobs WHERE id=?", jid)
            if not j:
                raise UserError("That render no longer exists.")
            view = self.job_view(j, time.time())
            names = {w["id"]: w["name"] for w in self.q("SELECT id,name FROM workers")}
            view["params"] = {k: v for k, v in json.loads(j["params"]).items() if v not in ("", 0, False)}
            if "lead" in view["params"]:
                view["params"]["lead"] = names.get(view["params"]["lead"], "a removed PC")
            view["params"].pop("scenes", None)
            view["cells"], view["pics"] = self.cells(jid, view["total"], names)
            view["failures"] = [dict(r) for r in self.q("SELECT label, error FROM units WHERE job_id=? AND status='failed' ORDER BY idx LIMIT 50", jid)]
            view["speeds"] = [{"worker": names.get(w, "a removed PC"), "frames": n, "seconds": seconds / timed if timed else None}
                              for w, (n, seconds, timed) in sorted(self.tally(jid)[1].items(), key=lambda x: -x[1][0])]
            view["tasks"] = [{"id": t["id"], "worker": names.get(t["worker_id"], "a removed PC"), "what": self.describe(t), "status": t["status"], "device": t["device"],
                              "error": t["error"], "started": t["started"], "finished": t["finished"]} for t in self.q(
                "SELECT * FROM tasks WHERE job_id=? ORDER BY started DESC LIMIT 60", jid)]
            view["blocks"] = [{"worker": names.get(b["worker_id"], "a removed PC"), "reason": b["reason"]}
                              for b in self.blocked(jid).values()]
            return view

    def cells(self, jid, total, names):
        """The frame map: [[idx, label, state, PC, seconds, has a preview], ...] and its previews [[idx, label, time], ...]. Long animations are grouped."""
        step, out, pics = -(-total // MAX_CELLS) or 1, [], {}
        for r in self.q("SELECT t.idx, u.label, t.ts FROM thumbs t JOIN units u ON u.job_id=t.job_id AND u.idx=t.idx WHERE t.job_id=? ORDER BY t.ts", jid):
            pics[r["idx"] // step] = [r["idx"], r["label"], round(r["ts"], 2)]           # the newest one of each group
        ends = {r["idx"] // step: r["label"] for r in self.q(
            "SELECT idx, label FROM units WHERE job_id=? AND (idx % ?=? OR idx=?)", jid, step, step - 1, total - 1)} if step > 1 else {}
        for r in self.q("SELECT idx / ? AS part, MIN(idx) AS idx, label, worker_id, COUNT(*) n, TOTAL(status='failed') failed, TOTAL(status='leased') leased, "
                        "TOTAL(status='done') done, AVG(CASE WHEN seconds>0 THEN seconds END) seconds FROM units WHERE job_id=? GROUP BY part", step, jid):
            state = "failed" if r["failed"] else "leased" if r["leased"] else "done" if r["done"] == r["n"] else "pending"
            pic = pics.get(r["part"])
            out.append([pic[0] if pic else r["idx"], r["label"] if r["n"] == 1 else "%s-%s" % (r["label"], ends[r["part"]]), state,
                        names.get(r["worker_id"]) if state != "pending" else None, round(r["seconds"], 1) if r["seconds"] else None, bool(pic)])
        return out, sorted(pics.values())

    # -- small previews ---------------------------------------------------
    def may_add_thumb(self, wid, jid, idx):
        """True when this PC may add a preview for this picture."""
        with self.lock:
            return bool(self.one("SELECT 1 FROM tasks WHERE job_id=? AND worker_id=?", jid, wid) and
                        self.one("SELECT 1 FROM units WHERE job_id=? AND idx=?", jid, idx))

    def add_thumb(self, jid, idx):
        """Notes a new preview. Returns the ones that are no longer needed."""
        with self.whole():
            self.run("INSERT OR REPLACE INTO thumbs VALUES(?,?,?)", jid, idx, time.time())
            have = [r["idx"] for r in self.q("SELECT idx FROM thumbs WHERE job_id=? ORDER BY idx", jid)]
            gone = [i for i in have[1::2] if i != idx] if len(have) > KEEP_THUMBS else []
            for i in gone:
                self.run("DELETE FROM thumbs WHERE job_id=? AND idx=?", jid, i)
            return gone

    def unit_file(self, jid, idx=None):
        with self.lock:
            if idx is None:
                row = self.one("SELECT u.file FROM units u LEFT JOIN tasks t ON t.id=u.task_id WHERE u.job_id=? AND u.status='done' "
                               "AND u.file IS NOT NULL ORDER BY COALESCE(t.finished, 9e12) DESC, u.idx DESC LIMIT 1", jid)
            else:
                row = self.one("SELECT file FROM units WHERE job_id=? AND idx=?", jid, idx)
            return row["file"] if row else None
