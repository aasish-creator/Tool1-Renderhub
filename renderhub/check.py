"""Check this PC: finds out what works here before a real render depends on it, and writes one report.

It makes a tiny scene with three glowing planes, red, blue and green, and a camera above each. The colour of a picture then
shows by itself whether the right camera was used. The green comes from a texture whose path is wrong on purpose, so it only
appears if 3ds Max finds textures that lie next to the scene."""
import argparse
import json
import os
import platform
import re
import struct
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.request
import uuid
import zlib

from . import VERSION
from .agent import NO_WINDOW, WINDOWS, Runner, gpus, ram_gb
from .bridges import BRIDGES
from .bridges.base import as_list
from .thumbs import png

WIDTH, HEIGHT = 256, 144
COLOURS = {"Check Red": 0, "Check Blue": 2, "Check Green": 1}          # camera: the channel that has to win
GREEN = "renderhub-check-green.png"
SCENE = r'''(
    local dir = @"%(dir)s", log = createFile (dir + @"\scene-log.txt"), t
    try (
        resetMaxFile #noPrompt
        local all = for c in RendererClass.classes collect c
        local gpu = for c in all where matchPattern (c as string) pattern:"V_Ray_GPU*" collect c
        local cpu = for c in all where matchPattern (c as string) pattern:"V_Ray*" and not matchPattern (c as string) pattern:"*GPU*" collect c
        for c in all do format "renderer\t%%\n" c to:log
        if gpu.count > 0 then renderers.current = gpu[1]() else if cpu.count > 0 do renderers.current = cpu[1]()
        format "current\t%%\n" (classof renderers.current) to:log
        try (format "vray\t%%\n" (vrayVersion()) to:log) catch ()
        local names = #("Check Red", "Check Blue", "Check Green"), colours = #(red, blue, white), cams = #()
        for i = 1 to 3 do (
            local m = VRayLightMtl color:colours[i], x = i * 2000
            if i == 3 do m.texmap = bitmaptexture filename:@"Q:\renderhub-not-there\%(green)s"
            local p = plane width:1500 length:1500 pos:[x, 0, 0] material:m
            append cams (targetcamera name:names[i] pos:[x, -1, 400] target:(targetobject pos:[x, 0, 0]))
        )
        t = timeStamp()
        format "saved\t%%\n" (saveMaxFile (dir + @"\check.max") quiet:true) to:log
        format "save ms\t%%\n" (timeStamp() - t) to:log
        for i = 1 to 2 do try (
            viewport.setCamera cams[i]
            t = timeStamp()
            vrayExportVRScene (dir + "\\" + names[i] + ".vrscene") startFrame:0 endFrame:2
            format "export ms\t%%\n" (timeStamp() - t) to:log
        ) catch (format "export failed\t%%\n" (getCurrentException()) to:log)
        local r = renderers.current
        for p in getPropNames r do try (
            if findString (p as string) "istrib" != undefined or findString (p as string) "ngine" != undefined do
                format "setting\t%% = %%\n" p (getProperty r p) to:log
        ) catch ()
    ) catch (format "failed\t%%\n" (getCurrentException()) to:log)
    close log
)
'''


def average(path):
    """Mean red, green and blue of a PNG (8 or 16 bit, with or without alpha)."""
    with open(path, "rb") as f:
        data = f.read()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    at, body, width, height, depth, kind = 8, b"", 0, 0, 0, 0
    while at < len(data):
        size, name = struct.unpack(">I4s", data[at:at + 8])
        if name == b"IHDR":
            width, height, depth, kind = struct.unpack(">IIBB", data[at + 8:at + 18])
        elif name == b"IDAT":
            body += data[at + 8:at + 8 + size]
        at += size + 12
    if kind not in (2, 6) or depth not in (8, 16):
        raise ValueError("a kind of PNG this check can't read")
    step = (3 if kind == 2 else 4) * depth // 8
    raw, stride, before, sums = zlib.decompress(body), width * step, bytearray(width * step), [0, 0, 0]
    for y in range(height):
        how, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for i in range(stride if how else 0):
            a, b, c = line[i - step] if i >= step else 0, before[i], before[i - step] if i >= step else 0
            if how == 4:
                p = a + b - c
                near = min((abs(p - a), 0, a), (abs(p - b), 1, b), (abs(p - c), 2, c))[2]
            line[i] = (line[i] + (a if how == 1 else b if how == 2 else (a + b) // 2 if how == 3 else near)) & 255
        for k in range(3):
            sums[k] += sum(line[k * depth // 8::step])
        before = line
    return [s / float(width * height) for s in sums]


def wins(path, channel):
    rgb = average(path)
    return rgb[channel] > 40 and rgb[channel] > 2 * max(v for i, v in enumerate(rgb) if i != channel)


class Bench:
    """What Runner needs from an agent."""

    def __init__(self, home, software):
        self.home, self.software, self.helpers, self.previews = home, software, {}, self

    def offer(self, *a):
        pass


class Check:
    def __init__(self, home, config=None):
        self.home, self.config, self.lines, self.passed = home, config or {}, [], {}
        self.app = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    # -- writing things down -------------------------------------------------
    def note(self, text):
        self.lines.append(text)

    def result(self, key, good, text, why=""):
        """good: True, False, or None when it could not be tried."""
        self.passed[key] = bool(good)
        line = "%-6s %s%s" % ({True: "OK", False: "PROBLEM", None: "-"}[good], text, ". " + why if why else "")
        print(line, flush=True)
        self.note(line)

    def title(self, text):
        self.note("\n== %s" % text)
        print("\n" + text, flush=True)

    # -- the parts -------------------------------------------------------------
    def facts(self):
        self.title("This PC")
        self.software = {k: b.detect(self.config.get(k)) for k, b in BRIDGES.items()}
        self.note("Render Hub %s, %s, %s threads, %s GB RAM" % (VERSION, platform.platform(), os.cpu_count(), ram_gb()))
        for g in gpus():
            self.note("Card: %(name)s, %(total)s MB, driver %(driver)s" % g)
        for kind, found in self.software.items():
            for version, exe in sorted(found.items()):
                self.note("%s %s: %s %s" % (kind, version, " ".join(as_list(exe)), self.file_version(exe)))
        helpers = BRIDGES["max"].detect_helpers(self.config.get("helpers"))
        for kind, exe in helpers.items():
            self.note("Helper for one shared picture, %s: %s" % (kind, exe))
        panel = os.path.join(os.environ.get("APPDATA", ""), "Autodesk", "ApplicationPlugins", "RenderHub", "PackageContents.xml")
        self.result("panel", os.path.isfile(panel) if WINDOWS else None, "The panel for 3ds Max is installed")
        for f in self.sharing_lists():
            self.note("Possible list of helper PCs: " + f)

    @staticmethod
    def file_version(exe):
        if not WINDOWS or not isinstance(exe, str):
            return ""
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", "(Get-Item -LiteralPath $env:HUB_FILE).VersionInfo.ProductVersion"],
                           env=dict(os.environ, HUB_FILE=exe), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                           creationflags=NO_WINDOW, timeout=60)
        return "(version %s)" % r.stdout.decode(errors="replace").strip()

    @staticmethod
    def sharing_lists():
        """Where V-Ray keeps the list of PCs that help with one picture. Only the place and size are noted."""
        out, seen = [], 0
        for base in [os.path.join(os.environ.get(v, ""), n) for v in ("LOCALAPPDATA", "APPDATA") for n in ("Autodesk", "Chaos", "Chaos Group")]:
            for folder, _, files in os.walk(base) if os.path.isabs(base) else ():
                seen += len(files)
                out += ["%s (%d bytes)" % (os.path.join(folder, f), os.path.getsize(os.path.join(folder, f))) for f in files
                        if re.search(r"vray.*(dr|distrib).*\.(cfg|ini|xml|json)$|dr.*(hosts|servers)", f, re.I)]
                if seen > 60000:
                    return out
        return out

    def network(self):
        self.title("Render Hub on the network")
        try:
            with open(os.path.join(self.home, "panel.json"), encoding="utf-8-sig") as f:
                conf = json.load(f)
        except (OSError, ValueError):
            return self.result("controller", None, "Render Hub is not installed on this PC yet, so the connection was not tried")
        sys.path.insert(0, os.path.join(self.app, "renderhub", "max_panel", "Contents", "python"))
        from renderhub_panel.client import Client
        got = {}
        try:
            Client(conf).send("status", {"jobs": []}, got.update, lambda why: got.update(why=why))
        except Exception as e:
            got["why"] = str(e)
        self.result("controller", "farm" in got, "The controller answers at " + conf.get("controller", "?"), got.get("why", ""))
        store = got.get("farm", {}).get("store")
        if not store:
            return self.result("store", None, "No folder for scene copies is set yet. Enter it in the dashboard, under Settings")
        try:
            os.makedirs(store, exist_ok=True)
            path, start, block = os.path.join(store, ".renderhub-speed-" + uuid.uuid4().hex), time.time(), os.urandom(4 << 20)
            try:
                with open(path, "wb") as f:
                    for _ in range(32):
                        f.write(block)
                    f.flush()
                    os.fsync(f.fileno())
                speed = 128 / (time.time() - start)
            finally:
                if os.path.exists(path):
                    os.remove(path)
            self.result("store", True, "Scene copies can be saved in %s, %d MB per second" % (store, speed))
        except OSError as e:
            self.result("store", False, "Scene copies can't be saved in " + store, str(e))

    def scene(self, version, folder):
        """3ds Max makes the test scene by itself, without a window."""
        exe = self.software["max"][version]
        batch = (self.config.get("batch") or {}).get(version) or os.path.join(os.path.dirname(as_list(exe)[0]), "3dsmaxbatch.exe")
        script = os.path.join(folder, "make-scene.ms")
        with open(script, "w", encoding="utf-8-sig") as f:
            f.write(SCENE % {"dir": folder, "green": GREEN})
        with open(os.path.join(folder, GREEN), "wb") as f:
            f.write(png([b"\x00\xff\x00" * 64] * 64, 64))
        start = time.time()
        try:
            r = subprocess.run(as_list(batch) + [script, "-v", "3"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               timeout=1200, creationflags=NO_WINDOW if WINDOWS else 0)
            tail = r.stdout[-3000:].decode("utf-16-le" if b"\0" in r.stdout[:200] else "utf-8", errors="replace")
        except (OSError, subprocess.SubprocessError) as e:
            tail = str(e)
        try:
            with open(os.path.join(folder, "scene-log.txt"), encoding="utf-8", errors="replace") as f:
                log = f.read()
        except OSError:
            log = ""
        self.note("Starting 3ds Max and making the scene took %d s.\n%s" % (time.time() - start, log.strip() or tail.strip()))
        made = os.path.isfile(os.path.join(folder, "check.max"))
        self.result("scene", made, "3ds Max %s makes a test scene" % version, "" if made else "The report has its messages")
        return log if made else None

    def render(self, kind, folder, label, camera, **more):
        """Runs one picture through the same code as a real render. Returns (path or None, log)."""
        params = {"scene": os.path.join(folder, "check.max"), "output": os.path.join(folder, "out"), "format": "png", "stem": label, "timeout": 20,
                  "width": WIDTH, "height": HEIGHT, "names": {camera: label}, "version": more.pop("version", "")}
        task = {"id": uuid.uuid4().hex, "job": 0, "name": "check", "kind": kind, "mode": "views", "role": "render", "device": more.pop("device", "gpu"),
                "units": more.pop("units", [{"idx": 0, "label": camera, "frame": 0}]), "params": dict(params, **more.pop("params", {}))}
        task.update(more)
        r, start = Runner(task, Bench(folder, self.software)), time.time()
        r.run()
        log = r.result["log"]
        extra = os.path.join(tempfile.gettempdir(), "VRayLog.txt")
        if kind == "max" and os.path.isfile(extra) and os.path.getmtime(extra) > start:
            with open(extra, encoding="utf-8", errors="replace") as f:
                log += "\n[VRayLog.txt]\n" + f.read()[-20000:]
        self.note("\n-- %s, %s, %d s: %s %s\n%s" % (kind, label, time.time() - start, r.result["status"], r.result["error"], log[-6000:]))
        return [u["file"] for u in r.result["done"]], log

    def colour(self, files, camera):
        try:
            return bool(files) and wins(files[0], COLOURS[camera])
        except (OSError, ValueError, zlib.error) as e:
            self.note("The picture could not be read: %s" % e)
            return False

    def max_tests(self, version, folder):
        self.title("3ds Max %s" % version)
        log = self.scene(version, folder)
        if log is None:
            return
        print("       3ds Max now starts a few times. This takes a while.", flush=True)
        files, first = self.render("max", folder, "red", "Check Red", version=version)
        good = self.colour(files, "Check Red")
        self.result("render", good, "3ds Max renders the camera it is told to", "" if good else "The report has its messages")
        files, _ = self.render("max", folder, "green", "Check Green", version=version)
        good = self.colour(files, "Check Green")
        self.result("textures", good, "Textures next to a scene copy are found")
        if not re.search(r"current\tV_Ray_GPU", log):
            return self.result("processor", None, "V-Ray GPU is not installed, so the switch to the processor was not tried")
        files, second = self.render("max", folder, "processor", "Check Red", version=version, device="cpu", params={"processor": True})
        good, uses = self.colour(files, "Check Red"), lambda text: [l for l in text.splitlines() if re.search(  # noqa: E731
            r"c\+\+/cpu|\bdevices?\b.*(cpu|intel|amd|ryzen|xeon|threadripper)", l, re.I) and "[Render Hub]" not in l]
        shown = uses(second) and not uses(first)
        self.result("processor", bool(good and shown), "V-Ray GPU can use the processor of this PC", "" if good and shown else
                    "The picture is right, but V-Ray's log doesn't say which device it used" if good else "The picture is missing or wrong")

    def vantage_tests(self, folder):
        self.title("Vantage")
        if not self.software["vantage"]:
            return self.result("vantage", None, "Vantage is not installed")
        good, why = True, ""
        for camera in ("Check Red", "Check Blue"):
            scene = os.path.join(folder, camera + ".vrscene")
            if not os.path.isfile(scene):
                return self.result("vantage", False, "Vantage renders from the command line", "V-Ray did not export the test scene")
            files, _ = self.render("vantage", folder, "vantage-" + camera[6:].lower(), camera, params={"scene": scene})
            if not self.colour(files, camera):
                good, why = False, "The picture for %s is missing or wrong" % camera
                break
        if good:
            files, _ = self.render("vantage", folder, "vantage-frames", "", mode="frames", units=[{"idx": i, "label": str(i), "frame": i} for i in range(3)],
                                   params={"scene": os.path.join(folder, "Check Red.vrscene")})
            good, why = len(files) == 3, "" if len(files) == 3 else "%d of 3 frames were written" % len(files)
        self.result("vantage", good, "Vantage renders from the command line", why)

    # -- all of it -----------------------------------------------------------------
    def run(self):
        print("Render Hub checks what this PC can do. Your scenes are not touched.", flush=True)
        with tempfile.TemporaryDirectory(prefix="renderhub-check-") as folder:
            versions = lambda: sorted(self.software["max"])         # noqa: E731
            for part in (self.facts, self.network, lambda: self.max_tests(versions()[-1], folder) if versions() else self.result(
                    "render", None, "3ds Max is not installed"), lambda: self.vantage_tests(folder)):
                try:
                    part()
                except Exception:
                    self.note(traceback.format_exc())
                    self.result("check", False, "This part of the check stopped", "The report has the details")
        return self.save()

    def save(self):
        name = "Render Hub check %s.txt" % re.sub(r"[^\w-]", "-", platform.node() or "PC")
        places = [self.config.get("report")] + [os.path.join(os.environ[v], "Desktop") for v in ("OneDrive", "USERPROFILE") if os.environ.get(v)] + [self.home]
        folder = next(p for p in places if p and os.path.isdir(p))
        path = os.path.join(folder, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(self.lines) + "\n")
        os.makedirs(self.home, exist_ok=True)
        with open(os.path.join(self.home, "check.json"), "w", encoding="utf-8") as f:
            json.dump({"passed": self.passed, "when": time.strftime("%Y-%m-%d %H:%M"), "report": path}, f, indent=2)
        print("\nThe report is here: " + path, flush=True)
        return path


def main():
    ap = argparse.ArgumentParser(description="Checks what this PC can render")
    ap.add_argument("--home", default=os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "RenderHub"))
    a = ap.parse_args()
    sys.stdout.reconfigure(errors="replace")       # an old console can't show every letter of a path
    config = {}
    own = os.path.join(a.home, "settings.json")
    if os.path.isfile(own):
        with open(own, encoding="utf-8-sig") as f:
            config = json.load(f)
    Check(a.home, config).run()
