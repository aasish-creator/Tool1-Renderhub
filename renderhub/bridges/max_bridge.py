"""3ds Max with V-Ray or Corona, through 3dsmaxcmd.exe (switches as in Autodesk's 2026 help)."""
import glob
import os
import re
import shutil

from ..common import compact_frames, safe_name
from .base import Plan, SetupError, as_list, name_pattern, need_file, need_folder, vray_env

# Runs inside 3ds Max before the first frame. It notes the renderer and switches the renderer's own
# distributed rendering on only when several PCs share one still. Left on during an animation,
# every PC would pull in all the others.
PRE_RENDER = """(
    local r = renderers.current
    local f = createFile @"%(info)s"
    format "renderer=%%\\n" (classof r as string) to:f
    for p in #(#system_distributedRender, #dr_enable) do (
        if isProperty r p do (
            try (setProperty r p %(together)s; format "%%=%%\\n" (p as string) (getProperty r p) to:f)
            catch (format "could not set %%\\n" (p as string) to:f)
        )
    )
    close f
)
"""


class MaxBridge:
    kind = "max"

    def detect(self, overrides):
        found = {}
        for path in glob.glob(r"C:\Program Files\Autodesk\3ds Max 20*\3dsmaxcmd.exe"):
            found[re.search(r"3ds Max (\d{4})", path).group(1)] = path
        found.update(overrides or {})
        return found

    def detect_helpers(self, overrides):
        """Programs that let this PC join in on one large still."""
        places = {
            "vray": [r"C:\Program Files\Autodesk\3ds Max 20*\vrayspawner*.exe"],
            "vray_gpu": [r"C:\Program Files\Chaos\V-Ray\3ds Max 20*\bin\vraystdspawner.exe",
                         r"C:\Program Files\Chaos Group\V-Ray\3ds Max 20*\bin\vraystdspawner.exe"],
            "corona": [r"C:\Program Files\Chaos\Corona\*\DR Server\DrServer.exe",
                       r"C:\Program Files\Corona\*\DR Server\DrServer.exe"],
        }
        found = {}
        for renderer, patterns in places.items():
            hits = sorted(p for pattern in patterns for p in glob.glob(pattern))
            if hits:
                found[renderer] = hits[-1]
        found.update(overrides or {})
        return found

    def helper_command(self, task, helpers):
        exe = helpers.get(task["params"]["renderer"])
        version = task["params"].get("version", "")
        if isinstance(exe, str) and version:       # use the spawner that belongs to the chosen 3ds Max
            other = re.sub(r"3ds Max \d{4}", "3ds Max " + version, exe)
            other = re.sub(r"vrayspawner\d{4}", "vrayspawner" + version, other)
            exe = other if os.path.isfile(other) else exe
        if not exe:
            raise SetupError("The helper program for this renderer is not installed on this PC.")
        return as_list(exe)

    def prepare(self, task, software, temp, say):
        p = task["params"]
        exe = software.get(p["version"])
        if not exe:
            raise SetupError("3ds Max %s is not installed on this PC." % p["version"])
        need_file(p["scene"], "scene")
        need_folder(p["output"])
        ext, stem, unit = "." + p["format"], p["stem"], task["units"][0]
        info = os.path.join(temp, "scene-info.txt")
        script = os.path.join(temp, "before-render.ms")
        with open(script, "w", encoding="utf-8-sig") as f:
            f.write(PRE_RENDER % {"info": info, "together": "true" if task["role"] == "lead" else "false"})
        args = ["-rfw:0", "-v:5", "-preRenderScript:" + script]
        if p.get("width"):
            args += ["-width:%d" % p["width"], "-height:%d" % p["height"]]
        camera, folder, collect = p.get("camera"), p["output"], None

        if task["mode"] == "frames":
            out = os.path.join(folder, stem + "_" + ext)
            args.append("-frames:" + compact_frames([u["frame"] for u in task["units"]]))
            patterns = {u["idx"]: name_pattern(r"%s_0*%d%s" % (re.escape(stem), u["frame"], re.escape(ext))) for u in task["units"]}
        elif task["mode"] == "views":
            camera = unit["label"]
            base = (p.get("names") or {}).get(camera) or "%s_%s" % (stem, safe_name(camera))
            out = os.path.join(folder, base + ext)
            args += ["-stillFrame", "-frames:%d" % unit["frame"]]
            patterns = {unit["idx"]: self.still(base, unit["frame"], ext)}
        elif task["mode"] == "together":
            out = os.path.join(folder, stem + ext)
            args += ["-stillFrame", "-frames:%d" % unit["frame"]]
            patterns = {unit["idx"]: self.still(stem, unit["frame"], ext)}
        else:
            # 3ds Max renders the strips and joins them itself (-strip and -stitch). Each strip goes to a folder of
            # its own first, because the names 3ds Max gives them are not documented.
            final, strips = folder, os.path.join(folder, "_strips", "%s-%s" % (stem, task["job"]))
            args += ["-stillFrame", "-frames:%d" % p["frame"]]
            if task["role"] == "join":
                folder = strips
                args.append("-stitch:%d,%d" % (p["strips"], p["overlap"]))
                pattern = self.still(stem, p["frame"], ext)

                def collect(files):
                    whole = [f for f in files if pattern.fullmatch(os.path.basename(f))]
                    if not whole:
                        return {}
                    target = os.path.join(final, stem + ext)
                    os.replace(whole[0], target)
                    return {unit["idx"]: target}
            else:
                folder = os.path.join(strips, "part-%d" % unit["frame"])
                shutil.rmtree(folder, ignore_errors=True)
                args.append("-strip:%d,%d,%d" % (p["strips"], p["overlap"], unit["frame"]))
                pattern = name_pattern(r".+" + re.escape(ext))

                def collect(files):
                    kept = None
                    for f in files:
                        target = os.path.join(strips, os.path.basename(f))
                        os.replace(f, target)
                        kept = kept or target
                    shutil.rmtree(folder, ignore_errors=True)
                    return {unit["idx"]: kept} if kept else {}
            need_folder(folder)
            out = os.path.join(folder, stem + ext)
            patterns = {unit["idx"]: pattern}

        if camera:
            args.append("-camera:" + camera)
        cmd = as_list(exe) + args + ["-outputName:" + out, p["scene"]]
        return Plan(cmd, folder, patterns, collect=collect, env=vray_env(task))

    @staticmethod
    def still(base, frame, ext):
        return name_pattern(r"%s(?:[._-]?0*%d)?%s" % (re.escape(base), frame, re.escape(ext)))

    def explain(self, temp, lines):
        """Extra facts for the log, written by the script that ran inside 3ds Max."""
        try:
            with open(os.path.join(temp, "scene-info.txt"), encoding="utf-8", errors="replace") as f:
                return f.read().strip()
        except OSError:
            return ""
