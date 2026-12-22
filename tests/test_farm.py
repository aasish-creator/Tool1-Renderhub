"""Runs a controller and several PCs in one process, with stand-ins for 3ds Max and Unreal.
   python3 tests/test_farm.py"""
import http.cookiejar
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "demo")]
import picture  # noqa: E402
from renderhub import agent as agent_module, store as store_module  # noqa: E402
from renderhub.agent import Agent, Runner  # noqa: E402
from renderhub.common import compact_frames, parse_frames  # noqa: E402
from renderhub.controller import make_server  # noqa: E402

Runner.SCAN = .15
store_module.LOST_AFTER = 1.5
PY = sys.executable


class Farm:
    def __init__(self):
        self.dir = tempfile.mkdtemp(dir=os.environ.get("TMPDIR"))
        self.share = os.path.join(self.dir, "share")
        self.out = os.path.join(self.share, "out")
        os.makedirs(self.share)
        self.server = make_server(os.path.join(self.dir, "data"), "127.0.0.1", 0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]
        self.store, self.key = self.server.hub.store, self.server.hub.key
        self.jar = http.cookiejar.CookieJar()
        self.agents = []
        self.call("/api/setup", {"password": "test-only-password"})

    def call(self, path, data=None, headers=None, jar=True):
        req = urllib.request.Request(self.url + path, None if data is None else json.dumps(data).encode(),
                                     {"X-Hub": "1"} if headers is None else headers)
        handlers = [urllib.request.HTTPCookieProcessor(self.jar)] if jar else []
        with urllib.request.build_opener(urllib.request.ProxyHandler({}), *handlers).open(req, timeout=10) as r:
            body = r.read()
        return json.loads(body) if r.headers["Content-Type"] == "application/json" else body

    def refused(self, *a, **k):
        try:
            self.call(*a, **k)
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())["error"]
        raise AssertionError("was allowed")

    def pc(self, name, vram=12, seconds=.05, max_versions=("2026",), helpers=(), ram=128, **fake):
        launcher = os.path.join(self.dir, "start-%s-%d.py" % (name, len(self.agents)))
        with open(launcher, "w") as fh:
            fh.write("import os, sys\nos.environ['FAKE_RENDER'] = %r\nos.execv(sys.executable, [sys.executable] + sys.argv[1:])\n"
                     % json.dumps(dict(seconds=seconds, memory=vram, tiny=True, **fake)))
        wrap = [PY, launcher]
        cfg = {"controller": self.url, "key": self.key, "name": name,
               "max": {v: wrap + [os.path.join(ROOT, "demo", "fake_3dsmaxcmd.py")] for v in max_versions},
               "unreal": {"5.6": wrap + [os.path.join(ROOT, "demo", "fake_unreal.py")]},
               "helpers": {h: [PY, "-c", "import os,time;print('helper on', os.environ.get('VRAY_GPU_PLATFORMS'), flush=True);time.sleep(600)"] for h in helpers},
               "demo_ram": ram,
               "demo_gpu": [{"name": "Test %d GB" % vram, "total": vram * 1024, "used": 500, "load": 5, "temp": 40, "power": 60, "driver": "0"}]}
        a = Agent(cfg, os.path.join(self.dir, name))
        a.stop = threading.Event()
        a.thread = threading.Thread(target=a.loop, args=(.1, a.stop), daemon=True)
        a.thread.start()
        self.agents.append(a)
        return a

    def scene(self, name="scene.max", text="scene"):
        path = os.path.join(self.share, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)
        return path

    def add(self, **d):
        d = dict({"name": "Shot", "kind": "max", "mode": "frames", "scene": self.scene(), "output": self.out, "format": "png",
                  "version": "2026", "frames": "0-9"}, **d)
        return self.call("/api/jobs", d)["id"]

    def wait(self, jid, *states, seconds=40):
        end = time.time() + seconds
        while time.time() < end:
            j = self.call("/api/jobs/%d" % jid)
            if j["status"] in (states or ("done", "failed")):
                return j
            time.sleep(.1)
        raise AssertionError("still %s: %s" % (j["status"], json.dumps({k: j[k] for k in ("waiting", "tasks", "blocks", "done")}, indent=1)))

    def close(self):
        for a in self.agents:
            a.stop.set()
        for a in self.agents:
            a.thread.join(20)
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(self.dir, ignore_errors=True)


class FarmTest(unittest.TestCase):
    def setUp(self):
        self.f = Farm()
        self.addCleanup(self.f.close)

    # -- the different kinds of work
    def test_animation_is_shared(self):
        f = self.f
        for i in range(4):
            f.pc("PC%d" % i)
        j = f.wait(f.add(frames="0-39, 50"))
        self.assertEqual((j["status"], j["done"]), ("done", 41))
        self.assertEqual(sorted(os.listdir(f.out)), ["Shot_%04d.png" % i for i in list(range(40)) + [50]])
        self.assertGreaterEqual(len(j["speeds"]), 3, j["speeds"])
        self.assertEqual(f.call("/api/jobs/%d/preview" % j["id"])[:4], b"\x89PNG")
        log = f.call("/api/tasks/%s/log" % j["tasks"][0]["id"]).decode()
        self.assertIn("renderer=V_Ray_GPU_7", log)
        self.assertIn("system_distributedRender=false", log)

    def test_views(self):
        self.f.pc("A"), self.f.pc("B")
        j = self.f.wait(self.f.add(mode="views", cameras="Front\nPool / Dusk\nLobby", name="Stills"))
        self.assertEqual(j["status"], "done")
        self.assertEqual(sorted(os.listdir(self.f.out)), ["Stills_Front.png", "Stills_Lobby.png", "Stills_Pool _ Dusk.png"])

    def test_strips_are_joined(self):
        for n in "ABC":
            self.f.pc(n)
        j = self.f.wait(self.f.add(mode="strips", strips=7, overlap=0, name="Hero"))
        self.assertEqual(j["status"], "done", j["tasks"])
        rows, width = picture.load_rows(os.path.join(self.f.out, "Hero.png"))
        self.assertEqual((rows, width), (picture.tower(.7), 480))

    def test_together(self):
        lead = self.f.pc("Lead", helpers=["vray"])
        for n in "ABC":
            self.f.pc(n, helpers=["vray"])
        self.f.pc("NoHelper")
        time.sleep(.6)
        j = self.f.wait(self.f.add(mode="together", renderer="vray", lead=lead.id, name="Big"))
        self.assertEqual(j["status"], "done", j["tasks"])
        self.assertEqual(sorted(t["worker"] for t in j["tasks"] if t["what"] == "helping"), ["A", "B", "C"])
        lead_task = [t for t in j["tasks"] if t["worker"] == "Lead"][0]
        self.assertIn("system_distributedRender=true", self.f.call("/api/tasks/%s/log" % lead_task["id"]).decode())
        end = time.time() + 15
        while any(w["state"] != "ready" for w in self.f.call("/api/state")["workers"]):
            self.assertLess(time.time(), end, "helpers were not let go")
            time.sleep(.1)

    def unreal(self, **d):
        project = self.f.scene("Tower/Tower.uproject", '{"EngineAssociation": "5.6"}')
        return self.f.add(**dict({"kind": "unreal", "scene": project, "map": "/Game/Maps/Main", "sequence": "/Game/Cine/Shot01",
                                  "preset": "/Game/Cine/Final", "version": "", "name": "Walk", "frames": "0-59", "local_copy": True}, **d))

    def test_unreal(self):
        os.environ["RENDERHUB_CACHE"] = os.path.join(self.f.dir, "cache")
        for n in "ABC":
            self.f.pc(n)
        j = self.f.wait(self.unreal())
        self.assertEqual((j["status"], j["done"]), ("done", 60), j["tasks"])
        self.assertEqual(sorted(os.listdir(self.f.out)), ["Walk.%04d.png" % i for i in range(60)])
        self.assertTrue(os.listdir(os.path.join(self.f.dir, "cache", "projects")))

    def test_unreal_keeps_ranges_whole(self):
        self.f.pc("A"), self.f.pc("B")
        j = self.f.wait(self.unreal(frames="0-29, 30-44", whole_ranges=True, local_copy=False))
        self.assertEqual(sorted(t["what"] for t in j["tasks"]), ["frames 0-29", "frames 30-44"])

    def test_unreal_explains_wrong_preset(self):
        self.f.pc("A")
        j = self.f.wait(self.unreal(preset="/Game/GraphPreset", local_copy=False))
        self.assertEqual(j["status"], "failed")
        self.assertIn("Movie Render Graph", j["tasks"][0]["error"])

    # -- things that go wrong
    def test_scene_too_big_for_small_cards(self):
        self.f.pc("Small1", 12), self.f.pc("Small2", 12), self.f.pc("Big", 32), self.f.pc("Pro", 48)
        j = self.f.wait(self.f.add(scene=self.f.scene("needs24gb.max"), frames="0-19"))
        self.assertEqual((j["status"], j["done"], j["min_vram"]), ("done", 20, 13))
        self.assertLessEqual({s["worker"] for s in j["speeds"]}, {"Big", "Pro"})

    def test_scene_too_big_joins_on_the_processor(self):
        f = self.f
        f.pc("Small1", 12), f.pc("Small2", 12), f.pc("Pro", 48)
        j = f.wait(f.add(scene=f.scene("needs40gb.max"), frames="0-29", processor=True))
        self.assertEqual((j["status"], j["done"], j["min_vram"], j["blocks"]), ("done", 30, 13, []))
        self.assertEqual({s["worker"] for s in j["speeds"]}, {"Small1", "Small2", "Pro"})
        done = {t["worker"]: t for t in j["tasks"] if t["status"] == "done"}
        for name, device in (("Small1", "cpu"), ("Pro", "gpu")):
            self.assertEqual(done[name]["device"], device)
            self.assertIn("V-Ray GPU runs on: " + device, f.call("/api/tasks/%s/log" % done[name]["id"]).decode())

    def test_processor_needs_enough_ram(self):
        f = self.f
        f.pc("LowRam", 12, ram=32), f.pc("Pro", 48)
        time.sleep(.5)
        j = f.wait(f.add(scene=f.scene("needs40gb.max"), frames="0-7", processor=True, min_vram=40, min_ram=64))
        self.assertEqual({t["worker"] for t in j["tasks"]}, {"Pro"})

    def test_one_still_mixes_cards_and_processors(self):
        f = self.f
        lead = f.pc("Pro", 48, helpers=["vray_gpu"])
        f.pc("Small", 12, helpers=["vray_gpu"]), f.pc("Big", 32, helpers=["vray_gpu"])
        time.sleep(.6)
        j = f.wait(f.add(mode="together", renderer="vray_gpu", lead=lead.id, scene=f.scene("needs30gb.max"), processor=True, min_vram=24))
        self.assertEqual(j["status"], "done", j["tasks"])
        time.sleep(1)
        logs = {t["worker"]: f.call("/api/tasks/%s/log" % t["id"]).decode() for t in j["tasks"]}
        self.assertIn("helper on cpu", logs["Small"])
        self.assertIn("helper on gpu", logs["Big"])
        self.assertIn("V-Ray GPU runs on: gpu", logs["Pro"])

    def test_slow_pc_does_not_hold_up_the_end(self):
        store, jid = self.f.store, self.f.add(frames="0-11", chunk=2)
        body = {"info": {"software": {"max": ["2026"]}, "vram": 12}, "stats": {"idle": True}, "ready": True}

        def ask(who):
            return store.sync(who * 10, dict(body, name=who))["task"]

        def give(who, task, seconds):
            store.finish(who * 10, {"id": task["id"], "status": "done", "done": [{"idx": u["idx"], "seconds": seconds} for u in task["units"]]})
        give("s", ask("s"), 600)
        for _ in range(3):
            give("f", ask("f"), 10)
        busy = ask("f")                     # two frames left, and the fast PC is working
        self.assertIsNone(ask("s"))
        give("f", busy, 10)
        self.assertTrue(ask("s"))           # nobody else is working, so the slow PC is welcome
        self.assertEqual(self.f.call("/api/jobs/%d" % jid)["done"], 10)

    def test_last_frames_are_shared_by_speed(self):
        store = self.f.store
        self.f.add(frames="0-119")
        body = {"info": {"software": {"max": ["2026"]}, "vram": 12}, "stats": {"idle": True}, "ready": True}
        sizes = {}
        first = {who: store.sync(who * 10, dict(body, name=who))["task"] for who in "sf"}
        for who, seconds in (("s", 10), ("f", 1)):
            store.finish(who * 10, {"id": first[who]["id"], "status": "done",
                                    "done": [{"idx": u["idx"], "seconds": seconds} for u in first[who]["units"]]})
        for who in "sf":
            sizes[who] = len(store.sync(who * 10, dict(body, name=who))["task"]["units"])
        self.assertEqual(sizes["s"], 11)            # a tenth of the speed, so a tenth of the frames
        self.assertGreater(sizes["f"], 90)

    def test_broken_pc_is_set_aside(self):
        self.f.pc("Broken", broken=True), self.f.pc("Fine", seconds=.15)
        j = self.f.wait(self.f.add(frames="0-11"))
        self.assertEqual((j["status"], j["done"]), ("done", 12))
        self.assertEqual({s["worker"] for s in j["speeds"]}, {"Fine"})
        self.assertIn("license", j["blocks"][0]["reason"])

    def test_all_broken_is_reported(self):
        self.f.pc("Broken", broken=True)
        j = self.f.wait(self.f.add())
        self.assertEqual(j["status"], "failed")

    def test_crash_does_not_keep_half_a_picture(self):
        self.f.pc("A", crash_on=1)
        j = self.f.wait(self.f.add(frames="0-5", chunk=6))
        self.assertEqual((j["status"], j["done"]), ("done", 6))
        with open(os.path.join(self.f.out, "Shot_0001.png"), "rb") as fh:
            self.assertEqual(fh.read(4), b"\x89PNG")

    def test_pc_restarts_mid_render(self):
        a = self.f.pc("A", seconds=.4)
        jid = self.f.add(frames="0-7", chunk=8)
        time.sleep(1.5)
        a.stop.set()
        a.thread.join(20)
        self.f.agents.remove(a)
        self.f.pc("A", seconds=.05)
        j = self.f.wait(jid)
        self.assertEqual((j["status"], j["done"]), ("done", 8))
        self.assertEqual(len(self.f.call("/api/state")["workers"]), 1)

    def test_pc_goes_dark(self):
        jid = self.f.add(frames="0-3", chunk=4)
        body = {"name": "Ghost", "info": {"software": {"max": ["2026"]}, "vram": 12}, "stats": {"idle": True}, "ready": True}
        self.assertTrue(self.f.store.sync("ghostghost", body)["task"])
        self.f.store.run("UPDATE workers SET last_seen=? WHERE id='ghostghost'", time.time() - 200)
        self.f.store.born = 0                     # the controller has been running for a while
        self.f.pc("Alive")
        self.assertEqual(self.f.wait(jid)["done"], 4)

    def test_cancel_kills_the_program(self):
        self.f.pc("A", seconds=5)
        jid = self.f.add(chunk=10)
        time.sleep(1.5)
        self.f.call("/api/jobs/%d" % jid, {"action": "cancel"})
        end = time.time() + 8
        while self.f.agents[0].runner:
            self.assertLess(time.time(), end)
            time.sleep(.1)
        self.assertEqual(self.f.call("/api/jobs/%d" % jid)["status"], "cancelled")

    def test_missing_scene_and_software(self):
        self.f.pc("A", max_versions=["2024"])
        time.sleep(.5)
        jid = self.f.add()
        self.assertIn("3ds Max 2026 is not installed", self.f.call("/api/jobs/%d" % jid)["waiting"])
        j = self.f.wait(self.f.add(scene=os.path.join(self.f.share, "gone.max"), version="2024"))
        self.assertIn("cannot open the scene", j["tasks"][0]["error"])

    def test_skip_existing_and_retry(self):
        self.f.pc("A")
        f = self.f
        f.wait(f.add(frames="0-4"))
        os.remove(os.path.join(f.out, "Shot_0002.png"))
        stamp = os.stat(os.path.join(f.out, "Shot_0001.png")).st_mtime_ns
        j = f.wait(f.add(frames="0-4", skip_existing=True))
        self.assertEqual((j["status"], len(os.listdir(f.out))), ("done", 5))
        self.assertEqual(os.stat(os.path.join(f.out, "Shot_0001.png")).st_mtime_ns, stamp)

    def test_switched_off_and_priority(self):
        a = self.f.pc("A")
        time.sleep(.5)
        self.f.call("/api/workers/" + a.id, {"enabled": False})
        low, high = self.f.add(name="Low", frames="0-2"), self.f.add(name="High", frames="0-2", priority=90)
        time.sleep(1)
        self.assertEqual(self.f.call("/api/jobs/%d" % high)["done"], 0)
        self.f.call("/api/workers/" + a.id, {"enabled": True})
        self.assertLess(self.f.wait(high)["finished"], self.f.wait(low)["finished"])

    # -- who may do what
    def test_access(self):
        f = self.f
        self.assertEqual(f.refused("/api/state", jar=False)[0], 401)
        self.assertEqual(f.refused("/api/jobs", {}, headers={})[0], 403)             # another site cannot send jobs
        self.assertEqual(f.refused("/api/setup", {"password": "another-one"})[1], "A password is already set.")
        self.assertIn("not right", f.refused("/api/login", {"password": "wrong"}, jar=False)[1])
        self.assertEqual(f.refused("/api/agent/sync", {}, headers={"X-Hub-Worker": "aaaaaaaaaa"})[0], 403)
        self.assertEqual(f.refused("/api/worker-package", jar=False)[0], 401)
        self.assertEqual(f.refused("/../store.py")[0], 404)

    def test_forgotten_password(self):
        f = self.f
        f.call("/api/logout", {})
        self.assertEqual(f.refused("/api/state")[0], 401)
        f.call("/api/login", {"password": "test-only-password"})
        f.call("/api/state")
        subprocess.run([PY, os.path.join(ROOT, "run_controller.py"), "--data", os.path.join(f.dir, "data"), "--reset-password"], check=True,
                       stdout=subprocess.DEVNULL)
        self.assertEqual(f.refused("/api/state")[0], 401)
        self.assertFalse(f.call("/api/session")["set_up"])
        f.call("/api/setup", {"password": "another-test-password"})
        f.call("/api/state")

    def test_signed_requests_cannot_be_replayed(self):
        a = Agent({"controller": self.f.url, "key": self.f.key, "name": "R"}, os.path.join(self.f.dir, "r"))
        real = agent_module.secrets.token_hex
        agent_module.secrets.token_hex = lambda n: "ab" * n
        self.addCleanup(setattr, agent_module.secrets, "token_hex", real)
        a.post("/api/agent/sync", {"name": "R"})
        with self.assertRaises(agent_module.Refused):
            a.post("/api/agent/sync", {"name": "R"})
        a.key = "0" * 64
        with self.assertRaises(agent_module.Refused):
            a.post("/api/agent/sync", {"name": "R"})

    def test_pc_package(self):
        z = zipfile.ZipFile(io.BytesIO(self.f.call("/api/worker-package")))
        names = z.namelist()
        for n in ("run_agent.py", "install.ps1", "worker.json", "renderhub/agent.py", "renderhub/unreal/init_unreal.py"):
            self.assertIn("RenderHub/" + n, names)
        self.assertNotIn("RenderHub/renderhub/store.py", names)

    def test_pages(self):
        f = self.f
        page = f.call("/", jar=False).decode()
        style = f.call("/style.css", jar=False).decode()
        script = f.call("/app.js", jar=False).decode() + f.call("/water.js", jar=False).decode()
        for name in set(re.findall(r"look/[\w-]+\.\w+", page + style + script)) | {"app.js", "water.js", "style.css"}:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f.url + "/" + name) as r:
                self.assertEqual(r.headers["Content-Type"].split(";")[0], {"jpg": "image/jpeg", "ttf": "font/ttf", "js": "text/javascript", "css": "text/css"}[name.rsplit(".")[-1]], name)
                self.assertGreater(len(r.read()), 1000, name)
        ids = set(re.findall(r'id="([\w-]+)"', page + script))
        self.assertEqual({i for i in re.findall(r"\$\('([\w-]+)'\)", script)} - ids, set())                 # the script asks for nothing the page doesn't have
        for path in ("/look/../app.js", "/look/%2e%2e/controller.py", "/controller.py", "/look/", "/look/Font%20licence.txt"):
            self.assertIn(f.refused(path, jar=False)[0], (401, 403, 404), path)

    def test_original_when_zoomed_in(self):
        f = self.f
        f.pc("A")
        jid = f.add(frames="0-1")
        self.assertEqual(f.wait(jid)["status"], "done")
        whole = f.call("/api/jobs/%d/preview?unit=1&full=1" % jid)
        with open(os.path.join(f.out, "Shot_0001.png"), "rb") as fh:
            self.assertEqual(whole, fh.read())
        path = f.server.hub.thumb_path(jid, 1)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(b"\x89PNG small")
        self.assertEqual(f.call("/api/jobs/%d/preview?unit=1" % jid), b"\x89PNG small")
        self.assertEqual(f.call("/api/jobs/%d/preview?unit=1&full=1" % jid), whole)
        os.remove(os.path.join(f.out, "Shot_0001.png"))                                                 # moved away in the meantime: the small one is still there
        self.assertEqual(f.call("/api/jobs/%d/preview?unit=1&full=1" % jid), b"\x89PNG small")

    def test_form_checks(self):
        for change, text in (({"name": ""}, "name"), ({"scene": "x.max"}, "full path"), ({"frames": "9-1"}, "backwards"),
                             ({"frames": "abc"}, "can't read"), ({"width": 100}, "both width"), ({"camera": 'a" -x'}, "Quotation"),
                             ({"version": ""}, "version"), ({"scene": "/a/b.exe"}, ".max file")):
            with self.assertRaises(urllib.error.HTTPError, msg=str(change)) as e:
                self.f.add(**change)
            self.assertIn(text, json.loads(e.exception.read())["error"])


class SmallTests(unittest.TestCase):
    def test_many_pcs_check_one_folder(self):
        from concurrent.futures import ThreadPoolExecutor
        from renderhub.bridges.base import need_folder
        with tempfile.TemporaryDirectory() as d, ThreadPoolExecutor(10) as pool:
            for n in range(100):
                list(pool.map(need_folder, [os.path.join(d, str(n))] * 10))     # raises if one trips over another
            self.assertEqual(os.listdir(os.path.join(d, "0")), [])

    def test_many_threads_use_the_database(self):
        with tempfile.TemporaryDirectory() as d:                              # without the lock in Store.one this ends Python itself
            s, end, wrong = store_module.Store(os.path.join(d, "farm.db")), time.time() + 1.5, []

            def work(n):
                try:
                    while time.time() < end:
                        s.one("SELECT params FROM jobs WHERE id=?", n) if n % 2 else s.state()
                except Exception as e:
                    wrong.append(e)
            threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
            [t.start() for t in threads]
            [t.join() for t in threads]
            self.assertEqual(wrong, [])
            s.db.close()

    def test_frames(self):
        self.assertEqual(parse_frames("1-3, 7, 10-20x5, 2"), [[1, 2, 3], [7], [10, 15, 20]])
        self.assertEqual(compact_frames([1, 2, 3, 7, 10, 11]), "1-3,7,10-11")

    def test_hours(self):
        w = store_module.within_hours
        self.assertEqual([w("19:00-08:00", t) for t in ("20:00", "07:59", "08:00", "12:00")], [True, True, False, False])
        self.assertEqual([w("09:00-17:00", t) for t in ("09:00", "17:00")], [True, False])


if __name__ == "__main__":
    unittest.main()
