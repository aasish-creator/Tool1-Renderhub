"""Chaos Vantage through vantage_console.exe (switches as in Chaos's Vantage 3 help).

Vantage has no way to share one picture between PCs. The panel in 3ds Max writes one .vrscene per camera, so the
camera never has to be chosen here."""
import glob
import os
import re

from .base import Plan, SetupError, as_list, name_pattern, need_file, need_folder
from .max_bridge import MaxBridge

FORMATS = ("exr", "png", "jpg")


class VantageBridge:
    kind = "vantage"

    def detect(self, overrides):
        found = {}
        for path in glob.glob(r"C:\Program Files\Chaos Group\Vantage*\vantage_console.exe") + \
                glob.glob(r"C:\Program Files\Chaos\Vantage*\vantage_console.exe"):
            found["installed"] = path
        found.update(overrides or {})
        return found

    def prepare(self, task, software, temp, say):
        p, unit = task["params"], task["units"][0]
        if not software:
            raise SetupError("Vantage is not installed on this PC.")
        if p["format"] not in FORMATS:
            raise SetupError("Vantage saves EXR, PNG or JPG. Choose one of those.")
        scene = (p.get("scenes") or {}).get(unit["label"]) or p["scene"]
        need_file(scene, "scene exported for Vantage")
        need_folder(p["output"])
        ext, stem = "." + p["format"], p["stem"]
        args = ["-sceneFile=" + scene, "-quiet"]
        if p.get("width"):
            args += ["-outputWidth=%d" % p["width"], "-outputHeight=%d" % p["height"]]
        if task["mode"] == "frames":
            frames = [u["frame"] for u in task["units"]]
            args.append("-frames=%d-%d" % (frames[0], frames[-1]))
            out = os.path.join(p["output"], stem + "_" + ext)
            patterns = {u["idx"]: name_pattern(r"%s_[._-]?0*%d%s" % (re.escape(stem), u["frame"], re.escape(ext))) for u in task["units"]}
        else:
            base = (p.get("names") or {}).get(unit["label"]) or "%s_%s" % (stem, unit["label"])
            out = os.path.join(p["output"], base + ext)
            patterns = {unit["idx"]: MaxBridge.still(base, unit["frame"], ext)}
        return Plan(as_list(software[sorted(software)[-1]]) + args + ["-outputFile=" + out], p["output"], patterns)

    def explain(self, temp, lines):
        return ""
