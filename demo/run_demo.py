"""Shows the dashboard with simulated PCs on this computer. Nothing is really rendered.
   python3 demo/run_demo.py              ten PCs, http://localhost:8760
   python3 demo/run_demo.py --pcs 1      one PC, the way "Install everything on this PC" sets it up, http://localhost:8761"""
import argparse
import json
import multiprocessing
import os
import random
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "demo")]
import picture  # noqa: E402
from renderhub import agent as agent_module  # noqa: E402
from renderhub import orders  # noqa: E402
from renderhub.agent import Agent  # noqa: E402
from renderhub.controller import make_server  # noqa: E402

PCS = [("PC-01", "RTX 5090", 32, .7), ("PC-02", "RTX 5090", 32, .7), ("PC-03", "RTX PRO 5000 Blackwell", 48, .95)] + \
      [("PC-%02d" % n, "RTX 5070", 12, 1.6) for n in range(4, 11)]


def card(name, gb):
    def read(agent):
        busy = agent.runner is not None and agent.runner.progress > 0 and agent.runner.task["device"] == "gpu"
        load = random.randint(93, 99) if busy else random.randint(0, 4)
        agent.warm = getattr(agent, "warm", 38) + ((71 if busy else 38) - getattr(agent, "warm", 38)) * .15
        return [{"name": name, "total": gb * 1024, "used": (min(gb, 21) * .82 if busy else .9) * 1024 + random.randint(-90, 90),
                 "load": load, "temp": agent.warm, "power": None, "driver": "simulated"}]
    return read


def gallery(own):
    """The demo's pictures, drawn once per version of picture.py and kept in the folder for temporary files."""
    if own:
        return os.path.abspath(own)
    folder = os.path.join(tempfile.gettempdir(), "renderhub-demo-pictures-%d" % os.path.getmtime(picture.__file__))
    os.makedirs(folder, exist_ok=True)
    todo = [(k, s, os.path.join(folder, "%s-%02d.png" % (k, s))) for k in picture.KINDS for s in range(picture.STEPS)]
    todo = [t for t in todo if not os.path.exists(t[2])]
    if todo:
        print("Drawing the demo pictures", flush=True)
        with multiprocessing.Pool(max(1, min(6, (os.cpu_count() or 2) - 2))) as pool:
            pool.map(picture.draw, todo, 1)
    return folder


def jobs(share, hub, few):
    """What people sent before you opened the dashboard."""
    out, store = os.path.join(share, "Renders"), hub.store
    scene = lambda name: os.path.join(share, name + ".max")          # noqa: E731
    panel = {"program": "scene", "version": "2026", "renderer": "vray_gpu", "format": "png", "who": "Design-PC"}
    place = lambda name, cams, **more: orders.place(store, dict(dict(panel, name=name, scene=scene(name), cameras=[{"name": c} for c in cams]), **more))   # noqa: E731
    place("Clubhouse", ["Lobby", "Pool", "Gym", "Billiards", "Kids room", "Lounge", "Pergola garden", "Play area"][:4 if few else 8],
          kind="still", output=os.path.join(out, "Clubhouse"), priority=90)
    if not few:
        place("Penthouse", ["Living"], scene=scene("Penthouse needs24gb"), kind="animation", output=os.path.join(out, "Penthouse"), frames="0-299", min_vram=24, processor=True, min_ram=64, priority=70)
    place("Tower", ["Entrance"], kind="animation", output=os.path.join(out, "Tower"), frames="0-119" if few else "0-599")
    if not few:
        store.create_job({"kind": "unreal", "mode": "frames", "name": "Garden walkthrough", "scene": os.path.join(share, "Walkthrough", "Walkthrough.uproject"),
                          "output": os.path.join(out, "Garden"), "map": "/Game/Maps/Main", "sequence": "/Game/Cine/Garden", "preset": "/Game/Cine/Final", "frames": "0-479"})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pcs", type=int, default=10, choices=range(0, 11), metavar="0-10")
    ap.add_argument("--port", type=int)
    ap.add_argument("--empty", action="store_true", help="start without renders")
    ap.add_argument("--pictures", help="a folder with pictures of your own, such as lobby-00.png, living-00.png to living-23.png, entrance-00.png and garden-00.png")
    a = ap.parse_args()
    port, pictures = a.port or (8761 if a.pcs == 1 else 8760), gallery(a.pictures)
    base = tempfile.mkdtemp(prefix="renderhub-demo-")
    share = os.path.join(base, "share")
    os.makedirs(os.path.join(share, "Walkthrough"))
    for f in ("Tower.max", "Clubhouse.max", "Penthouse needs24gb.max"):
        open(os.path.join(share, f), "w").close()
    with open(os.path.join(share, "Walkthrough", "Walkthrough.uproject"), "w") as f:
        json.dump({"EngineAssociation": "5.6"}, f)
    server = make_server(os.path.join(base, "data"), "127.0.0.1", port)
    hub = server.hub
    if a.pcs == 1:
        hub.works_alone()
    hub.valid_session = lambda token: True       # the demo only listens on this computer
    hub.store.set_setting("password", "demo")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    agent_module.Runner.SCAN = 1.0
    agents, python = [], sys.executable
    for name, gpu, gb, seconds in PCS[:a.pcs]:
        start = os.path.join(base, name + ".py")
        with open(start, "w") as f:
            f.write("import os, sys\nos.environ['FAKE_RENDER'] = %r\nos.execv(sys.executable, [sys.executable] + sys.argv[1:])\n"
                    % json.dumps({"seconds": seconds * 2, "memory": gb, "cpu_slower": 5, "gallery": pictures}))
        stand_in = lambda f: [python, start, os.path.join(ROOT, "demo", f)]       # noqa: E731
        agent = Agent({"controller": "http://127.0.0.1:%d" % port, "key": hub.key, "name": name, "demo_gpu": card(gpu, gb), "demo_ram": 128,
                       "max": {"2026": stand_in("fake_3dsmaxcmd.py")}, "unreal": {"5.6": stand_in("fake_unreal.py")},
                       "vantage": {"installed": stand_in("fake_vantage.py")}, "checked": {"render": True, "textures": True, "processor": True, "vantage": True},
                       "helpers": {h: [python, "-c", "import time; time.sleep(3600)"] for h in ("vray", "vray_gpu", "corona")}},
                      os.path.join(base, name))
        agent.stop = threading.Event()
        threading.Thread(target=agent.loop, args=(1.5, agent.stop), daemon=True).start()
        agents.append(agent)
    time.sleep(2)
    if not a.empty:
        jobs(share, hub, a.pcs < 2)
    print("Demo dashboard: http://localhost:%d   (Ctrl+C to stop)" % port, flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        for agent in agents:
            agent.stop.set()


if __name__ == "__main__":
    main()
