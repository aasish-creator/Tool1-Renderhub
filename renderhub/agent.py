"""Runs on every render PC: reports the graphics card, asks for work and starts the render program."""
import argparse
import collections
import itertools
import json
import math
import os
import re
import secrets
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import uuid

from . import VERSION
from .bridges import BRIDGES
from .bridges.base import OutOfReach, SetupError, need_share, vray_env
from .common import open_log, same, sign_request, sign_response, write_file
from .thumbs import Previews

WINDOWS = os.name == "nt"
NO_WINDOW = 0x08000000
IDLE_MINUTES = 10
LINE, LOG = 2000, 400000       # characters: some programs print without end, and the controller takes 4 MB at most
PART = 1000                    # finished pictures in one message
GPU_MEMORY = re.compile(r"cuda_error_out_of_memory|optix_error\w*memory|out of (?:video|gpu|device) memory|"
                        r"(?:not enough|insufficient) (?:gpu|video) memory|(?:gpu|cuda|optix|device)\b.{0,60}out of memory", re.I)


# -- facts about this PC -------------------------------------------------
def gpus():
    """What nvidia-smi says about each card in this PC."""
    fields = ["name", "memory.total", "memory.used", "utilization.gpu", "temperature.gpu", "power.draw", "driver_version"]
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=" + ",".join(fields), "--format=csv,noheader,nounits"], timeout=10,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW if WINDOWS else 0).stdout.decode(errors="replace")
    except (OSError, subprocess.SubprocessError):
        return []

    def num(x):
        try:
            return float(x) if math.isfinite(float(x)) else None
        except ValueError:
            return None
    cards = []
    for line in out.splitlines():
        v = [x.strip() for x in line.split(",")]
        if len(v) == len(fields):
            cards.append({"name": v[0].replace("NVIDIA ", "").replace("GeForce ", ""), "total": num(v[1]), "used": num(v[2]),
                          "load": num(v[3]), "temp": num(v[4]), "power": num(v[5]), "driver": v[6]})
    return cards


class CpuLoad:
    def __init__(self):
        self.last = None

    def read(self):
        if not WINDOWS:
            return min(100.0, 100.0 * os.getloadavg()[0] / (os.cpu_count() or 1))
        import ctypes
        idle, kernel, user = ctypes.c_ulonglong(), ctypes.c_ulonglong(), ctypes.c_ulonglong()
        ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
        now, last = (idle.value, kernel.value + user.value), self.last
        self.last = now
        if not last or now[1] == last[1]:
            return None
        return 100.0 * (1 - (now[0] - last[0]) / (now[1] - last[1]))


def ram_gb():
    """Normal memory in this PC, rounded to whole GB."""
    if not WINDOWS:
        return round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2 ** 30)
    import ctypes

    class Status(ctypes.Structure):
        _fields_ = [("size", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
            (n, ctypes.c_ulonglong) for n in ("total", "free", "page_total", "page_free", "virtual_total", "virtual_free", "extended")]
    s = Status(ctypes.sizeof(Status))
    return round(s.total / 2 ** 30) if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)) else 0


def idle_seconds():
    """How long nobody has touched the mouse or keyboard."""
    if not WINDOWS:
        return 1e9
    import ctypes

    class Info(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint), ("time", ctypes.c_uint)]
    info = Info(ctypes.sizeof(Info), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return 0
    return ((ctypes.windll.kernel32.GetTickCount() - info.time) & 0xFFFFFFFF) / 1000.0


def keep_awake(on):
    """Windows must not go to sleep in the middle of a render. Lasts only while this thread asks for it."""
    if WINDOWS:
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001 if on else 0x80000000)


# -- running one task ------------------------------------------------------
def kill_tree(proc):
    if proc.poll() is not None:
        return
    try:
        if WINDOWS:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, creationflags=NO_WINDOW, timeout=30)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=30)
    except (OSError, subprocess.SubprocessError):
        try:
            proc.kill()
        except OSError:
            pass


def decode(line):
    """3ds Max scripts print UTF-16, everything else prints plain text. In UTF-16 the line break leaves a zero byte in front of the next line."""
    if line.count(b"\0") > len(line) // 4:
        line = line[line[:1] == b"\0":]
        line = line[:len(line) // 2 * 2].decode("utf-16-le", errors="replace")
    else:
        line = line.decode("utf-8", errors="replace")
    return line.replace("\0", "").rstrip()[:LINE]


def last_part(lines):
    """The end of a log, as much as fits in one message."""
    return "\n".join(lines)[-LOG:]


class Runner(threading.Thread):
    """Starts the render program for one task and watches the files it writes."""
    SCAN = 4.0

    def __init__(self, task, agent):
        super().__init__(daemon=True)
        self.task, self.agent = task, agent
        self.stop_flag = threading.Event()
        self.lock = threading.Lock()
        self.lines = collections.deque(maxlen=4000)
        self.done, self.told, self.progress, self.message = {}, set(), 0.0, "Starting"
        self.result = None      # set once, when the task is over
        self.temp = os.path.join(agent.home, "work", task["id"])

    def say(self, text):
        self.message = text
        self.lines.append("[Render Hub] " + text)

    def news(self):
        """Finished pictures that the controller has not heard of yet."""
        with self.lock:
            return list(itertools.islice((u for i, u in self.done.items() if i not in self.told), PART))

    def heard(self, news):
        self.told.update(u["idx"] for u in news)

    def report(self):
        return {"id": self.task["id"], "progress": self.progress, "message": self.message, "done": self.news()}

    def run(self):
        status, reason, error = "failed", None, ""
        keep_awake(True)
        try:
            if self.task["kind"] not in BRIDGES:
                raise SetupError("This PC has an older Render Hub that does not know this kind of render. Install it again.")
            os.makedirs(self.temp, exist_ok=True)
            if self.task["role"] == "helper":
                status, error = self.help_out()
            else:
                status, reason, error = self.render()
                if status == "failed" and not reason:           # was it the render, or did the shared folder disappear under it?
                    for path in (self.task["params"]["output"], self.task["params"]["scene"]):
                        need_share(path)
        except OutOfReach as e:
            reason, error = "reach", str(e)
        except SetupError as e:
            reason, error = "setup", str(e)
        except Exception as e:
            self.lines.append(traceback.format_exc())
            error = "Render Hub had a problem on this PC: %s" % e
        if error:
            self.lines.append("[Render Hub] " + error)
        shutil.rmtree(self.temp, ignore_errors=True)
        keep_awake(False)
        with self.lock:
            self.result = {"id": self.task["id"], "status": status, "reason": reason, "error": error,
                           "done": list(self.done.values()), "log": last_part(self.lines)}

    def start_program(self, cmd, env=None, cwd=None):
        for k, v in (env or {}).items():
            self.lines.append("[Render Hub] %s=%s" % (k, v))
        self.lines.append("[Render Hub] " + (cmd if isinstance(cmd, str) else subprocess.list2cmdline(cmd)))
        if isinstance(cmd, str) and not WINDOWS:
            cmd = shlex.split(cmd)
        extra = {"creationflags": NO_WINDOW | 0x00004000} if WINDOWS else {"start_new_session": True}   # below normal priority
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    env=dict(os.environ, **(env or {})), cwd=cwd or self.temp, **extra)
        except OSError as e:
            raise SetupError("The render program could not be started: %s" % e)

        def read():
            rest, more = b"", True
            while more:
                more = proc.stdout.read1(65536)
                *parts, rest = re.split(rb"[\r\n]", rest + more)
                if len(rest) > 65536 or not more:           # a line that never ends is cut
                    parts, rest = parts + [rest], b""
                self.lines.extend(filter(str.strip, map(decode, parts)))
            proc.stdout.close()
        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        return proc, reader

    def help_out(self):
        bridge = BRIDGES[self.task["kind"]]
        proc, _ = self.start_program(bridge.helper_command(self.task, self.agent.helpers), vray_env(self.task))
        started = time.time()
        try:
            while not self.stop_flag.wait(1):
                if proc.poll() is not None:
                    raise SetupError("The helper program closed by itself. If it already runs as a Windows service on this PC, "
                                     "stop that service and let Render Hub start it.")
                if time.time() - started > 5:
                    self.message = "Helping"
        finally:
            kill_tree(proc)
        return "done", ""

    @staticmethod
    def listing(folder, sure=False):
        """{name: (size, time)}. sure: better no render at all than one that takes old pictures for new ones."""
        try:
            with os.scandir(folder) as it:
                return {e.name: (e.stat().st_size, e.stat().st_mtime_ns) for e in it if e.is_file()}
        except OSError as e:
            if sure:
                raise OutOfReach("This PC cannot look into %s at the moment (%s)." % (folder, e.strerror or e))
            return {}

    def match(self, plan, files):
        """{idx: name} for the parts whose picture is there."""
        out, numbered = {}, None
        if self.task["mode"] == "frames":           # thousands of frames in a folder with thousands of files: only try the names with the right number
            numbered, frame = collections.defaultdict(list), {u["idx"]: u["frame"] for u in self.task["units"]}
            for name in files:
                for number in set(map(int, re.findall(r"[0-9]{1,18}", name))):
                    numbered[number].append(name)
        for idx, pattern in plan.patterns.items():
            for name in files if numbered is None else numbered.get(frame[idx], ()):
                if pattern.fullmatch(name):
                    out[idx] = name
                    break
        return out

    def note_done(self, plan, found, seconds):
        with self.lock:
            for idx, name in found.items():
                self.done[idx] = {"idx": idx, "seconds": seconds, "file": os.path.join(plan.folder, name)}
        self.show(self.done[idx] for idx in found)

    def show(self, parts):
        """Offers finished pictures for a preview on the dashboard."""
        for u in list(parts):
            if u["seconds"] is not None and u["file"] and self.task["role"] in ("render", "lead", "join") and not (
                    self.task["mode"] == "strips" and self.task["role"] != "join"):
                self.agent.previews.offer(self.task["job"], u["idx"], u["file"], self.task["mode"] != "frames")

    def render(self):
        task, bridge = self.task, BRIDGES[self.task["kind"]]
        plan = bridge.prepare(task, self.agent.software[task["kind"]], self.temp, self.say)
        before = self.listing(plan.folder, sure=True)
        if task["params"].get("skip_existing") and task["mode"] in ("frames", "views"):
            have = self.match(plan, {n for n, s in before.items() if s[0] > 0})
            if have:
                self.note_done(plan, have, None)
                self.say("%d already rendered" % len(have))
                left = [u for u in task["units"] if u["idx"] not in have]
                if not left:
                    return "done", None, ""
                if task["kind"] in ("unreal", "vantage"):       # one unbroken range only; the rest goes back to the queue
                    left = [u for i, u in enumerate(left) if u["frame"] == left[0]["frame"] + i]
                task = dict(task, units=left)
                plan = bridge.prepare(task, self.agent.software[task["kind"]], self.temp, self.say)
        if self.stop_flag.is_set():
            return "cancelled", None, ""
        total = len(plan.patterns)
        proc, reader = self.start_program(plan.cmd, plan.env, plan.cwd)
        self.message = "Loading the scene"
        limit = task["params"].get("timeout", 120) * 60
        previous, mark, next_scan, ended, own = {}, time.time(), 0, None, set()

        def fresh():
            now = self.listing(plan.folder)
            return {n: s for n, s in now.items() if s[0] > 0 and before.get(n) != s}

        def accept(files):
            nonlocal mark
            found = {i: n for i, n in self.match(plan, files).items() if i not in own}
            if found:
                self.note_done(plan, found, (time.time() - mark) / len(found))
                own.update(found)
                mark = time.time()

        try:
            while proc.poll() is None:
                if self.stop_flag.wait(1):
                    kill_tree(proc)
                    return "cancelled", None, ""
                now = time.time()
                if now >= next_scan:
                    next_scan = now + self.SCAN
                    files = fresh()
                    if proc.poll() is not None:    # it may have died while writing, so this look proves nothing
                        break
                    if not plan.collect:      # a file counts once its size has stopped changing
                        accept({n for n, s in files.items() if previous.get(n) == s})
                    previous = files
                    self.progress = len(own) / total
                    if plan.progress_file:
                        try:
                            with open(plan.progress_file, encoding="utf-8") as f:
                                self.progress = max(self.progress, min(1.0, float(json.load(f)["progress"])))
                        except (OSError, ValueError, KeyError, TypeError):
                            pass
                    if self.progress:
                        self.message = "Rendering"
                    if ended is None and plan.result_file and os.path.exists(plan.result_file):
                        ended = now
                if ended and now - ended > 120:   # finished, but the program did not close
                    kill_tree(proc)
                    break
                if now - mark > limit:
                    kill_tree(proc)
                    return "failed", None, "No new picture appeared for %d minutes, so the render was stopped." % (limit // 60)
        finally:
            kill_tree(proc)
            reader.join(5)

        code, files = proc.returncode, fresh()
        if plan.collect:
            moved = plan.collect([os.path.join(plan.folder, n) for n in sorted(files)]) if code == 0 or ended else {}
            with self.lock:
                for idx, path in moved.items():
                    self.done[idx] = {"idx": idx, "seconds": time.time() - mark, "file": path}
            self.show(self.done[idx] for idx in moved)
            own.update(moved)
        elif code == 0 or ended:
            accept(set(files))
        else:                                   # after a crash the newest file may be half written
            accept({n for n, s in files.items() if previous.get(n) == s})
        facts = bridge.explain(self.temp, self.lines)
        if code == 0 and not plan.collect and not (task["kind"] == "unreal" and facts):
            for _ in range(4):                  # Windows can show an old listing of a shared folder for some seconds
                if len(own) == total or self.stop_flag.wait(self.SCAN):
                    break
                accept(set(fresh()))
        if facts:
            self.lines.append("[Render Hub] " + facts.replace("\n", "; "))
        self.progress = len(own) / total
        if len(own) == total:
            return "done", None, ""
        tail = "\n".join(list(self.lines)[-400:])
        if GPU_MEMORY.search(tail):
            return "failed", "memory", "The scene does not fit in this graphics card's memory."
        if task["kind"] == "unreal" and facts:
            return "failed", None, facts
        hint = next((l for l in reversed(list(self.lines)) if not l.startswith("[Render Hub]") and
                     re.search(r"\b(error|failed|licen[sc]e|exception|missing)\b", l, re.I)), "")
        what = "%d of %d pictures were not written" % (total - len(own), total)
        ending = "the render program stopped with code %s" % code if code else "although the render program reported no problem"
        return "failed", None, ("%s: %s." % (what, ending)) + (" Last message: " + hint[:300] if hint else "")


# -- staying in touch with the controller ----------------------------------
class Refused(Exception):
    """The controller answered, but not with yes."""

    def __init__(self, code, text):
        super().__init__(text)
        self.code = code


class Agent:
    def __init__(self, config, home):
        self.home = home
        self.config = config
        self.url, self.key = config["controller"].rstrip("/"), config["key"]
        self.name = config.get("name") or socket.gethostname().split(".")[0]
        os.makedirs(home, exist_ok=True)
        self.id, self.run, self.offset = self.identity(), uuid.uuid4().hex, 0       # offset: how much the controller's clock is ahead
        self.cpu, self.runner, self.idle_only = CpuLoad(), None, False
        self.software, self.helpers, self.checked, self.looked = {}, {}, {}, 0
        self.previews = Previews()
        shutil.rmtree(os.path.join(home, "work"), ignore_errors=True)

    def identity(self, fresh=False):
        """The number under which the controller knows this PC. It stays the same after a restart."""
        path, known = os.path.join(self.home, "agent-id"), ""
        if not fresh:
            try:
                with open(path, encoding="utf-8", errors="replace") as f:
                    known = f.read().strip()
            except OSError:
                pass
        if not re.fullmatch(r"[0-9a-zA-Z_-]{8,64}", known):
            known = uuid.uuid4().hex
            write_file(path, known)
        return known

    def look_for_software(self):
        if time.time() - self.looked > 600:
            self.looked = time.time()
            self.software = {k: b.detect(self.config.get(k)) for k, b in BRIDGES.items()}
            self.helpers = BRIDGES["max"].detect_helpers(self.config.get("helpers"))
        self.checked = self.config.get("checked") or self.read_check()       # every time: Check this PC may just have finished

    def read_check(self):
        """What Check this PC found out: whether Vantage and the processor switch work here."""
        try:
            with open(os.path.join(self.home, "check.json"), encoding="utf-8") as f:
                return {k: bool(v) for k, v in json.load(f)["passed"].items()}
        except (OSError, ValueError, KeyError, AttributeError):
            return {}

    def post(self, path, data):
        body, stamp, nonce = json.dumps(data).encode(), str(int(time.time() + self.offset)), secrets.token_hex(16)
        req = urllib.request.Request(self.url + path, body, {
            "Content-Type": "application/json", "X-Hub-Worker": self.id, "X-Hub-Time": stamp, "X-Hub-Nonce": nonce,
            "X-Hub-Sign": sign_request(self.key, "POST", path + "|" + self.id, stamp, nonce, body)})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))     # office network only, never a proxy
        try:
            with opener.open(req, timeout=20) as r:
                code, answer, sign = 200, r.read(), r.headers.get("X-Hub-Sign")
        except urllib.error.HTTPError as e:
            code, answer, sign = e.code, e.read(), e.headers.get("X-Hub-Sign")
        good = same(sign, sign_response(self.key, nonce, answer))
        if code != 200:
            try:
                text, now = json.loads(answer)["error"], json.loads(answer).get("now")
            except (ValueError, KeyError, TypeError):
                text, now = "The controller answered with error %d." % code, None
            if good and now:
                self.offset = now - time.time()
            raise Refused(code, text)
        if not good:
            raise ValueError("The controller's reply was not signed with our farm key.")
        return json.loads(answer)

    def facts(self):
        cards = self.config.get("demo_gpu") or gpus()
        if callable(cards):
            cards = cards(self)
        info = {"gpus": [{"name": c["name"], "total": c["total"], "driver": c.get("driver")} for c in cards],
                "vram": max([round((c["total"] or 0) / 1024) for c in cards] or [0]), "cores": os.cpu_count(), "version": VERSION,
                "ram": self.config.get("demo_ram") or ram_gb(),
                "software": {k: sorted(v) for k, v in self.software.items()}, "helpers": sorted(self.helpers), "checked": self.checked,
                "demo": bool(self.config.get("demo_gpu"))}
        cpu = self.cpu.read()
        away = idle_seconds() >= IDLE_MINUTES * 60
        return info, {"gpus": [{k: c.get(k) for k in ("used", "load", "temp", "power")} for c in cards],
                      "cpu": cpu if cpu is None else round(cpu), "idle": away}

    def step(self):
        self.look_for_software()
        r = self.runner
        while r and r.result:                           # repeated until the controller has all of it
            news = r.news()
            last = len(news) < PART
            try:
                self.post("/api/agent/finish", dict(r.result, done=news) if last else {"id": r.result["id"], "status": "more", "done": news})
            except Refused as e:
                if e.code != 403:                       # whatever is wrong with it, the result matters more than the log
                    r.result["log"] = "The controller could not take the log of this part."
                raise
            r.heard(news)
            if last:
                self.runner = r = None
        info, stats = self.facts()
        data = {"name": self.name, "run": self.run, "info": info, "stats": stats, "ready": r is None and (not self.idle_only or stats["idle"])}
        if r:
            data["task"] = r.report()
            if self.beat % 5 == 0:
                data["log"] = last_part(list(r.lines)[-400:])
        thumb = self.previews.ready[0] if self.previews.ready else None
        if thumb:
            data["thumb"] = thumb
        try:
            answer = self.post("/api/agent/sync", data)
        except Refused as e:
            if thumb and e.code != 403:                 # not this preview again
                self.previews.ready.popleft()
            raise
        if thumb:
            self.previews.ready.popleft()
        if r:
            r.heard(data["task"]["done"])
        self.idle_only = answer.get("idle_only", False)
        if answer.get("stop") and r:
            r.stop_flag.set()
        if answer.get("twin"):                          # this PC was copied from another one that is running too
            self.id = self.identity(fresh=True)
        task = answer.get("task")
        if task and not self.runner:
            if not re.fullmatch(r"[0-9a-f]{32}", task["id"]):
                raise ValueError("The controller sent a task that this version can't read.")
            self.runner = Runner(task, self)
            self.runner.start()

    def loop(self, every=3.0, stop=None):
        self.beat, last_error = 0, None
        stop = stop or threading.Event()
        while not stop.is_set():
            self.beat += 1
            try:
                self.step()
                if last_error is not None or self.beat == 1:
                    print(time.strftime("%Y-%m-%d %H:%M:%S"), "Connected to", self.url, flush=True)
                last_error = None
            except Refused as e:
                last_error = self.complain(str(e), last_error)
            except Exception as e:
                last_error = self.complain("%s: %s" % (type(e).__name__, e), last_error)
            stop.wait(every if last_error is None else 10 if every >= 1 else every)
        if self.runner:
            self.runner.stop_flag.set()
            self.runner.join(20)

    @staticmethod
    def complain(text, last):
        if text != last:
            print(time.strftime("%Y-%m-%d %H:%M:%S"), text, flush=True)
        return text


def only_one(home):
    """Stops a second copy from starting on the same PC."""
    f = open(os.path.join(home, "agent.lock"), "a+")
    try:
        if WINDOWS:
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return None
    return f


def main():
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ap = argparse.ArgumentParser(description="Render Hub on this PC")
    ap.add_argument("--config", default=os.path.join(here, "worker.json"))
    ap.add_argument("--home", default=os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "RenderHub"))
    a = ap.parse_args()
    os.makedirs(a.home, exist_ok=True)
    if sys.stdout is None:      # started without a window
        sys.stdout = sys.stderr = open_log(os.path.join(a.home, "agent.log"))
    lock = only_one(a.home)
    if not lock:
        print("Render Hub is already running on this PC.")
        return
    with open(a.config, encoding="utf-8-sig") as f:
        config = json.load(f)
    own = os.path.join(a.home, "settings.json")      # optional, survives a new installation
    if os.path.isfile(own):
        try:
            with open(own, encoding="utf-8-sig") as f:
                config.update(json.load(f))
        except (OSError, ValueError, TypeError) as e:        # a typo there must not take the PC out of the farm
            print("settings.json could not be read, so it is ignored: %s" % e)
    Agent(config, a.home).loop()


if __name__ == "__main__":
    main()
