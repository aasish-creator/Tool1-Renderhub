"""Everything the panel asks 3ds Max. rt is pymxs.runtime. Answers come back as text, which avoids surprises with types."""
import os

READ = r'''(
    local o = stringstream "", v = maxVersion()
    format "file\t%\n" (maxFilePath + maxFileName) to:o
    format "version\t%\t%\n" v[1] v[8] to:o
    format "scene\t%\t%\t%\n" (animationRange.start.frame as integer) (animationRange.end.frame as integer) (currentTime.frame as integer) to:o
    format "output\t%\t%\t%\n" rendTimeType (rendStart.frame as integer) (rendEnd.frame as integer) to:o
    format "size\t%\t%\n" renderWidth renderHeight to:o
    format "renderer\t%\n" (classof renderers.current) to:o
    for c in cameras where superclassof c == camera do format "camera\t%\n" c.name to:o
    o as string
)'''
FILES = r'''(
    fn renderHubCollect name found = append found name
    local found = #(), o = stringstream ""
    enumerateFiles renderHubCollect found %s
    for f in found do format "%%\n" f to:o
    o as string
)'''


def renderer_kind(name):
    """The three renderers whose PCs can share one picture."""
    n = name.lower().replace("_", "").replace("-", "").replace(" ", "")
    if "corona" in n:
        return "corona"
    if "vraygpu" in n or "vrayrt" in n:
        return "vray_gpu"
    return "vray" if "vray" in n else ""


def number(text, default=0):
    try:
        return int(float(text))
    except (ValueError, OverflowError):
        return default


class Scene:
    def __init__(self, rt):
        self.rt = rt

    def read(self):
        """File, cameras, frames, size and renderer of the open scene."""
        f = {"file": "", "cameras": [], "renderer_name": ""}
        for line in str(self.rt.execute(READ)).replace("\r", "").split("\n"):
            key, *v = line.split("\t")
            if key == "camera":
                f["cameras"].append("\t".join(v))
            elif key == "file":
                f["file"] = v[0]
            elif key == "version":
                f["version"] = v[1] if len(v) > 1 and v[1].isdigit() else str(number(v[0]) // 1000 + 1998)
            elif key == "scene":
                f["start"], f["end"], f["now"] = (number(x) for x in v)
            elif key == "output" and v[0] == "3":            # the person typed a range in Render Setup
                f["start"], f["end"] = number(v[1]), number(v[2])
            elif key == "size":
                f["width"], f["height"] = number(v[0]), number(v[1])
            elif key == "renderer":
                f["renderer_name"] = v[0]
        f["renderer"] = renderer_kind(f["renderer_name"])
        f["name"] = os.path.splitext(f["file"].replace("\\", "/").rsplit("/", 1)[-1])[0] or "Untitled"
        return f

    def files(self, missing=False):
        """Textures and other files the scene uses."""
        text = str(self.rt.execute(FILES % ("#missing" if missing else "")))
        return list(dict.fromkeys(x for x in text.splitlines() if x.strip()))

    def node(self, camera):
        for c in self.rt.cameras:
            if str(c.name) == camera and self.rt.superClassOf(c) == self.rt.camera:
                return c
        return None

    def look_through(self, camera):
        node = self.node(camera)
        if node is not None:
            self.rt.viewport.setCamera(node)
            self.rt.redrawViews()
        return node is not None

    def save_copy(self, path):
        """Saves a copy. The open scene keeps its name and its unsaved changes."""
        return bool(self.rt.saveMaxFile(path, clearNeedSaveFlag=False, useNewFile=False, quiet=True)) and os.path.isfile(path)

    def export(self, camera, path, frames=None):
        """Writes the scene for Vantage as seen by this camera, then puts the viewport back."""
        rt, view = self.rt, self.rt.viewport
        before = view.getCamera(), view.getType(), view.getTM()
        try:
            if not self.look_through(camera):
                return False
            if frames:
                rt.vrayExportVRScene(path, startFrame=frames[0], endFrame=frames[1])
            else:
                rt.vrayExportVRScene(path)
        finally:
            try:
                if before[0] is not None:
                    view.setCamera(before[0])
                else:
                    view.setType(before[1])
                    view.setTM(before[2])
                rt.redrawViews()
            except Exception:            # the viewport is only a convenience
                pass
        return os.path.isfile(path) and os.path.getsize(path) > 0
