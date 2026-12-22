"""The panel in 3ds Max, Vantage and Check this PC, with stand-ins.   python3 tests/test_panel.py"""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import types
import unittest
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PANEL = os.path.join(ROOT, "renderhub", "max_panel")
sys.path[:0] = [os.path.join(ROOT, "tests"), os.path.join(PANEL, "Contents", "python")]
import fake_max  # noqa: E402
import fake_qt  # noqa: E402
import test_farm  # noqa: E402
from renderhub import check, orders, thumbs  # noqa: E402
from renderhub_panel import brain as brain_module  # noqa: E402
from renderhub_panel import client, disk  # noqa: E402
from renderhub_panel.scene import Scene, renderer_kind  # noqa: E402

PY = sys.executable
FAKE_VANTAGE = {"installed": [PY, os.path.join(ROOT, "demo", "fake_vantage.py")]}


class Disk:
    """The real folder functions, but tests decide which paths count as this PC's own drive."""

    def __init__(self, folder, local=()):
        self.folder, self.local = folder, local
        for name in ("full", "can_write", "listing", "copy"):
            setattr(self, name, getattr(disk, name))

    def is_local(self, path): return any(path.startswith(p) for p in self.local)
    def memory_file(self): return os.path.join(self.folder, "memory", "panel-memory.json")


class PanelCase(unittest.TestCase):
    def setUp(self):
        self.f = test_farm.Farm()
        self.addCleanup(self.f.close)
        self.copies = os.path.join(self.f.share, "copies")
        self.f.store.set_options({"store": self.copies})
        self.rt = fake_max.Runtime(self.f.share)
        self.disk = Disk(self.f.dir)

    def pcs(self, *names, checked=None, **k):
        mine = []
        for n in names:
            a = self.f.pc(n, **k)
            mine.append(a.id)
            a.config["vantage"], a.config["checked"] = FAKE_VANTAGE, checked or {}
            a.looked = 0
        end = time.time() + 10
        while time.time() < end:
            infos = [json.loads(w["info"]) for w in self.f.store.q("SELECT id, info FROM workers") if w["id"] in mine]
            if len(infos) == len(mine) and all(i.get("software", {}).get("vantage") and i["checked"] == (checked or {}) for i in infos):
                return
            time.sleep(.05)
        self.fail("the PCs did not report in")

    def panel(self, output=None):
        link = client.Client({"controller": self.f.url, "key": self.f.server.hub.panel_key})
        b = brain_module.Brain(Scene(self.rt), self.disk, link.send)
        b.refresh()
        b.output = output or self.f.out
        b.status()
        self.assertTrue(b.farm, b.offline)
        return b

    def finish(self, b, seconds=40):
        end = time.time() + seconds
        while time.time() < end:
            b.status()
            if b.jobs and not b.working():
                return b.jobs
            time.sleep(.1)
        self.fail(json.dumps(b.jobs, indent=1))

    def tick(self, b, *names):
        for n in names:
            b.tick(n, True)


class Panel(PanelCase):
    def test_three_cameras_arrive(self):
        self.pcs("A", "B")
        b = self.panel()
        self.assertEqual(b.cameras(), ["Entrance", "Lobby", "Pool"])              # no camera targets in the list
        self.tick(b, "Pool", "Entrance", "Lobby")
        self.assertEqual((b.button(), b.sharing()), ("Render 3 cameras", "2 PCs take one camera each."))
        b.render()
        self.assertIn("Sent as Tower_Entrance and 2 more", b.message)
        job, = self.finish(b)
        self.assertEqual((job["status"], job["name"]), ("done", "Tower, 3 cameras"))
        self.assertEqual(sorted(os.listdir(self.f.out)), ["Tower_Entrance.png", "Tower_Lobby.png", "Tower_Pool.png"])
        self.assertEqual({c[2] for c in job["cameras"]} <= {"A", "B"}, True)
        copy, = os.listdir(self.copies)
        self.assertEqual(sorted(os.listdir(os.path.join(self.copies, copy))), [".renderhub-copy", "Tower.max"])

    def test_nothing_is_overwritten(self):
        self.pcs("A")
        b = self.panel()
        self.tick(b, "Pool")
        b.render()
        self.finish(b)
        os.makedirs(self.f.out, exist_ok=True)
        open(os.path.join(self.f.out, "Tower_Pool_v04.png"), "w").close()          # somebody put this there by hand
        self.tick(b, "Lobby")
        b.render()
        b.render()                                                                 # clicked again before the first is finished
        self.assertEqual(len(b.memory["jobs"]), 3)
        self.finish(b)
        self.assertEqual(sorted(os.listdir(self.f.out)), ["Tower_Lobby.png", "Tower_Lobby_v02.png", "Tower_Pool.png", "Tower_Pool_v04.png",
                                                          "Tower_Pool_v05.png", "Tower_Pool_v06.png"])

    def test_animation_gets_its_own_folder(self):
        self.pcs("A", "B")
        b = self.panel()
        self.tick(b, "Pool", "Lobby")
        b.kind = "animation"
        self.assertEqual(b.scene_frames(), "0-9")
        for _ in range(2):
            b.render()
        self.finish(b)
        self.assertEqual(sorted(os.listdir(self.f.out)), ["Tower_Lobby", "Tower_Lobby_v02", "Tower_Pool", "Tower_Pool_v02"])
        self.assertEqual(sorted(os.listdir(os.path.join(self.f.out, "Tower_Pool_v02")))[::9], ["Tower_Pool_v02_0000.png", "Tower_Pool_v02_0009.png"])

    def test_one_camera_is_shared_when_set_up(self):
        lead = self.f.pc("Lead", 48, helpers=["vray_gpu"])
        self.pcs("B", "C", helpers=["vray_gpu"])
        b = self.panel()
        self.tick(b, "Pool")
        self.assertEqual(b.sharing(), "One PC renders this picture.")
        self.f.store.set_options({"lead": lead.id})
        b.status()
        self.assertEqual(b.sharing(), "3 PCs work on this picture together.")
        b.render()
        job, = self.finish(b)
        self.assertEqual((job["mode"], job["status"]), ("together", "done"))
        self.assertEqual(os.listdir(self.f.out), ["Tower_Pool.png"])
        b.options["share"] = "one"
        b.render()
        self.finish(b)
        self.assertEqual(b.jobs[0]["mode"], "views")

    def test_licences_leave_room_for_the_leading_pc(self):
        lead = self.f.pc("Lead", 48, helpers=["vray_gpu"])
        self.f.store.run("UPDATE workers SET enabled=0")
        self.pcs("B", "C", "D", helpers=["vray_gpu"])
        self.f.store.set_options({"lead": lead.id, "limit_max": 2})
        self.f.store.worker_action(lead.id, {"enabled": True})
        b = self.panel()
        self.tick(b, "Pool")
        b.render()
        job, = self.finish(b)
        self.assertEqual((job["mode"], job["status"]), ("together", "done"))
        helpers = [t for t in self.f.store.q("SELECT * FROM tasks WHERE role='helper'")]
        lead_task = self.f.store.one("SELECT * FROM tasks WHERE role='lead'")
        self.assertLessEqual(sum(h["started"] < lead_task["finished"] and (h["finished"] or 9e12) > lead_task["started"] for h in helpers), 1)

    def test_scene_copy_leaves_the_scene_alone(self):
        own = os.path.join(self.f.dir, "own-drive")
        os.makedirs(own)
        texture = os.path.join(own, "oak.jpg")
        with open(texture, "w") as fh:
            fh.write("wood")
        self.disk.local = [own]
        self.rt.textures = [texture, os.path.join(self.f.share, "stone.jpg"), texture]
        self.pcs("A")
        b = self.panel()
        self.tick(b, "Pool")
        b.render()
        self.finish(b)
        copy, = os.listdir(self.copies)
        self.assertEqual(sorted(os.listdir(os.path.join(self.copies, copy))), [".renderhub-copy", "Tower.max", "oak.jpg"])
        self.assertTrue(os.path.exists(texture))

    def test_questions_before_a_render(self):
        self.pcs("A")
        b = self.panel()
        self.rt.missing = [r"\\NAS\maps\marble.jpg"]
        self.tick(b, "Pool")
        b.render()
        self.assertIn("marble.jpg", b.questions[0])
        self.assertEqual((b.memory["jobs"], b.busy), ([], False))
        b.render(anyway=True)
        self.assertEqual(self.finish(b)[0]["status"], "done")

    def test_reasons_not_to_start(self):
        self.pcs("A")
        b = self.panel()

        def why(**change):
            for k, v in change.items():
                setattr(b, k, v)
            b.render()
            self.assertFalse(b.busy)
            return b.message
        self.assertIn("Tick at least one", why())
        self.tick(b, "Pool")
        self.assertIn("Choose an output folder", why(output=""))
        self.disk.local = ["/own"]
        self.assertIn("can't save to /own/out", why(output="/own/out"))
        self.assertIn("runs backwards", why(output=self.f.out, kind="animation", frames="9-1"))
        self.assertIn("Vantage test", why(kind="still", program="vantage"))
        b.program = "scene"
        self.rt.cameras.append(fake_max.Node("Pool"))
        self.assertIn("More than one camera is called Pool", why())
        self.rt.cameras.pop()
        self.rt.version = 2024
        self.assertIn("No PC has 3ds Max 2024", why())
        self.rt.version = 2026
        self.rt.can_save = False
        self.assertIn("could not save a copy", why())
        self.rt.can_save = True
        self.f.store.set_options({"store": ""})
        b.status()
        self.assertIn("shared folder for scene copies", why())
        self.assertEqual(self.f.store.one("SELECT COUNT(*) n FROM jobs")["n"], 0)

    def test_cameras_that_change(self):
        self.pcs("A")
        b = self.panel()
        self.tick(b, "Pool", "Lobby")
        self.rt.cameras = [c for c in self.rt.cameras if c.name != "Lobby"] + [fake_max.Node("Camera10"), fake_max.Node("Camera2")]
        b.refresh()
        self.assertEqual((b.cameras(), b.ticked), (["Camera2", "Camera10", "Entrance", "Pool"], ["Pool"]))

    def test_scene_is_remembered(self):
        self.pcs("A")
        b = self.panel()
        self.tick(b, "Pool")
        b.options["format"] = "jpg"
        b.render()
        self.finish(b)
        again = self.panel(output=self.f.out)
        self.assertEqual((again.ticked, again.options["format"], len(again.jobs)), (["Pool"], "jpg", 1))
        self.rt.file = "Other.max"
        again.refresh()
        self.assertEqual((again.ticked, again.output, again.options["format"]), ([], "", "jpg"))

    def test_3ds_max_answers_with_an_error(self):
        self.pcs("A")
        b, real = self.panel(), self.rt.execute
        self.tick(b, "Pool")
        self.rt.execute = lambda text: (_ for _ in ()).throw(RuntimeError("MAXScript says no"))
        b.render()
        self.assertEqual((b.busy, b.wrong, "MAXScript says no" in b.message), (False, True, True))
        self.rt.execute = real
        b.refresh()
        self.assertEqual((b.message, b.ticked), ("", ["Pool"]))
        b.render()
        self.assertTrue(b.message.startswith("Sent as"), b.message)

    def test_output_folder_has_to_be_a_full_path(self):
        self.pcs("A")
        b, before = self.panel(), os.getcwd()
        os.makedirs(os.path.join(self.f.dir, "here"))
        os.chdir(os.path.join(self.f.dir, "here"))
        self.addCleanup(os.chdir, before)
        self.tick(b, "Pool")
        for text in ("0-9", "x", "Renders\\Tower", "..", "Z:Tower", "\\\\NAS"):
            b.output = text
            b.render()
            self.assertIn("full path", b.message, text)
        self.assertEqual(os.listdir("."), [])                            # and nothing was created on the way
        for text, path in (('"%s"' % self.f.out, self.f.out), ("Z:/Renders/Tower", "Z:\\Renders\\Tower"), ("//NAS/Renders", "\\\\NAS\\Renders")):
            b.output = text
            self.assertEqual(b.folder(), path)
        b.output = '"%s"' % self.f.out
        b.render()
        self.assertTrue(b.message.startswith("Sent as"), b.message)

    def test_an_answer_gets_lost(self):
        self.pcs("A")
        b = self.panel()
        self.tick(b, "Pool", "Lobby")
        real, lost = b.send, []

        def send(action, data, ok, bad):
            if action != "render" or lost:
                return real(action, data, ok, bad)
            real(action, data, lost.append, lost.append)                # the hub has it, but the panel never hears about it
            bad("Render Hub is not answering.")
        b.send = send
        for kind, jobs in (("still", 1), ("animation", 3)):
            b.kind, lost[:] = kind, []
            b.render()
            self.assertTrue(b.message.startswith("Sent as"), b.message)
            self.assertEqual(self.f.store.one("SELECT COUNT(*) AS n FROM jobs")["n"], jobs)          # one more for the stills, two for the animations

    def test_damaged_memory(self):
        self.pcs("A")
        file, good = os.path.join(self.rt.folder, "Tower.max").lower(), {"ticked": ["Pool"], "output": "/x", "options": {"format": "exr", "size": [800, 600]}}
        os.makedirs(os.path.dirname(self.disk.memory_file()), exist_ok=True)
        entries = [5, None] + [dict(good, **{k: v}) for k, v in (("ticked", 5), ("ticked", [None, {}]), ("kind", "film"), ("output", 5), ("frames", [1]), ("options", 5), ("options", {"size": [1]}),
                                                                ("options", {"size": [10 ** 12, 5]}), ("options", {"format": {}, "priority": "x", "processor": 1}))]
        for text in ["", "[]", "null", "\0" * 40, "[" * 100000] + [json.dumps({"scenes": {file: e}, "jobs": ["x", 10 ** 30, 7], "last": [1]}) for e in entries]:
            with open(self.disk.memory_file(), "w") as h:
                h.write(text)
            b = self.panel()
            self.assertTrue(all(isinstance(c, str) for c in b.ticked) and isinstance(b.output, str) and isinstance(b.frames, str), text[-120:])
            self.assertTrue(b.kind in ("still", "animation") and b.options["format"] in brain_module.FORMATS and b.options["processor"] in (None, True, False), text[-120:])
        with open(self.disk.memory_file(), "w") as h:
            json.dump({"scenes": {file: good}, "jobs": [7], "last": {}}, h)
        b = brain_module.Brain(Scene(self.rt), self.disk, lambda *a: None)
        b.refresh()
        self.assertEqual((b.ticked, b.output, b.options["format"], b.options["size"], b.memory["jobs"]), (["Pool"], "/x", "exr", [800, 600], [7]))

    def test_names_that_look_alike(self):
        self.pcs("A")
        self.rt.cameras = [fake_max.Node(n) for n in ("Cam:01", "Cam/01", "Cam_01", "Ümläut", "塔楼", "💥", "Roof", "roof", " Gym", "")]
        b = self.panel()
        b.tick_all(True)
        b.render()
        self.assertIn("More than one camera is called Roof", b.message.replace("roof", "Roof"))        # 3ds Max would pick one of the two
        self.assertIn("starts or ends with a space", b.message)
        for n in ("Roof", "roof", " Gym", ""):
            b.tick(n, False)
        b.render()
        self.assertEqual(self.finish(b)[0]["status"], "done")
        self.assertEqual(sorted(os.listdir(self.f.out)), sorted(["Tower_Cam_01.png", "Tower_Cam_01_v02.png", "Tower_Cam_01_v03.png", "Tower_Ümläut.png", "Tower_塔楼.png", "Tower_💥.png"]))

    def test_hundreds_of_cameras_in_a_full_folder(self):
        cams = ["Camera%d" % n for n in range(500)]
        files = [("Tower_Camera%d_v%02d.png" % (n % 500, n // 500 + 1), False) for n in range(30000)]
        t = time.time()
        self.assertEqual(set(brain_module.next_versions(files, "Tower", cams, "still").values()), {61})
        self.assertLess(time.time() - t, 2)                              # 3ds Max stands still for so long
        self.rt.cameras = [fake_max.Node(n) for n in cams + ["One more"]]
        self.pcs("A")
        b = self.panel()
        b.tick_all(True)
        b.render()
        self.assertIn("more than 500 cameras", b.message)
        self.assertEqual(self.rt.saved, [])                              # said before the scene copy is saved, not after

    def test_panel_key_is_limited(self):
        self.pcs("A")
        jid = self.f.add()
        c, seen = client.Client({"controller": self.f.url, "key": self.f.server.hub.panel_key}), []
        c.send("stop", {"job": jid}, seen.append, seen.append)
        self.assertIn("not sent from 3ds Max", seen[-1])
        c.send("status", {"jobs": [jid]}, seen.append, seen.append)
        self.assertEqual(seen[-1]["jobs"], [])
        with self.assertRaises(test_farm.agent_module.Refused):       # the panel's key does not open the PCs' door
            a = test_farm.Agent({"controller": self.f.url, "key": c.key, "name": "X"}, os.path.join(self.f.dir, "x"))
            a.post("/api/agent/sync", {"name": "X"})
        c.key = self.f.key
        c.send("status", {"jobs": []}, seen.append, seen.append)
        self.assertIn("key is not right", seen[-1])
        code, _ = self.f.refused("/api/jobs/%d" % jid, {"action": "cancel"}, jar=False)
        self.assertEqual(code, 401)

    def test_dashboard_cannot_send_panel_fields(self):
        jid = self.f.add(mode="views", cameras="Pool", names={"Pool": "../../evil"}, stem="../x", copy="..")
        p = json.loads(self.f.store.one("SELECT params FROM jobs WHERE id=?", jid)["params"])
        self.assertEqual((p.get("names"), p.get("copy"), p["stem"]), (None, None, "Shot"))

    def test_one_pc_needs_no_setup(self):
        self.f.store.set_options({"store": ""})
        self.f.server.hub.works_alone()
        self.pcs("Only")
        self.disk.local = [self.f.dir]                      # everything is on this PC's own drive, and that is fine here
        b = self.panel()
        self.assertEqual(b.sharing(), "")
        self.tick(b, "Pool", "Lobby")
        self.assertEqual(b.sharing(), "This PC renders them one after the other.")
        b.render()
        self.assertEqual(self.finish(b)[0]["status"], "done", b.message)
        self.assertEqual(len(os.listdir(os.path.join(self.f.dir, "data", "scene copies"))), 1)


class Vantage(PanelCase):
    def test_stills_and_animation(self):
        self.pcs("A", "B", checked={"vantage": True})
        b = self.panel()
        b.program = "vantage"
        self.tick(b, "Pool", "Lobby")
        self.rt.viewport.setCamera(self.rt.cameras[0])
        b.render()
        self.assertEqual(self.rt.exports, [("Lobby", None, None), ("Pool", None, None)])
        self.assertEqual(self.rt.viewport.camera.name, "Entrance")                          # the view is put back
        self.assertEqual(self.finish(b)[0]["status"], "done", b.jobs)
        self.assertEqual(sorted(os.listdir(self.f.out)), ["Tower_Lobby.png", "Tower_Pool.png"])
        b.tick("Lobby", False)
        b.kind, b.frames = "animation", "0-24"
        b.render()
        self.assertEqual(self.rt.exports[-1], ("Pool", 0, 24))
        self.assertEqual(self.finish(b)[0]["done"], 25)
        self.assertEqual(sorted(os.listdir(self.f.out)), ["Tower_Lobby.png", "Tower_Pool.png", "Tower_Pool_v02"])
        self.assertEqual(len(os.listdir(os.path.join(self.f.out, "Tower_Pool_v02"))), 25)

    def test_licence_limit(self):
        self.pcs("A", "B", "C", checked={"vantage": True}, seconds=.4)
        self.f.store.set_options({"limit_vantage": 1})
        b = self.panel()
        b.program = "vantage"
        self.tick(b, "Pool", "Lobby", "Entrance")
        b.render()
        self.finish(b)
        times = sorted((t["started"], t["finished"]) for t in self.f.store.q("SELECT * FROM tasks"))
        self.assertEqual(len(times), 3)
        self.assertTrue(all(b[0] >= a[1] for a, b in zip(times, times[1:])), times)

    def test_only_checked_pcs(self):
        self.pcs("A")
        b = self.panel()
        self.assertIn("No PC has passed", b.vantage())


class View(PanelCase):
    def test_clicks(self):
        self.pcs("A")
        os.makedirs(os.path.join(self.f.dir, "home", "RenderHub"))
        with open(os.path.join(self.f.dir, "home", "RenderHub", "panel.json"), "w") as fh:
            json.dump({"controller": self.f.url, "key": self.f.server.hub.panel_key}, fh)
        qt = types.ModuleType("PySide6")
        qt.QtCore, qt.QtGui, qt.QtNetwork, qt.QtWidgets = fake_qt.QtCore, fake_qt.QtGui, fake_qt.QtNetwork, fake_qt.QtWidgets
        modules = {"PySide6": qt, "pymxs": types.SimpleNamespace(runtime=self.rt),
                   "qtmax": types.SimpleNamespace(GetQMaxMainWindow=lambda: None, DisableMaxAcceleratorsOnFocus=lambda w, on: None)}
        old = os.environ.get("LOCALAPPDATA")
        os.environ["LOCALAPPDATA"] = os.path.join(self.f.dir, "home")
        self.addCleanup(lambda: os.environ.pop("LOCALAPPDATA") if old is None else os.environ.update(LOCALAPPDATA=old))
        sys.modules.update(modules)
        self.addCleanup(lambda: [sys.modules.pop(m, None) for m in list(modules) + ["renderhub_panel.view"]])
        import renderhub_panel
        p = renderhub_panel.show()
        self.assertIs(p, renderhub_panel.show())                                # a second click brings the same panel back
        self.assertEqual(p.hub.text(), "Connecting to Render Hub…")
        fake_qt.answers()
        self.assertEqual((p.hub.text(), p.go.text(), p.go.isEnabled()), ("1 PC online", "Tick a camera", False))
        self.assertEqual((p.scene_name.text(), p.count.text()), ("Tower", "Cameras, 0 of 3 ticked"))
        self.assertEqual(p.scene_way.text(), "V-Ray GPU")
        self.assertFalse(p.vantage_way.isEnabled())

        pool = p.list.items[2]
        pool.setCheckState(2)                                                   # a click on the box
        p.list.itemClicked.emit(pool)
        self.assertIsNone(self.rt.viewport.camera)
        p.list.itemClicked.emit(pool)                                           # a click on the name
        self.assertEqual(self.rt.viewport.camera.name, "Pool")
        self.assertEqual(p.go.text(), "Render 1 camera")
        p.output.type(self.f.out)
        self.rt.missing = ["gone.jpg"]
        p.go.click()
        self.assertTrue(p.ask.isVisible())
        self.assertFalse(p.go.isEnabled())
        self.rt.missing = []
        p.go_back()
        p.go.click()
        fake_qt.answers()
        self.assertIn("Sent as Tower_Pool", p.message.text())
        end = time.time() + 20
        while p.brain.working() or not p.brain.jobs:
            self.assertLess(time.time(), end)
            p.clock.fire()
            fake_qt.answers()
            time.sleep(.1)
        line = p.rows[p.brain.jobs[0]["id"]]
        self.assertEqual((line.text.text(), line.bar.now, line.stop.isVisible(), line.open.isVisible()), ("Finished", 1000, False, True))
        line.clear.click()
        self.assertEqual(p.rows, {})

        self.rt.cameras.append(fake_max.Node("Roof"))                           # a new camera in the scene
        [fn for event, fn, _ in self.rt.callbacks.scripts if event == "nodeCreated"][0]()
        p.late.fire()
        self.assertEqual([i.text() for i in p.list.items], ["Entrance", "Lobby", "Pool", "Roof"])
        p.all.click()
        self.assertEqual(p.go.text(), "Render 4 cameras")
        p.animation.click()
        self.assertTrue(p.frames.isVisible())
        self.assertEqual(p.go.text(), "Render 4 cameras, animated")
        p.format.activated.emit(1)
        self.assertEqual(p.brain.options["format"], "exr")
        p.width_box.setValue(3840), p.height_box.setValue(2160)
        self.assertEqual(p.brain.options["size"], [3840, 2160])
        self.f.server.shutdown()                                                # the controller goes away
        self.f.server.server_close()
        p.clock.fire()
        fake_qt.answers()
        self.assertIn("not answering", p.hub.text())
        p.closeEvent(None)
        self.assertEqual(self.rt.callbacks.scripts, [])


class CheckTool(unittest.TestCase):
    def run_check(self, **fake):
        d = tempfile.mkdtemp(dir=os.environ.get("TMPDIR"))
        self.addCleanup(test_farm.shutil.rmtree, d, True)
        start = os.path.join(d, "start.py")
        with open(start, "w") as fh:
            fh.write("import os, sys\nos.environ['FAKE_RENDER'] = %r\nos.execv(sys.executable, [sys.executable] + sys.argv[1:])\n" % json.dumps(dict({"seconds": .02}, **fake)))
        wrap = lambda name: [PY, start, os.path.join(ROOT, "demo", name)]          # noqa: E731
        c = check.Check(d, {"max": {"2026": wrap("fake_3dsmaxcmd.py")}, "batch": {"2026": wrap("fake_3dsmaxbatch.py")},
                            "vantage": {"installed": wrap("fake_vantage.py")}, "report": d})
        with open(os.devnull, "w") as quiet:
            real, sys.stdout = sys.stdout, quiet
            try:
                path = c.run()
            finally:
                sys.stdout = real
        with open(path, encoding="utf-8") as fh:
            return c.passed, fh.read(), d

    def test_everything_works(self):
        passed, text, home = self.run_check()
        self.assertEqual({k: passed[k] for k in ("scene", "render", "textures", "processor", "vantage")},
                         dict.fromkeys(("scene", "render", "textures", "processor", "vantage"), True), text)
        a = test_farm.Agent({"controller": "http://x", "key": "k"}, home)
        self.assertTrue(a.read_check()["vantage"])

    def test_silent_log_is_not_a_pass(self):
        passed, text, _ = self.run_check(silent=True)
        self.assertTrue(passed["render"])
        self.assertFalse(passed["processor"])
        self.assertIn("doesn't say which device", text)

    def test_vantage_that_fails(self):
        passed, text, _ = self.run_check(vantage_fails=True)
        self.assertTrue(passed["render"])
        self.assertFalse(passed["vantage"])
        self.assertIn("Offline rendering is not available", text)

    def test_no_licence(self):
        passed, text, _ = self.run_check(no_scene=True)
        self.assertFalse(passed["scene"])
        self.assertIn("Error: no license", text)


class OnePc(unittest.TestCase):
    """What install.ps1 does on a single PC, with the same files and commands. PowerShell itself is not part of this test."""

    def test_install_check_and_render(self):
        d = tempfile.mkdtemp(dir=os.environ.get("TMPDIR"))
        self.addCleanup(shutil.rmtree, d, True)
        base, panel = os.path.join(d, "RenderHub"), os.path.join(d, "ApplicationPlugins", "RenderHub")
        with open(os.path.join(ROOT, "install.ps1"), encoding="ascii") as fh:
            script = fh.read()
        parts = dict(re.findall(r"Install-Part '(\w+)' @\((.*?)\)", script))
        self.assertEqual(sorted(parts), ["controller", "pc"])
        for part, main in (("controller", "run_controller.py"), ("pc", "run_agent.py")):
            shutil.copytree(os.path.join(ROOT, "renderhub"), os.path.join(base, part, "renderhub"))
            for name in [main] + re.findall(r"'([^']+)'", parts[part]):
                shutil.copy(os.path.join(ROOT, name), os.path.join(base, part))
        shutil.copytree(PANEL, panel)
        shutil.copy(os.path.join(ROOT, "renderhub", "common.py"), os.path.join(panel, "Contents", "python", "renderhub_panel"))

        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = str(s.getsockname()[1])
        env = dict(os.environ, LOCALAPPDATA=d)
        controller = [PY, os.path.join(base, "controller", "run_controller.py"), "--port", port]
        for more in (["--only-this-pc", "yes"], ["--write-pc-files", base]):
            subprocess.run(controller + more, env=env, check=True)
        os.replace(os.path.join(base, "worker.json"), os.path.join(base, "pc", "worker.json"))
        start = os.path.join(d, "start.py")
        with open(start, "w") as fh:
            fh.write("import os, sys\nos.environ['FAKE_RENDER'] = '{\"seconds\": 0.02}'\nos.execv(sys.executable, [sys.executable] + sys.argv[1:])\n")
        wrap = lambda name: [PY, start, os.path.join(ROOT, "demo", name)]          # noqa: E731
        with open(os.path.join(base, "settings.json"), "w") as fh:
            json.dump({"max": {"2026": wrap("fake_3dsmaxcmd.py")}, "batch": {"2026": wrap("fake_3dsmaxbatch.py")}, "vantage": {"installed": wrap("fake_vantage.py")},
                       "report": d, "name": "Only-PC", "demo_ram": 64,
                       "demo_gpu": [{"name": "Test", "total": 32768, "used": 500, "load": 5, "temp": 40, "power": 60, "driver": "0"}]}, fh)
        logs = open(os.path.join(d, "out.txt"), "w+")
        self.addCleanup(logs.close)

        def run(*command):
            p = subprocess.Popen(command, env=env, stdout=logs, stderr=subprocess.STDOUT)
            self.addCleanup(p.wait)
            self.addCleanup(p.terminate)
        run(*controller)
        url, end = "http://127.0.0.1:" + port, time.time() + 15
        while True:
            try:
                test_farm.urllib.request.urlopen(url + "/api/session", timeout=5).read()
                break
            except OSError:
                self.assertLess(time.time(), end, "the controller did not start")
                time.sleep(.1)
        run(PY, os.path.join(base, "pc", "run_agent.py"), "--home", base)
        f = test_farm.Farm.__new__(test_farm.Farm)
        f.url, f.jar = url, test_farm.http.cookiejar.CookieJar()
        f.call("/api/setup", {"password": "test-only-password"})
        subprocess.run([PY, os.path.join(base, "pc", "run_check.py"), "--home", base], env=env, check=True, stdout=logs, stderr=subprocess.STDOUT)
        report, = [n for n in os.listdir(d) if n.startswith("Render Hub check")]
        with open(os.path.join(d, report), encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("The controller answers at " + url, text)
        self.assertIn("Scene copies can be saved in " + os.path.join(base, "controller-data", "scene copies"), text)
        self.assertNotIn("PROBLEM", text)

        # the panel, from the folder where 3ds Max finds it
        code = """if 1:
            import json, sys
            sys.path.insert(0, sys.argv[1])
            from renderhub_panel.client import Client, config
            got = []
            Client(config()).send("status", {"jobs": []}, got.append, got.append)
            print(json.dumps(got[0]))"""
        end = time.time() + 20
        while True:
            farm = json.loads(subprocess.run([PY, "-c", code, os.path.join(panel, "Contents", "python")], env=env, check=True, stdout=subprocess.PIPE).stdout)["farm"]
            if farm["vantage"]:
                break
            self.assertLess(time.time(), end, farm)
            time.sleep(.3)
        self.assertEqual((farm["alone"], farm["online"], farm["versions"]), (True, 1, ["2026"]))
        state = f.call("/api/state")
        self.assertEqual((state["alone"], [w["name"] for w in state["workers"]]), (True, ["Only-PC"]))

        scene, out = os.path.join(d, "Tower.max"), os.path.join(d, "out")
        open(scene, "w").close()
        jid = f.call("/api/jobs", {"kind": "max", "mode": "views", "name": "Tower", "scene": scene, "output": out, "cameras": "A\nB", "format": "png", "version": "2026"})["id"]
        self.assertEqual(f.wait(jid)["status"], "done")
        self.assertEqual(sorted(os.listdir(out)), ["Tower_A.png", "Tower_B.png"])
        names = test_farm.zipfile.ZipFile(test_farm.io.BytesIO(f.call("/api/worker-package"))).namelist()
        for n in ("run_check.py", "Check this PC.bat", "Install on this PC.bat", "worker.json", "panel.json", "renderhub/common.py", "renderhub/check.py",
                  "renderhub/max_panel/PackageContents.xml", "renderhub/max_panel/Contents/python/renderhub_panel/view.py",
                  "renderhub/max_panel/Contents/python/renderhub_panel/look/tick.png",
                  "renderhub/max_panel/Contents/python/renderhub_panel/look/InstrumentSans-Regular.ttf"):
            self.assertIn("RenderHub/" + n, names)
        subprocess.run(controller + ["--only-this-pc", "no"], env=env, check=True)
        self.assertFalse(test_farm.store_module.Store(os.path.join(base, "controller-data", "farm.db")).setting("only_this_pc"))

    def test_files_to_double_click(self):
        for name in os.listdir(ROOT):
            if name.endswith((".bat", ".ps1")):
                with open(os.path.join(ROOT, name), "rb") as fh:
                    data = fh.read()
                data.decode("ascii")
                if name.endswith(".bat"):
                    self.assertEqual(data.count(b"\n"), data.count(b"\r\n"), name)
        with open(os.path.join(ROOT, "install.ps1"), encoding="ascii") as fh:
            text = fh.read()
        for name in re.findall(r"[\w ]+\.(?:bat|ps1)\b|run_\w+\.py", text):
            self.assertTrue(os.path.exists(os.path.join(ROOT, name.strip())), name)
        bare = re.sub(r"`.", "", re.sub(r"(?m)^\s*#.*$", "", text))
        bare = re.sub(r"'[^']*'", "''", re.sub(r'"[^"]*"', lambda m: "".join(c for c in m.group() if c in "(){}"), bare))
        for a, b in ("()", "{}"):
            self.assertEqual(bare.count(a), bare.count(b), a + b)
        defined, used = set(re.findall(r"function ([\w-]+)", text)), set(re.findall(r"\b(?:Install|Stop|Start|Set|Get|Wait|Add|Remove)-(?:Part|Panel|Python|Target|Controller|Dashboard|Shortcut|Everything)\b", text))
        self.assertEqual(defined, used)


class Small(unittest.TestCase):
    def test_settings(self):
        with tempfile.TemporaryDirectory() as d:
            s = test_farm.store_module.Store(os.path.join(d, "farm.db"))
            s.set_options({"store": d, "limit_max": "3", "limit_vantage": "", "keep_days": "0", "lead": ""})
            self.assertEqual({k: s.options()[k] for k in ("store", "limit_max", "limit_vantage", "keep_days")}, {"store": d, "limit_max": 3, "limit_vantage": 0, "keep_days": 0})
            for wrong in ({"store": "renders"}, {"limit_max": "-1"}, {"keep_days": "soon"}, {"lead": "nobody"}):
                with self.assertRaises(test_farm.store_module.UserError, msg=str(wrong)):
                    s.set_options(wrong)

    def test_versions(self):
        v = lambda names, cams, kind="still": brain_module.next_versions(names, "Tower", cams, kind)       # noqa: E731
        files = [("Tower_Pool.png", False), ("Tower_Pool_v07.exr", False), ("tower_lobby0000.png", False), ("Tower_Cam1.png", False), ("Tower_Gym", True)]
        self.assertEqual(v(files, ["Pool", "Lobby", "Cam", "Gym"]), {"Pool": 8, "Lobby": 2, "Cam": 1, "Gym": 1})
        self.assertEqual(v(files, ["Pool", "Gym"], "animation"), {"Pool": 1, "Gym": 2})

    def test_renderers(self):
        self.assertEqual([renderer_kind(n) for n in ("V_Ray_GPU_7_update_1", "V_Ray_7_update_1", "CoronaRenderer", "Arnold")],
                         ["vray_gpu", "vray", "corona", ""])

    def test_old_copies_are_deleted_and_nothing_else(self):
        with tempfile.TemporaryDirectory() as d:
            s = test_farm.store_module.Store(os.path.join(d, "farm.db"))
            nas = os.path.join(d, "nas")
            s.set_options({"store": nas, "keep_days": 14})
            old, day = time.time() - 15 * 86400, "20260101-101010-"
            for name, mark, stamp in ((day + "aaaaaaaa", True, old), (day + "bbbbbbbb", False, old), (day + "cccccccc", True, time.time()),
                                      (day + "dddddddd", True, old), ("Projects", True, old)):
                os.makedirs(os.path.join(nas, name))
                open(os.path.join(nas, name, "Tower.max"), "w").close()
                if mark:
                    path = os.path.join(nas, name, orders.MARK)
                    open(path, "w").close()
                    os.utime(path, (stamp, stamp))
            jid, = [j["id"] for j in orders.place(s, {"program": "scene", "kind": "still", "name": "T", "scene": nas + "/x.max", "copy": day + "dddddddd",
                                                      "output": d, "cameras": [{"name": "A"}], "version": "2026", "renderer": "vray"})]
            self.assertEqual(orders.tidy_copies(s), [day + "aaaaaaaa"])
            self.assertEqual(sorted(os.listdir(nas)), [day + x * 8 for x in "bcd"] + ["Projects"])
            s.job_action(jid, "cancel")
            self.assertEqual(orders.tidy_copies(s), [day + "dddddddd"])
            with self.assertRaisesRegex(test_farm.store_module.UserError, "Render it again from 3ds Max"):
                s.job_action(jid, "retry")

    def test_previews(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "a.exr")
            half = lambda v: test_farm.__dict__.setdefault("struct", __import__("struct")).pack("<e", v)       # noqa: E731
            import struct
            w, h = 40, 20
            head = b"v/1\x01\x02\0\0\0" + b"channels\0chlist\0" + struct.pack("<I", 55)
            for c in b"BGR":
                head += bytes([c]) + b"\0" + struct.pack("<iBBBBii", 1, 0, 0, 0, 0, 1, 1)
            head += b"\0" + b"compression\0compression\0\1\0\0\0\0" + b"dataWindow\0box2i\0\x10\0\0\0" + struct.pack("<4i", 0, 0, w - 1, h - 1) + b"\0"
            line = half(0.0) * w + half(1.0) * w + half(.2140) * w                                             # blue, green, red
            table = b"".join(struct.pack("<Q", len(head) + h * 8 + y * (8 + len(line))) for y in range(h))
            with open(path, "wb") as fh:
                fh.write(head + table + b"".join(struct.pack("<iI", y, len(line)) + line for y in range(h)))
            rows, width = thumbs.exr(path)
            self.assertEqual((width, len(rows), tuple(rows[5][30:33])), (40, 20, (127, 255, 0)))
            with open(os.path.join(d, "broken.exr"), "wb") as fh:
                fh.write(b"v/1\x01\x02\0\0\0")
            p = thumbs.Previews()
            for n, name in enumerate(("broken.exr", "gone.png", "a.exr")):
                p.offer(1, n, os.path.join(d, name), True)
            end = time.time() + 5
            while not p.ready:
                self.assertLess(time.time(), end)
                time.sleep(.01)
            self.assertEqual([r["idx"] for r in p.ready], [2])

    def test_package(self):
        tree = ET.parse(os.path.join(PANEL, "PackageContents.xml")).getroot()
        self.assertEqual((tree.get("AutodeskProduct"), bool(tree.find("CompanyDetails") is not None)), ("3ds Max", True))
        files = [e.get("ModuleName") for e in tree.iter("ComponentEntry")]
        self.assertEqual(len(files), 3)
        for f in files:
            with open(os.path.join(PANEL, f), encoding="ascii") as fh:
                text = re.sub(r'"[^"]*"|--.*', "", fh.read())
            self.assertEqual(text.count("("), text.count(")"), f)

    def test_scripts_have_matching_brackets(self):
        from renderhub_panel import scene
        for text in (scene.READ, scene.FILES % "#missing", check.SCENE % {"dir": r"C:\x", "green": "g.png"}):
            bare = re.sub(r'@?"[^"]*"', "", text)
            self.assertEqual(bare.count("("), bare.count(")"))
            self.assertNotIn("%", bare)


if __name__ == "__main__":
    unittest.main()
