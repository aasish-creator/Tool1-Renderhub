"""What the panel knows and decides. It has no buttons, so it can be tested without 3ds Max."""
import collections
import json
import os
import re
import socket
import time
import uuid

try:
    from .common import file_name, parse_frames
except ImportError:
    from renderhub.common import file_name, parse_frames

FORMATS = ("png", "exr", "jpg", "tif")
DEFAULTS = {"format": "png", "priority": 50, "share": "auto", "processor": None, "size": None}
KEEP_JOBS = 12
FULL_PATH = re.compile(r"\\\\[^\\]+\\[^\\]|[A-Za-z]:\\" + ("" if os.name == "nt" else "|/"))
MOST_CAMERAS = 500              # the controller takes no more at once
NAMES = {"vray_gpu": "V-Ray GPU", "vray": "V-Ray", "corona": "Corona"}


def next_versions(listing, scene, cameras, kind):
    """The first version number that no picture in the output folder has yet. listing: [(name, is a folder)]"""
    bases = {camera: file_name(scene, camera, 1).lower() for camera in cameras}
    used, lengths = dict.fromkeys(bases.values(), 0), sorted({len(b) for b in bases.values()})
    rest = re.compile(r"(?:_v(\d+))?" + ("" if kind == "animation" else r"(?:[._-]?\d{4,})?\.\w+"))
    for name, folder in listing:                    # one look per file: a folder can hold tens of thousands
        name = name.lower()
        for n in lengths if folder == (kind == "animation") else ():
            if name[:n] in used:
                m = rest.fullmatch(name, n)
                if m:
                    used[name[:n]] = max(used[name[:n]], int(m.group(1) or 1))
    return {camera: used[base] + 1 for camera, base in bases.items()}


def remembered(m):
    """What the panel wrote down last time. Anything that is damaged is left out, so the panel always opens."""
    m = m if isinstance(m, dict) else {}
    scenes, jobs, last = m.get("scenes"), m.get("jobs"), m.get("last")
    whole = lambda v, low, high: isinstance(v, int) and not isinstance(v, bool) and low <= v <= high      # noqa: E731
    text = lambda v: v if isinstance(v, str) else ""      # noqa: E731

    def options(o):
        o, out = o if isinstance(o, dict) else {}, dict(DEFAULTS)
        for key, choices in (("format", FORMATS), ("priority", (90, 50, 10)), ("share", ("auto", "one")), ("processor", (None, True, False))):
            if any(o.get(key) is c or type(o.get(key)) is type(c) and o.get(key) == c for c in choices):
                out[key] = o.get(key)
        size = o.get("size")
        if isinstance(size, list) and len(size) == 2 and all(whole(v, 1, 32768) for v in size):
            out["size"] = size
        return out

    def scene(s):
        return {"ticked": [c for c in s["ticked"] if isinstance(c, str)] if isinstance(s.get("ticked"), list) else [],
                "kind": "animation" if s.get("kind") == "animation" else "still", "program": "vantage" if s.get("program") == "vantage" else "scene",
                "output": text(s.get("output")), "frames": text(s.get("frames")), "options": options(s.get("options"))}
    return {"scenes": {k: scene(s) for k, s in scenes.items() if isinstance(s, dict)} if isinstance(scenes, dict) else {},
            "jobs": [j for j in jobs if whole(j, 1, 10 ** 15)][:KEEP_JOBS] if isinstance(jobs, list) else [],
            "last": {"options": options(last.get("options"))} if isinstance(last, dict) else {}}


def count(n, word):
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def short(names, most=6):
    return "\n".join(names[:most]) + ("\nand %d more" % (len(names) - most) if len(names) > most else "")


class Brain:
    """scene: scene.Scene, disk: the module disk, send(action, data, ok, bad): client.Client.send or its Qt twin."""

    def __init__(self, scene, disk, send):
        self.scene, self.disk, self.send = scene, disk, send
        self.facts, self.farm, self.jobs = {"file": None, "cameras": [], "name": ""}, None, []
        self.offline = ""               # why the controller can't be reached
        self.unread = ""                # why 3ds Max could not read the scene
        self.message, self.questions = "", []        # what the panel shows under the button
        self.wrong = False              # True when the message says why something did not work
        self.ticked, self.kind, self.program, self.output, self.frames = [], "still", "scene", "", ""
        self.options, self.busy = dict(DEFAULTS), False
        self.changed = lambda: None     # the view hooks in here
        try:
            with open(disk.memory_file(), encoding="utf-8") as f:
                self.memory = remembered(json.load(f))
        except (OSError, ValueError, RecursionError):
            self.memory = remembered(None)

    # -- the scene ---------------------------------------------------------
    def refresh(self):
        """Looks at the open scene again: a camera may have been added, renamed or deleted. False when 3ds Max can't say."""
        try:
            before, self.facts = self.facts, self.scene.read()
        except Exception as e:                      # it is busy, or something in the scene is broken
            self.unread = "3ds Max could not read the scene (%s). Try again in a moment." % (str(e).strip().splitlines() or ["no reason given"])[0][:200]
            self.say(self.unread, True)
            return False
        if self.unread and self.message == self.unread:
            self.message = ""
        self.unread = ""
        cams = self.cameras()
        if before["file"] != self.facts["file"] or before["file"] is None:
            known = self.memory["scenes"].get(self.facts["file"].lower()) or {}
            last = self.memory.get("last") or {}
            self.ticked = [c for c in known.get("ticked") or [] if c in cams] or (cams if len(cams) == 1 else [])
            self.kind = known.get("kind") or "still"
            self.program = known.get("program") or "scene"
            self.output = known.get("output") or ""
            self.options = dict(DEFAULTS, **{k: v for k, v in (known.get("options") or last.get("options") or {}).items() if k in DEFAULTS})
            self.message, self.questions = "", []
            self.frames = known.get("frames") or ""
        else:
            here = set(cams)
            self.ticked = [c for c in self.ticked if c in here]
        self.changed()
        return True

    def cameras(self):
        """Each name once, in reading order: Camera2 comes before Camera10."""
        return sorted(set(self.facts["cameras"]), key=lambda n: [(0, int(p), "") if p.isdigit() else (1, 0, p) for p in re.split(r"(\d+)", n.lower()) if p])

    def tick(self, camera, on):
        ticked = set(self.ticked) - {camera} | ({camera} if on else set())
        self.ticked = [c for c in self.cameras() if c in ticked]
        self.questions = []
        self.changed()

    def tick_all(self, on, only=None):
        some = set(self.cameras() if only is None else only)
        ticked = set(self.ticked) | some if on else set(self.ticked) - some
        self.ticked = [c for c in self.cameras() if c in ticked]
        self.questions = []
        self.changed()

    def scene_frames(self):
        return "%d-%d" % (self.facts.get("start", 0), self.facts.get("end", 0))

    def button(self):
        n = len(self.ticked)
        if not n:
            return "Tick a camera"
        return ("Render %s" if self.kind == "still" else "Render %s, animated") % count(n, "camera")

    def renderer(self):
        """The name on the first of the two renderer buttons."""
        return NAMES.get(self.facts.get("renderer"), self.facts.get("renderer_name", "").replace("_", " ") or "Scene renderer")

    def vantage(self):
        """None when Vantage can be used, otherwise the reason why not."""
        if not self.farm:
            return "Render Hub is not connected."
        if not self.farm["vantage"]:
            return "No PC has passed the Vantage test yet. Run Check this PC on one that has Vantage."
        if self.facts.get("renderer") not in ("vray", "vray_gpu"):
            return "Vantage needs a scene that is set to V-Ray."
        return None

    def sharing(self):
        """One sentence on who will render this."""
        n, farm = len(self.ticked), self.farm
        if not farm or not n:
            return ""
        if not farm["online"]:
            return "No PC is online. The render waits until one is."
        if farm["pcs"] == 1:
            return "This PC renders %s." % ("it" if n == 1 else "them one after the other") if farm["alone"] else "One PC renders this."
        if self.kind == "animation":
            return "%s share the frames." % count(farm["online"], "PC")
        if n > 1:
            return "%s take one camera each." % count(min(n, farm["online"]), "PC")
        if self.program == "scene" and farm["shares"] and self.options["share"] != "one" and self.facts.get("renderer"):
            return "%s work on this picture together." % count(farm["online"], "PC")
        return "One PC renders this picture."

    # -- before a render ---------------------------------------------------
    def problems(self):
        """(reasons it can't start, things to know before it starts)"""
        stops, warnings, farm, f = [], [], self.farm, self.facts
        if not farm:
            return ["Render Hub is not connected. " + self.offline], []
        if not self.ticked:
            return ["Tick at least one camera."], []
        if len(self.ticked) > MOST_CAMERAS:
            stops.append("That is more than %d cameras. Send them in several renders." % MOST_CAMERAS)
        names = collections.Counter(c.lower() for c in f["cameras"])                # 3ds Max finds cameras without looking at capitals
        twice = list({c.lower(): c for c in self.ticked if names[c.lower()] > 1}.values())
        if twice:
            stops.append("More than one camera is called %s. Rename one of them, so the right one is rendered." % " and ".join(twice[:6]))
        if any(c != c.strip() or not c for c in self.ticked):
            stops.append("A camera has no name, or its name starts or ends with a space. Rename it.")
        bad = [c for c in self.ticked if '"' in c]
        if bad:
            stops.append("Take the quotation marks out of this camera's name: " + bad[0])
        if self.kind == "animation":
            try:
                ranges = parse_frames(self.frames or self.scene_frames())
                if self.program == "vantage" and (len(ranges) > 1 or len(ranges[0]) != ranges[0][-1] - ranges[0][0] + 1):
                    stops.append("Vantage renders one unbroken range of frames, for example 0-299.")
            except ValueError as e:
                stops.append(str(e))
        if self.program == "vantage" and self.vantage():
            stops.append(self.vantage())
        if self.program == "vantage" and self.options["format"] == "tif":
            stops.append("Vantage saves PNG, EXR or JPG. Choose one of those.")
        if self.program == "scene" and farm["versions"] and f["version"] not in farm["versions"]:
            stops.append("No PC has 3ds Max %s. They have %s." % (f["version"], ", ".join(farm["versions"])))
        out = self.folder()
        if not self.output:
            stops.append("Choose an output folder.")
        elif not FULL_PATH.match(out):                  # checked first: trying to save there would create it somewhere on this PC
            stops.append("Give the full path of the output folder, for example \\\\NAS\\Renders.")
        elif self.disk.is_local(out) and not farm["alone"]:
            stops.append("The other PCs can't save to %s. Choose a folder on the NAS." % self.output)
        else:
            why = self.disk.can_write(out)
            if why:
                stops.append("Nothing can be saved in %s (%s)." % (self.output, why))
        if not farm["store"]:
            stops.append("Render Hub needs a shared folder for scene copies. Enter it once in the dashboard, under Settings.")
        else:
            why = self.disk.can_write(farm["store"])
            if why:
                stops.append("The folder for scene copies can't be reached: %s (%s)." % (farm["store"], why))
        if stops:
            return stops, []
        missing = self.scene.files(missing=True)
        if missing:
            warnings.append("%s missing. Those surfaces will look wrong:\n%s" % (
                "1 texture is" if len(missing) == 1 else "%d textures are" % len(missing), short(missing)))
        local = self.local_files()
        names = [os.path.basename(p.replace("\\", "/")).lower() for p in local]
        same = sorted({n for n in names if names.count(n) > 1})
        if local and self.program == "vantage":
            warnings.append("%s on this PC's own drive. The other PCs can't see them in Vantage:\n%s" % (
                "1 texture is" if len(local) == 1 else "%d textures are" % len(local), short(local)))
        elif same:
            warnings.append("Different textures on this PC's own drive have the same name, so the other PCs may use the wrong one:\n" + short(same))
        return stops, warnings

    def folder(self):
        """The output folder. Windows puts quotation marks around a copied path, and some people type / for \\."""
        text = self.output.strip().strip('"').strip()
        return self.disk.full(text.replace("/", "\\") if re.match(r"[A-Za-z]:|//", text) else text)

    def local_files(self):
        """Files on this PC's own drives. They travel with the scene copy, unless this PC does all the work."""
        if self.farm["alone"]:
            return []
        return [p for p in self.scene.files() if self.disk.is_local(p) and os.path.isfile(p)]

    # -- the render ----------------------------------------------------------
    def say(self, text, wrong=False):
        self.message, self.wrong = text, wrong
        self.changed()

    def render(self, anyway=False):
        if self.busy:
            return
        self.busy, self.questions = True, []
        try:
            if not self.refresh():
                return self.stop_here(self.unread)
            self.say("Checking the scene…")
            stops, warnings = self.problems()
            if stops:
                return self.stop_here("\n".join(stops))
            if warnings and not anyway:
                self.questions = warnings
                return self.stop_here("")
            order = self.prepare()
        except Exception as e:             # whatever 3ds Max or the NAS answers, the panel has to stay usable
            return self.stop_here("That did not work: %s" % e)
        if order:
            self.say("Sending…")
            # When the answer gets lost, the same order goes out once more. The controller knows it by its scene copy, so nothing is rendered twice.
            self.send("render", order, self.sent, lambda why: self.send("render", order, self.sent, self.stop_here))

    def stop_here(self, text):
        self.busy = False
        self.say(text, True)

    def prepare(self):
        """Saves the scene copy and describes the render. Returns None when something went wrong."""
        f, farm, o = self.facts, self.farm, self.options
        out, name = self.folder(), time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8]
        folder = os.path.join(farm["store"], name)
        os.makedirs(folder)
        with open(os.path.join(folder, ".renderhub-copy"), "w", encoding="utf-8") as mark:
            mark.write("Copy of %s for Render Hub. It is deleted by itself.\n" % (f["file"] or "an unsaved scene"))
        versions = next_versions(self.disk.listing(out), f["name"], self.ticked, self.kind)
        width, height = o["size"] or (f.get("width") or 0, f.get("height") or 0)
        order = {"name": f["name"], "copy": name, "output": out, "kind": self.kind, "program": self.program, "renderer": f["renderer"],
                 "version": f["version"], "cameras": [{"name": c, "version": versions[c]} for c in self.ticked], "frame": max(0, f.get("now") or 0),
                 "frames": self.frames or self.scene_frames(), "width": width, "height": height, "format": o["format"], "priority": o["priority"],
                 "share": o["share"], "who": socket.gethostname(),
                 "processor": f["renderer"] == "vray_gpu" and (farm["processor"] if o["processor"] is None else o["processor"])}
        if self.program == "vantage":
            order["scenes"], frames = {}, None
            if self.kind == "animation":
                span = parse_frames(order["frames"])[0]
                frames = (span[0], span[-1])
            for n, camera in enumerate(self.ticked):
                self.say("Exporting for Vantage, %d of %d. 3ds Max waits until this is done…" % (n + 1, len(self.ticked)))
                path = os.path.join(folder, "%02d_%s.vrscene" % (n + 1, file_name(f["name"], camera, 1)))
                if not self.scene.export(camera, path, frames):
                    self.stop_here("V-Ray could not export %s for Vantage." % camera)
                    return None
                order["scenes"][camera] = path
        else:
            local = self.local_files()
            if local:
                self.say("Copying %s…" % count(len(local), "texture"))
                for p in local:
                    self.disk.copy(p, folder)
            self.say("Saving a copy of the scene. 3ds Max waits until this is done…")
            order["scene"] = os.path.join(folder, file_name(f["name"], "", 1) + ".max")
            if not self.scene.save_copy(order["scene"]):
                self.stop_here("3ds Max could not save a copy of the scene in %s." % folder)
                return None
        return order

    def sent(self, answer):
        ids = [j["id"] for j in answer["jobs"]]
        self.memory["jobs"] = (ids[::-1] + self.memory["jobs"])[:KEEP_JOBS]
        self.remember()
        self.busy = False
        cams = {c: n for j in answer["jobs"] for c, n in j["cameras"].items()}
        first = next(iter(cams.values()))
        self.say("Sent as %s%s. You can keep working." % (first, " and %d more" % (len(cams) - 1) if len(cams) > 1 else ""))
        self.status()

    def remember(self):
        """Next time this scene is opened, the panel looks the way it was left."""
        if self.facts["file"]:
            scenes = self.memory["scenes"]
            scenes.pop(self.facts["file"].lower(), None)
            scenes[self.facts["file"].lower()] = {"ticked": self.ticked, "kind": self.kind, "program": self.program, "output": self.output,
                                                  "frames": self.frames, "options": self.options}
            while len(scenes) > 200:
                scenes.pop(next(iter(scenes)))
        self.memory["last"] = {"options": dict(self.options, size=None)}
        path = self.disk.memory_file()
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path + ".new", "w", encoding="utf-8") as f:
                json.dump(self.memory, f, indent=1)
            os.replace(path + ".new", path)
        except OSError:
            pass

    # -- afterwards ------------------------------------------------------------
    def status(self):
        self.send("status", {"jobs": self.memory["jobs"]}, self.heard, self.lost)

    def heard(self, answer):
        self.farm, self.jobs, self.offline = answer["farm"], answer["jobs"], ""
        self.changed()

    def lost(self, why):
        self.farm, self.offline = None, why
        self.changed()

    def working(self):
        return any(j["status"] in ("queued", "running") for j in self.jobs)

    def stop(self, job):
        self.send("stop", {"job": job}, lambda _: self.status(), lambda why: self.say(why, True))

    def forget(self, job):
        self.memory["jobs"] = [j for j in self.memory["jobs"] if j != job]
        self.jobs = [j for j in self.jobs if j["id"] != job]
        self.remember()
        self.changed()


def job_line(j):
    """(state, text, share finished) of one render, in the person's words."""
    share = min(1.0, (j["done"] + j.get("part", 0)) / float(j["total"] or 1))
    if j["status"] == "done":
        return "done", "Finished", 1.0
    if j["status"] in ("failed", "cancelled"):
        why = j["note"] or next((c[3] for c in j["cameras"] if c[3]), "")
        return j["status"], "Stopped" if j["status"] == "cancelled" else why or "Failed", share
    if j["status"] == "paused":
        return "paused", "Paused in the dashboard", share
    if j["waiting"]:
        return "waiting", j["waiting"], share
    text = "%d of %d done" % (j["done"], j["total"]) if j["total"] > 1 else "Rendering, %d%%" % round(share * 100)
    left = j["eta"]
    if left:
        text += ", about %s left" % ("%d s" % left if left < 60 else "%d min" % round(left / 60) if left < 5400 else "%.1f h" % (left / 3600))
    return "running", text, share
