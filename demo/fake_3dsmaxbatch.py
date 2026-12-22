"""Stands in for 3dsmaxbatch.exe: "runs" the script of Check this PC by writing the files it would write."""
import json
import os
import re
import sys

script = open(sys.argv[1], encoding="utf-8-sig").read()
folder = re.search(r'local dir = @"([^"]+)"', script).group(1)
conf = json.loads(os.environ.get("FAKE_RENDER") or "{}")
if conf.get("no_scene"):
    print("Error: no license")
    sys.exit(-130 & 0xFF)
json.dump({"Check Red": [255, 0, 0], "Check Blue": [0, 0, 255], "Check Green": "renderhub-check-green.png"},
          open(os.path.join(folder, "check.max"), "w"))
for name, colour in (("Check Red", [255, 0, 0]), ("Check Blue", [0, 0, 255])):
    json.dump({"colour": colour}, open(os.path.join(folder, name + ".vrscene"), "w"))
with open(os.path.join(folder, "scene-log.txt"), "w") as f:
    f.write("renderer\tV_Ray_GPU_7\ncurrent\tV_Ray_GPU_7\nsaved\ttrue\nsave ms\t40\nexport ms\t55\n")
