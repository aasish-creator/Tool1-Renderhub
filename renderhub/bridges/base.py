import os
import re
import shutil
import uuid

ROOM = 500 * 2 ** 20        # with less free space than this, a render would only write broken pictures


class SetupError(Exception):
    """Something about this PC (missing program, scene or folder) stops it from rendering."""


class OutOfReach(SetupError):
    """The shared folder itself is away or full. That may pass, so the PC tries again later."""


class Plan:
    """What to start, and which files prove that each part was rendered."""

    def __init__(self, cmd, folder, patterns, env=None, cwd=None, progress_file=None, result_file=None, collect=None):
        self.cmd = cmd                      # list, or one string where the program needs its own quoting
        self.folder = folder                # where the pictures appear
        self.patterns = patterns            # {unit idx: compiled file name pattern}
        self.env = env or {}
        self.cwd = cwd
        self.progress_file = progress_file
        self.result_file = result_file
        self.collect = collect              # called with the new files once the program has ended


def vray_env(task):
    """Tells V-Ray GPU what to run on. Without the big-scene option, the PC's own V-Ray setting stays in charge."""
    if not task["params"].get("processor"):
        return {}
    return {"VRAY_GPU_PLATFORMS": "cpu" if task.get("device") == "cpu" else "gpu"}


def as_list(exe):
    return list(exe) if isinstance(exe, (list, tuple)) else [exe]


def share(path):
    """The shared folder or drive that a path is on, such as \\\\NAS\\Projects\\."""
    return os.path.splitdrive(path)[0] + os.sep


def need_share(path):
    if not os.path.isdir(share(path)):
        raise OutOfReach("This PC cannot reach %s at the moment." % share(path))


def need_file(path, what):
    if not os.path.isfile(path):
        need_share(path)
        raise SetupError("This PC cannot open the %s: %s. Use a shared folder that every PC can reach." % (what, path))


def need_folder(path):
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".renderhub-" + uuid.uuid4().hex)     # many PCs test the same folder at once
        with open(probe, "w"):
            pass
        os.remove(probe)
        free = shutil.disk_usage(path).free
    except OSError as e:
        need_share(path)
        raise SetupError("This PC cannot save to %s (%s)." % (path, e.strerror or e))
    if free < ROOM:
        raise OutOfReach("There are only %d MB free in %s." % (free // 2 ** 20, path))


def name_pattern(text):
    return re.compile(text, re.IGNORECASE)
