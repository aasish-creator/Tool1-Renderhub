"""Folders and drives, as Windows sees them."""
import os
import re
import shutil
import uuid

from .client import home

LOCAL = (2, 3, 5, 6)        # removable, fixed, CD and RAM drives: the other PCs can't see these


def full(path):
    """Z:\\Renders becomes \\\\NAS\\Renders, because the other PCs may not have a drive Z."""
    if os.name == "nt" and re.match(r"^[A-Za-z]:", path):
        import ctypes
        from ctypes import wintypes
        out, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        if ctypes.windll.mpr.WNetGetConnectionW(path[:2], out, ctypes.byref(size)) == 0:
            return out.value + path[2:]
    return path


def is_local(path):
    if os.name != "nt":
        return False
    import ctypes
    return bool(re.match(r"^[A-Za-z]:", path)) and ctypes.windll.kernel32.GetDriveTypeW(path[:2] + "\\") in LOCAL


def can_write(folder):
    """None when files can be saved there, otherwise the reason."""
    try:
        os.makedirs(folder, exist_ok=True)
        probe = os.path.join(folder, ".renderhub-" + uuid.uuid4().hex)
        with open(probe, "w"):
            pass
        os.remove(probe)
    except OSError as e:
        return e.strerror or str(e)
    return None


def listing(folder):
    try:
        with os.scandir(folder) as it:
            return [(e.name, e.is_dir()) for e in it]
    except OSError:
        return []


def copy(source, folder):
    shutil.copy2(source, os.path.join(folder, os.path.basename(source.replace("\\", "/"))))


def open_folder(path):
    if os.name == "nt":
        os.startfile(path)


def memory_file():
    return os.path.join(home(), "panel-memory.json")
