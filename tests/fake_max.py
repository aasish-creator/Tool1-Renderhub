"""Stands in for the scripting side of 3ds Max: pymxs.runtime with a scene that tests can change."""
import json
import os


class Node:
    def __init__(self, name, kind="camera"):
        self.name, self.kind = name, kind


class Viewport:
    def __init__(self):
        self.camera, self.type, self.tm = None, "view_persp_user", "tm"

    def getCamera(self): return self.camera
    def getType(self): return self.type
    def getTM(self): return self.tm
    def setCamera(self, c): self.camera, self.type = c, "view_camera"
    def setType(self, t): self.camera, self.type = None, t
    def setTM(self, t): self.tm = t


class Callbacks:
    def __init__(self):
        self.scripts = []

    def addScript(self, event, fn, id=None):
        if event == "nodePostDelete":
            raise RuntimeError("unknown callback type")         # an event this "version" doesn't know
        self.scripts.append((event, fn, id))

    def removeScripts(self, id=None):
        self.scripts = [s for s in self.scripts if s[2] != id]


class Runtime:
    camera = "camera"

    def __init__(self, folder, cameras=("Entrance", "Pool", "Lobby"), renderer="V_Ray_GPU_7", version=2026):
        self.folder, self.file, self.version = folder, "Tower.max", version
        self.cameras = [Node(c) for c in cameras] + [Node("Entrance.Target", "helper")]
        self.renderer, self.range, self.now, self.size = renderer, (0, 9), 5, (1920, 1080)
        self.textures, self.missing, self.saved, self.exports, self.can_save = [], [], [], [], True
        self.viewport, self.callbacks = Viewport(), Callbacks()

    def execute(self, text):
        assert text.count("(") == text.count(")"), "brackets"
        if "enumerateFiles" in text:
            return "".join(t + "\n" for t in (self.missing if "#missing" in text else self.textures))
        lines = ["file\t%s" % os.path.join(self.folder, self.file) if self.file else "file\t",
                 "version\t%d\t%d" % ((self.version - 1998) * 1000, self.version), "scene\t%d\t%d\t%d" % (self.range + (self.now,)),
                 "output\t1\t0\t100", "size\t%d\t%d" % self.size, "renderer\t" + self.renderer]
        return "\n".join(lines + ["camera\t" + c.name for c in self.cameras if c.kind == "camera"]) + "\n"

    def superClassOf(self, node): return node.kind
    def redrawViews(self): pass
    def Name(self, text): return text

    def saveMaxFile(self, path, clearNeedSaveFlag=True, useNewFile=True, quiet=False):
        assert (clearNeedSaveFlag, useNewFile, quiet) == (False, False, True), "the open scene must not change"
        if not self.can_save:
            return False
        with open(path, "w") as f:
            f.write("copy of the scene")
        self.saved.append(path)
        return True

    def vrayExportVRScene(self, path, startFrame=None, endFrame=None):
        with open(path, "w") as f:
            f.write("vrscene " + self.viewport.camera.name)
        self.exports.append((self.viewport.camera.name, startFrame, endFrame))


def plain(value):
    return json.loads(json.dumps(value))
