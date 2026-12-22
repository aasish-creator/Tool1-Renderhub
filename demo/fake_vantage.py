"""Stands in for vantage_console.exe: takes the documented switches and writes small pictures."""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import picture  # noqa: E402

KNOWN = {"sceneFile", "outputFile", "outputWidth", "outputHeight", "frames", "quiet"}
opts = {}
for a in sys.argv[1:]:
    k, _, v = a.lstrip("-").partition("=")
    if k not in KNOWN:
        sys.exit("Unknown option " + a)
    opts[k] = v
conf = json.loads(os.environ.get("FAKE_RENDER") or "{}")
if conf.get("vantage_fails"):
    print("Offline rendering is not available")
    sys.exit(2)
text = open(opts["sceneFile"]).read()
colour = json.loads(text).get("colour") if text.startswith("{") else None
width, (stem, ext) = min(480, int(opts.get("outputWidth", 480))), os.path.splitext(opts["outputFile"])


def write(path, t):
    if conf.get("gallery"):
        with open(path, "wb") as f:
            return f.write(picture.from_gallery(conf["gallery"], os.path.basename(stem), t))
    size = (96, 54) if conf.get("tiny") else (480, 270)
    picture.save(path, [bytes(colour) * width] * 90 if colour else picture.tower(t, *size), width if colour else size[0])


print("Loading", opts["sceneFile"], flush=True)
time.sleep(float(conf.get("seconds", 1)) * .3)
if "frames" in opts:
    a, _, b = opts["frames"].partition("-")
    for f in range(int(a), int(b) + 1):
        time.sleep(float(conf.get("seconds", 1)) * .3)
        write("%s%04d%s" % (stem, f, ext), f / 240.0)
else:
    write(stem + ext, sum(map(ord, stem)) % 100 / 100.0)
