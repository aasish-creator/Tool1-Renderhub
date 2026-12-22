"""What goes wrong in an office: network and NAS outages, crashes, power cuts, wrong clocks, odd values, too much of everything.
Every test here stands for something that once broke Render Hub or that must never do so.   python3 tests/test_stress.py"""
import collections
import concurrent.futures as cf
import json
import os
import secrets
import sqlite3
import sys
import threading
import time
import types
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_farm  # noqa: E402
from renderhub import agent as agent_module, controller, store as store_module  # noqa: E402
from renderhub.bridges import base  # noqa: E402
from renderhub.common import open_log, sign_request  # noqa: E402

INFO = {"vram": 12, "ram": 64, "software": {"max": ["2026"]}, "gpus": [{"name": "T", "total": 12288}]}


class Case(unittest.TestCase):
    def setUp(self):
        self.f = test_farm.Farm()
        self.addCleanup(self.f.close)

    def patch(self, thing, name, value):
        self.addCleanup(setattr, thing, name, getattr(thing, name))
        setattr(thing, name, value)

    def signed(self, path, data, wid="madeuppc0001", raw=None):
        """A message as a PC would send it."""
        body, stamp, nonce = json.dumps(data).encode() if raw is None else raw, str(int(time.time())), secrets.token_hex(16)
        req = urllib.request.Request(self.f.url + path, body, {"X-Hub-Worker": wid, "X-Hub-Time": stamp, "X-Hub-Nonce": nonce,
                                                               "X-Hub-Sign": sign_request(self.f.key, "POST", path + "|" + wid, stamp, nonce, body)})
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=20) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            return dict(json.loads(e.read()), code=e.code)

    def sync(self, wid="madeuppc0001", **k):
        return self.signed("/api/agent/sync", dict({"name": wid, "info": INFO, "stats": {}, "ready": True}, **k), wid)

    def ill(self, a, text):
        """This PC's 3ds Max is a program that only does what text says."""
        exe = os.path.join(self.f.dir, "ill.py")
        with open(exe, "w") as h:
            h.write(text)
        self.until(lambda: a.software)
        a.software["max"] = {"2026": [sys.executable, exe]}

    def until(self, ready, seconds=20):
        end = time.time() + seconds
        while not ready():
            self.assertLess(time.time(), end, "waited too long")
            time.sleep(.05)


class Outages(Case):
    def start(self, **k):
        jid = self.f.add(**dict(dict(mode="views", cameras="A", frames=None), **k))
        t = self.sync()["task"]
        self.assertFalse(self.sync(ready=False, task={"id": t["id"], "message": "Rendering", "progress": .4})["stop"])
        return jid, t["id"]

    def test_long_still_survives_a_network_gap(self):
        jid, tid = self.start()
        self.f.store.born = 0
        self.f.store.run("UPDATE workers SET last_seen=last_seen-200")
        self.f.call("/api/state")
        self.assertFalse(self.sync(ready=False, task={"id": tid, "message": "Rendering", "progress": .5})["stop"])

    def test_long_still_survives_a_controller_restart(self):
        jid, tid = self.start()
        self.f.store.run("UPDATE workers SET last_seen=last_seen-600")
        self.f.store.run("UPDATE tasks SET started=started-20000")
        self.f.server.hub.store = store_module.Store(os.path.join(self.f.dir, "data", "farm.db"))
        self.f.call("/api/state")
        self.assertFalse(self.sync(ready=False, task={"id": tid, "message": "Rendering", "progress": .5})["stop"])

    def test_somebody_else_took_over(self):
        jid, tid = self.start()
        self.f.store.born = 0
        self.f.store.run("UPDATE workers SET last_seen=last_seen-200")
        self.assertTrue(self.sync("madeuppc0002")["task"])
        self.assertTrue(self.sync(ready=False, task={"id": tid, "message": "Rendering", "progress": .5})["stop"])       # never two PCs on one picture

    def test_lost_answers_are_not_failures(self):
        jid = self.f.add(frames="0")
        for _ in range(4):
            self.assertTrue(self.sync()["task"])                      # the PC never gets this answer
            self.f.store.run("UPDATE tasks SET started=started-60")
            self.sync(ready=False)
        self.assertNotEqual(self.f.call("/api/jobs/%d" % jid)["status"], "failed")

    def test_cancel_and_render_again(self):
        jid, tid = self.start()
        self.f.call("/api/jobs/%d" % jid, {"action": "cancel"})
        self.f.call("/api/jobs/%d" % jid, {"action": "retry"})
        self.assertTrue(self.sync("madeuppc0002")["task"])
        self.assertTrue(self.sync(ready=False, task={"id": tid, "progress": .1})["stop"])

    def test_nas_goes_away_and_comes_back(self):
        nas, gone = os.path.join(self.f.dir, "nas"), os.path.join(self.f.dir, "gone")
        os.makedirs(os.path.join(nas, "out"))
        open(os.path.join(nas, "a.max"), "w").close()
        self.patch(base, "share", lambda path: nas)
        self.patch(store_module, "TRY_AGAIN", 1.5)
        self.f.pc("A", seconds=.1), self.f.pc("B", seconds=.1)
        jid = self.f.add(scene=os.path.join(nas, "a.max"), output=os.path.join(nas, "out"), frames="0-39", chunk=5)
        self.until(lambda: self.f.call("/api/jobs/%d" % jid)["done"] > 3)
        os.rename(nas, gone)
        self.until(lambda: "cannot reach" in (self.f.call("/api/jobs/%d" % jid)["waiting"] or ""))
        os.rename(gone, nas)
        j = self.f.wait(jid)
        self.assertEqual((j["status"], j["done"], j["failed"]), ("done", 40, 0))
        self.assertEqual(len(os.listdir(os.path.join(nas, "out"))), 40)

    def test_wrong_clock(self):
        real = agent_module.time
        clock = types.SimpleNamespace(**{n: getattr(real, n) for n in dir(real) if n[0] != "_"})
        clock.time = lambda: real.time() - 7200                       # this PC is two hours late
        self.patch(agent_module, "time", clock)
        self.f.pc("Late")
        self.assertEqual(self.f.wait(self.f.add(frames="0-3"))["status"], "done")


class Pcs(Case):
    def test_endless_log(self):
        self.ill(self.f.pc("A"), "import sys\nfor i in range(4000): print('x' * 3000)\nsys.exit(3)\n")
        self.assertEqual(self.f.wait(self.f.add(frames="0"))["status"], "failed")                      # and not stuck for ever

    def test_thousands_of_pictures_in_one_go(self):
        os.makedirs(self.f.out)
        for i in range(3500):
            with open(os.path.join(self.f.out, "Shot_%04d.png" % i), "wb") as h:
                h.write(b"x")
        self.f.pc("A")
        j = self.f.wait(self.f.add(frames="0-3499", whole_ranges=True, skip_existing=True))
        self.assertEqual((j["status"], j["done"]), ("done", 3500))

    def test_empty_identity_after_a_power_cut(self):
        os.makedirs(os.path.join(self.f.dir, "A"))
        open(os.path.join(self.f.dir, "A", "agent-id"), "w").close()
        self.f.pc("A")
        self.assertEqual(self.f.wait(self.f.add(frames="0"))["status"], "done")

    def test_three_pcs_from_one_disk_image(self):
        for n in "ABC":
            os.makedirs(os.path.join(self.f.dir, n))
            with open(os.path.join(self.f.dir, n, "agent-id"), "w") as h:
                h.write("a" * 32)
            self.f.pc(n, seconds=.2)
        self.until(lambda: self.f.store.one("SELECT COUNT(*) AS n FROM workers")["n"] == 3)
        j = self.f.wait(self.f.add(frames="0-19", chunk=4))
        self.assertEqual((j["status"], j["failed"]), ("done", 0))

    def test_two_byte_text_in_pieces(self):
        self.ill(self.f.pc("A"), "import os, sys, time\nd = 'V-Ray: CUDA_ERROR_OUT_OF_MEMORY while uploading\\n'.encode('utf-16-le')\n"
                                 "os.write(1, d[:21]); time.sleep(.3); os.write(1, d[21:]); sys.exit(1)\n")
        j = self.f.wait(self.f.add(frames="0"))
        self.assertIn("memory", json.dumps([j["blocks"], j["tasks"], j["note"]]))

    def test_odd_values_from_a_pc(self):
        jid = self.f.add(frames="0")
        for more in ({"stats": {"gpus": [{"load": float("nan"), "temp": float("inf")}], "cpu": None}}, {"info": {"vram": "lots", "software": ["max"], "checked": 7}, "stats": []},
                     {"name": {"a": 1}, "info": None}, {"task": 5}, {"task": {"id": [], "done": [{"idx": "x"}, 7]}}, {"name": "\ud800"}):
            self.sync(**more)
            for path in ("/api/state", "/api/jobs/%d" % jid):
                text = json.dumps(self.f.call(path))
                self.assertFalse("NaN" in text or "Infinity" in text, more)

    def test_only_pc_was_refused(self):
        jid = self.f.add(frames="0")
        self.sync("madeuppc0002", ready=False)
        self.f.store.born = 0
        self.f.store.run("UPDATE workers SET last_seen=1")
        self.signed("/api/agent/finish", {"id": self.sync()["task"]["id"], "status": "failed", "reason": "setup", "error": "no licence", "done": []})
        self.assertNotEqual(self.f.call("/api/jobs/%d" % jid)["waiting"], "Waiting for a free PC.")


class Storage(Case):
    def path(self, *name): return os.path.join(self.f.dir, "data", *name)

    def test_half_saved_result(self):
        self.f.add(frames="0-3", chunk=4)
        tid, st = self.sync()["task"]["id"], self.f.store
        result = {"id": tid, "status": "failed", "error": "x", "done": []}
        self.patch(controller.traceback, "print_exc", lambda: None)
        real, st.release = st.release, lambda *a, **k: (_ for _ in ()).throw(MemoryError("power cut"))
        self.assertEqual(self.signed("/api/agent/finish", result)["code"], 500)
        st.release = real
        self.assertEqual(st.one("SELECT status FROM tasks")["status"], "running")                   # nothing of it was kept, so the PC can say it again
        self.signed("/api/agent/finish", result)
        self.assertTrue(any(self.sync("madeuppc0002")["task"] for _ in range(3)))

    def damage(self):
        self.f.server.hub.store.db.close()
        for end in ("-wal", "-shm"):
            if os.path.exists(self.path("farm.db" + end)):
                os.remove(self.path("farm.db" + end))
        with open(self.path("farm.db"), "r+b") as h:
            h.write(os.urandom(8192))

    def test_damaged_database(self):
        jid = self.f.add(name="Kept")
        self.f.store.copy_to(self.path("farm-copy.db"))
        self.damage()
        hub = controller.Hub(self.path())
        self.assertEqual((hub.key, hub.store.one("SELECT name FROM jobs WHERE id=?", jid)["name"]), (self.f.key, "Kept"))       # the PCs need no new package
        self.assertTrue(hub.store.setting("password"))
        self.assertEqual(len([n for n in os.listdir(self.path()) if n.startswith("farm-damaged-")]), 1)                          # nothing is thrown away
        hub.store.db.close()

    def test_damaged_database_without_a_copy(self):
        self.damage()
        hub = controller.Hub(self.path())
        self.assertEqual(hub.store.q("SELECT * FROM jobs"), [])
        hub.store.db.close()

    def test_database_of_the_first_version(self):
        file = os.path.join(self.f.dir, "old.db")
        old = sqlite3.connect(file)
        old.executescript(store_module.SCHEMA.replace(", until REAL, tries INT DEFAULT 0", ""))
        old.execute("INSERT INTO blocks VALUES(1, 'a', 'no licence')")
        old.commit(), old.close()
        st = store_module.Store(file)
        self.assertEqual([dict(b) for b in st.q("SELECT * FROM blocks")], [{"job_id": 1, "worker_id": "a", "reason": "no licence", "until": None, "tries": 0}])
        st.db.close()

    def test_full_drive(self):
        self.patch(controller.traceback, "print_exc", lambda: None)
        self.f.pc("A", seconds=.1)
        jid, st = self.f.add(frames="0-19", chunk=2), self.f.store
        self.until(lambda: self.f.call("/api/jobs/%d" % jid)["done"] > 2)
        st.run("PRAGMA max_page_count=%d" % st.one("PRAGMA page_count")[0])
        code, why = self.f.refused("/api/jobs", {"name": "Big", "kind": "max", "mode": "frames", "scene": "/a.max", "output": "/x", "version": "2026", "frames": "0-9999"})
        self.assertEqual((code, "is full" in why), (500, True))
        time.sleep(1)
        st.run("PRAGMA max_page_count=1000000")
        j = self.f.wait(jid)
        self.assertEqual((j["status"], j["done"], j["failed"]), ("done", 20, 0))

    def test_nothing_piles_up(self):
        self.patch(store_module, "KEEP_JOBS", 3)
        self.patch(store_module, "KEEP_THUMBS", 10)
        self.f.pc("A")
        ids = [self.f.add(frames="0", name="N%d" % n, output=os.path.join(self.f.out, str(n))) for n in range(6)]
        self.f.wait(ids[-1])
        for i in ids:
            self.f.wait(i)
        waiting = self.f.add(frames="0", version="2020")                                                                     # never forgotten: it has not run yet
        self.until(lambda: len(os.listdir(self.path("logs"))) == 6)
        self.f.store.forget_old()
        self.f.server.hub.tidy_files()
        left = [j["id"] for j in self.f.store.q("SELECT id FROM jobs")]
        self.assertIn(waiting, [j["id"] for j in self.f.call("/api/state")["jobs"]])
        self.assertEqual((len(left), len(os.listdir(self.path("logs")))), (4, 3))                                            # the three newest, and the one that waits
        self.assertFalse(set(os.listdir(self.path("thumbs"))) - {str(i) for i in left})
        self.assertEqual(len(os.listdir(self.f.out)), 6)                                                                     # finished pictures are never touched
        for idx in range(40):
            self.f.store.add_thumb(waiting, idx)
        self.assertLessEqual(self.f.store.one("SELECT COUNT(*) AS n FROM thumbs WHERE job_id=?", waiting)["n"], 11)

    def test_log_of_the_program_stays_small(self):
        path = os.path.join(self.f.dir, "controller.log")
        with open(path, "wb") as h:
            h.write(b"x" * (6 * 2 ** 20))
        open_log(path).close()
        self.assertLess(os.path.getsize(path), 2 ** 20)
        self.assertTrue(os.path.exists(path + ".old"))


class Web(Case):
    def test_addresses_nobody_would_type(self):
        jid = self.f.add(frames="0")
        job = {"kind": "max", "mode": "frames", "name": "a", "scene": "/a.max", "output": "/x", "version": "2026", "frames": "1"}
        for path, d in [("/api/jobs/" + "9" * 23, None), ("/api/jobs/%d/preview?unit=%%C2%%B2" % jid, None), ("/api/jobs/%d/preview?unit=%s" % (jid, "9" * 23), None),
                        ("/api/jobs/%d" % jid, {"action": "priority"}), ("/api/jobs/%d" % jid, {"action": "priority", "value": [1]}), ("/api/jobs", {"kind": ["max"], "mode": {}}),
                        ("/api/options", {"limit_max": -5}), ("/api/jobs", dict(job, frames="9" * 30)), ("/api/jobs", dict(job, width=1e400, height=5)),
                        ("/api/jobs", dict(job, frames=",".join("%d-%d" % (i * 200001, i * 200001 + 200000) for i in range(15))))]:
            t = time.time()
            self.assertIn(self.f.refused(path, d)[0], (400, 404), path)
            self.assertLess(time.time() - t, 2, path)

    def test_too_large(self):
        code, why = self.f.refused("/api/jobs", {"name": "x" * (5 * 2 ** 20)})
        self.assertEqual((code, why), (400, "That request is too large."))
        self.assertIn("too large", self.signed("/api/agent/sync", None, raw=b"[" * (5 * 2 ** 20))["error"])

    def test_many_wrong_passwords_at_once(self):
        with cf.ThreadPoolExecutor(30) as pool:
            got = collections.Counter(pool.map(lambda _: self.f.refused("/api/login", {"password": "wrong-password"}, jar=False)[1], range(30)))
        self.assertLessEqual(got["That password is not right."], 10)

    def test_silent_connections(self):
        import socket
        idle = [socket.create_connection(("127.0.0.1", self.f.server.server_address[1]), 5) for _ in range(100)]
        self.addCleanup(lambda: [s.close() for s in idle])
        t = time.time()
        self.f.call("/api/state")
        self.assertLess(time.time() - t, 2)

    def test_names_stay_text(self):
        self.f.add(name="<img src=x onerror=alert(1)>", mode="views", cameras="</script><script>\n💥 Tower\nمدخل البرج", frames=None)
        j, = self.f.call("/api/state")["jobs"]
        self.assertEqual(j["name"], "<img src=x onerror=alert(1)>")
        page = self.f.call("/app.js").decode()
        self.assertIn("&#", page[:600])                               # the page escapes whatever it is given


if __name__ == "__main__":
    unittest.main()
