"""Runs every test, many at a time, each in its own process.   python3 tests/run_all.py [part of a name ...]"""
import concurrent.futures as cf
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
names, group = [], None
for file in ("test_farm.py", "test_stress.py", "test_panel.py", "test_panel_qt.py"):
    for line in open(os.path.join(HERE, file)):
        m = re.match(r"class (\w+)\(", line)
        group = m.group(1) if m else group
        m = re.match(r"    def (test_\w+)", line)
        if m:
            names.append((file, "%s.%s" % (group, m.group(1))))
names = [n for n in names if not sys.argv[1:] or any(a in n[1] or a == n[0] for a in sys.argv[1:])]


def run(name):
    t = time.time()
    r = subprocess.run([sys.executable, os.path.join(HERE, name[0]), name[1]], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
    return name[1], r.returncode, time.time() - t, r.stdout.decode(errors="replace")


names.sort(key=lambda n: not any(x in n[1] for x in ("broken_pc", "together", "too_big", "mixes", "own_folder", "stills_and", "check_and_render")))      # the longest first
start, bad, skipped = time.time(), 0, 0
with cf.ThreadPoolExecutor(max(2, min(10, (os.cpu_count() or 4) + 2))) as pool:       # tests mostly wait, so a few more than there are cores
    for name, code, took, out in pool.map(run, names):
        skip = code == 0 and "skipped=1" in out
        skipped += skip
        print("%-7s %5.1fs  %s" % ("skipped" if skip else "ok" if code == 0 else "FAILED", took, name))
        if code:
            bad += 1
            print(out[-2500:] or "It ended with code %d and said nothing." % code)
print("%d tests, %d failed, %d skipped, %.0f seconds" % (len(names), bad, skipped, time.time() - start))
sys.exit(bool(bad))
