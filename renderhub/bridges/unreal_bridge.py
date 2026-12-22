"""Unreal Engine through Movie Render Queue, using our own executor in renderhub/unreal."""
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess

from .base import Plan, SetupError, as_list, name_pattern, need_file, need_folder

EXECUTOR_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "unreal")
LAUNCHER_FILE = r"C:\ProgramData\Epic\UnrealEngineLauncher\LauncherInstalled.dat"
EDITOR = r"Engine\Binaries\Win64\UnrealEditor-Cmd.exe"
NOT_COPIED = ["Saved", "Intermediate", "DerivedDataCache", ".git", ".vs"]


def object_path(path):
    """/Game/Shots/Shot01 -> /Game/Shots/Shot01.Shot01"""
    last = path.rsplit("/", 1)[1]
    return path if "." in last else "%s.%s" % (path, last)


class UnrealBridge:
    kind = "unreal"

    def detect(self, overrides):
        roots = {}
        for path in glob.glob(r"C:\Program Files\Epic Games\UE_5.*"):
            roots[path.rsplit("UE_", 1)[1]] = path
        try:
            with open(LAUNCHER_FILE, encoding="utf-8") as f:
                for item in json.load(f).get("InstallationList", []):
                    m = re.fullmatch(r"UE_(5\.\d+)", item.get("AppName", ""))
                    if m:
                        roots[m.group(1)] = item["InstallLocation"]
        except (OSError, ValueError, KeyError):
            pass
        found = {v: os.path.join(r, EDITOR) for v, r in roots.items() if os.path.isfile(os.path.join(r, EDITOR))}
        found.update(overrides or {})
        return found

    def prepare(self, task, software, temp, say):
        p = task["params"]
        need_file(p["scene"], "project")
        need_folder(p["output"])
        try:
            with open(p["scene"], encoding="utf-8-sig") as f:
                project = json.load(f)
        except (OSError, ValueError):
            raise SetupError("The project file could not be read: %s" % p["scene"])
        version = p.get("version") or str(project.get("EngineAssociation") or "")
        exe = software.get(version)
        if not exe:
            raise SetupError("The project needs Unreal Engine %s, which is not installed on this PC." % (version or "(unknown version)"))
        source = self.local_copy(p["scene"], say) if p.get("local_copy") else p["scene"]
        frames = [u["frame"] for u in task["units"]]
        task_file, progress, result = (os.path.join(temp, n) for n in ("task.json", "progress.json", "result.json"))
        with open(task_file, "w", encoding="utf-8") as f:
            json.dump({"sequence": object_path(p["sequence"]), "map": object_path(p["map"]), "preset": object_path(p["preset"]),
                       "output": p["output"], "name": p["stem"], "first": frames[0], "last": frames[-1],
                       "width": p.get("width") or 0, "height": p.get("height") or 0,
                       "progress": progress, "result": result}, f)
        # Unreal reads the raw command line and wants -Key="value", so the string is built here.
        parts = ['"%s"' % x for x in as_list(exe)] + [
            '"%s"' % source, p["map"], "-game",
            "-MoviePipelineLocalExecutorClass=/Script/MovieRenderPipelineCore.MoviePipelinePythonHostExecutor",
            "-ExecutorPythonClass=/Engine/PythonTypes.RenderHubExecutor",
            "-windowed", "-resx=1280", "-resy=720", "-RenderOffscreen", "-Unattended", "-notexturestreaming",
            "-log", "-stdout", "-FullStdOutLogOutput"]
        paths = [EXECUTOR_DIR] + [x for x in [os.environ.get("UE_PYTHONPATH")] if x]
        name = re.escape(p["stem"])
        # Movie Render Queue may add the name of a render pass before or after the frame number.
        patterns = {u["idx"]: name_pattern(r"%s(?:\..+)?\.0*%d(?:\.[^.]*[^.\d][^.]*)?\.(?:exr|png|jpe?g|bmp)" % (name, u["frame"]))
                    for u in task["units"]}
        return Plan(" ".join(parts), p["output"], patterns, progress_file=progress, result_file=result,
                    env={"UE_PYTHONPATH": os.pathsep.join(paths), "RENDERHUB_TASK": task_file})

    def local_copy(self, uproject, say):
        """Keep a copy of the project on this PC's own drive. Only changed files are copied again."""
        source = os.path.dirname(uproject)
        base = os.path.join(os.environ.get("RENDERHUB_CACHE") or os.path.join(
            os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "RenderHub"), "projects")
        target = os.path.join(base, "%s-%s" % (os.path.basename(source)[:40], hashlib.sha1(source.lower().encode()).hexdigest()[:8]))
        os.makedirs(target, exist_ok=True)
        say("Copying the project to this PC")
        if os.name == "nt":
            r = subprocess.run(["robocopy", source, target, "/MIR", "/XD"] + [os.path.join(source, d) for d in NOT_COPIED] +
                               [os.path.join(target, d) for d in NOT_COPIED] + ["/MT:16", "/R:2", "/W:3", "/NP", "/NFL", "/NDL"],
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=0x08000000)
            if r.returncode >= 8:     # robocopy: below 8 means success
                raise SetupError("The project could not be copied to this PC (robocopy %d). Check free disk space.\n%s"
                                 % (r.returncode, r.stdout.decode(errors="replace")[-600:]))
        else:
            shutil.copytree(source, target, dirs_exist_ok=True, ignore=shutil.ignore_patterns(*NOT_COPIED))
        return os.path.join(target, os.path.basename(uproject))

    def explain(self, temp, lines):
        try:
            with open(os.path.join(temp, "result.json"), encoding="utf-8") as f:
                return json.load(f).get("error") or ""
        except (OSError, ValueError):
            return ""
