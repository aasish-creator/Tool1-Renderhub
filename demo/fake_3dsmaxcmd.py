"""Stands in for 3dsmaxcmd.exe: takes the same switches and writes small test pictures."""
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import picture  # noqa: E402

KNOWN = {"rfw", "v", "prerenderscript", "width", "height", "frames", "stillframe", "strip", "stitch", "camera", "outputname"}
opts, scene = {}, None
for a in sys.argv[1:]:
    if a.startswith("-"):
        k, _, v = a[1:].partition(":")
        if k.lower() not in KNOWN:
            sys.exit("Error: unknown switch " + a)
        opts[k.lower()] = v
    else:
        scene = a
conf = json.loads(os.environ.get("FAKE_RENDER") or "{}")
speed = float(conf.get("seconds", 1))
say = lambda s: (print(s, flush=True))  # noqa: E731

if not scene or not os.path.isfile(scene):
    sys.exit("Error opening scene file: %s" % scene)
script = open(opts["prerenderscript"], encoding="utf-8-sig").read()
info = re.search(r'createFile @"([^"]+)"', script).group(1)
with open(info, "w") as f:
    f.write("renderer=V_Ray_GPU_7\nsystem_distributedRender=%s\n" % re.search(r"setProperty r p (\w+)", script).group(1))
say("Loading " + scene)
time.sleep(speed * .5)
on_cpu = os.environ.get("VRAY_GPU_PLATFORMS") == "cpu"
say("V-Ray GPU runs on: " + os.environ.get("VRAY_GPU_PLATFORMS", "the PC's own setting"))
if not conf.get("silent"):
    say("Device: C++/CPU, 32 threads" if on_cpu else "Device: NVIDIA test card")
if on_cpu:
    speed *= conf.get("cpu_slower", 3)
if not on_cpu and conf.get("memory", 99) < float(re.search(r"needs(\d+)gb", scene).group(1) if re.search(r"needs(\d+)gb", scene) else 0):
    say("V-Ray: CUDA_ERROR_OUT_OF_MEMORY while uploading geometry")
    sys.exit(1)
if conf.get("broken"):
    say("Error: no valid render node license was found")
    sys.exit(3)
stem, ext = os.path.splitext(opts["outputname"])
start = open(scene, errors="replace").read(1000)
if start.startswith("{"):              # the coloured test scene of Check this PC
    colour = json.loads(start)[opts["camera"]]
    if isinstance(colour, str):        # a texture that has to lie next to the scene
        colour = [0, 255, 0] if os.path.isfile(os.path.join(os.path.dirname(scene), colour)) else [90, 90, 90]
    picture.save(stem + ext, [bytes(colour) * 64] * 36, 64)
    sys.exit(0)
frames = []
for part in opts["frames"].split(","):
    a, _, b = part.partition("-")
    frames += range(int(a), int(b or a) + 1)


def write(path, rows, width=480):
    if ext == ".png":
        picture.save(path, rows, width)
    else:
        open(path, "wb").write(b"test picture" * 50)


if "stitch" in opts:
    n = int(opts["stitch"].split(",")[0])
    rows = []
    for i in range(n):
        r, _ = picture.load_rows("%s_strip%04d%s" % (stem, i + 1, ext))
        rows += r
    write(stem + ext, rows)
elif "strip" in opts:
    n, _, i = (int(x) for x in opts["strip"].split(","))
    time.sleep(speed)
    write("%s_strip%04d%s" % (stem, i, ext), picture.tower(.7, first=270 * (i - 1) // n, last=270 * i // n))
else:
    for f in frames:
        if conf.get("crash_on") == f and not os.path.exists(stem + ".crashed"):
            open(stem + ".crashed", "w").close()
            open("%s%04d%s" % (stem, f, ext), "wb").write(b"half a pic")
            say("Error: unhandled exception in render thread")
            sys.exit(-1 & 0xFF)
        time.sleep(speed)
        t = (sum(map(ord, opts.get("camera", "Camera01"))) % 100 / 100.0) if "stillframe" in opts else (f % 240) / 240.0
        if conf.get("gallery") and ext == ".png":
            path = stem + ext if "stillframe" in opts else "%s%04d%s" % (stem, f, ext)
            with open(path, "wb") as out:
                out.write(picture.from_gallery(conf["gallery"], os.path.basename(scene) + " " + os.path.basename(stem) if "stillframe" not in opts else opts.get("camera", ""), t))
            say("Frame %d Completed" % f)
            continue
        size = (96, 54) if conf.get("tiny") else (480, 270)          # tests need no pretty pictures
        write(stem + ext if "stillframe" in opts else "%s%04d%s" % (stem, f, ext), picture.tower(t, *size), size[0])
        say("Frame %d Completed" % f)
