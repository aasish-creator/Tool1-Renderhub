"""Renders that come from the panel in 3ds Max: file names, version numbers, who shares what, and old scene copies."""
import json
import os
import re
import shutil
import time

from .common import MAX_FRAMES, file_name, parse_frames
from .store import FULL_PATH, RENDERERS, UserError

MARK = ".renderhub-copy"                                   # lies in every scene copy; without it a folder is never deleted
COPY = re.compile(r"\d{8}-\d{6}-[0-9a-f]{8}")


def join(folder, name):
    return folder + ("" if folder[-1:] in "\\/" else "/" if folder.startswith("/") else "\\") + name


def names_in_use(store, folder):
    """File names that other renders already use, or will use, in this folder."""
    used = set()
    for j in store.q("SELECT mode, params FROM jobs"):
        p = json.loads(j["params"])
        if same_folder(p.get("folder") or p["output"], folder):
            used.update(n.lower() for n in (p.get("names") or {}).values())
            used.add(p["stem"].lower())
    return used


def already(store, copy):
    """The renders that were made from this scene copy, described the way place() does."""
    out = []
    for j in store.q("SELECT id, params FROM jobs ORDER BY id"):
        p = json.loads(j["params"])
        if p.get("copy") == copy:
            out.append({"id": j["id"], "cameras": p.get("names") or {p.get("camera") or "": p["stem"]}})
    return out


def same_folder(a, b):
    return a.rstrip("\\/").lower().replace("/", "\\") == b.rstrip("\\/").lower().replace("/", "\\")


def place(store, d):
    """Turns one click on Render into one or more renders. Returns [{id, cameras: {name: file name}}]."""
    program, kind = d.get("program"), d.get("kind")
    if program not in ("scene", "vantage") or kind not in ("still", "animation"):
        raise UserError("Choose what to render.")
    folder = str(d.get("output") or "").strip()
    if not FULL_PATH.match(folder) or '"' in folder:
        raise UserError("Choose an output folder.")
    cams = [c for c in d["cameras"] if isinstance(c, dict)] if isinstance(d.get("cameras"), list) else []
    if not cams:
        raise UserError("Tick at least one camera.")
    if len(cams) > 500:
        raise UserError("That is more than 500 cameras. Send them in several renders.")
    if kind == "animation":
        try:
            frames = sum(map(len, parse_frames(d.get("frames") or "")))
        except ValueError as e:
            raise UserError(str(e))
        if frames * len(cams) > 2 * MAX_FRAMES:
            raise UserError("That is {:,} pictures at once. Send fewer cameras or fewer frames.".format(frames * len(cams)))
    scene = str(d.get("name") or "").strip()[:60] or "Untitled"
    if d.get("copy") and not COPY.fullmatch(str(d["copy"])):
        raise UserError("The name of the scene copy is not valid.")
    common = {k: d.get(k) for k in ("version", "renderer", "format", "width", "height", "priority", "min_vram", "min_ram",
                                    "processor", "copy")}
    common.update(kind="vantage" if program == "vantage" else "max", folder=folder, who=str(d.get("who") or "")[:60])
    if common["renderer"] not in RENDERERS:
        common["renderer"] = ""
    if program == "vantage":
        common["version"] = ""          # that was the version of 3ds Max
    scenes = d.get("scenes") if program == "vantage" else None
    if program == "vantage" and (not isinstance(scenes, dict) or not all(isinstance(v, str) and FULL_PATH.match(v) and '"' not in v and
                                                                         v.lower().endswith(".vrscene") for v in scenes.values())):
        raise UserError("The scene was not exported for Vantage.")
    with store.whole():
        again = d.get("copy") and already(store, d["copy"])
        if again:                                          # the first answer got lost on the way, so the panel asked again
            return again
        used, names = names_in_use(store, folder), {}
        for c in cams:
            camera, version = str(c.get("name") or ""), c.get("version")
            version = max(1, min(9999, version)) if isinstance(version, int) else 1
            while file_name(scene, camera, version).lower() in used:
                version += 1
            names[camera] = file_name(scene, camera, version)
            used.add(names[camera].lower())
        if scenes is not None and set(scenes) != set(names):
            raise UserError("The scene was not exported for every camera.")
        title = lambda camera: "%s, %s" % (scene, camera) if camera else scene      # noqa: E731
        if kind == "animation":
            out = []
            for camera, stem in names.items():
                more = {"camera": camera, "scene": scenes[camera] if scenes else d.get("scene")}
                out.append({"id": store.create_job(dict(common, mode="frames", name=title(camera), stem=stem, output=join(folder, stem),
                                                        frames=d.get("frames"), **more)), "cameras": {camera: stem}})
            return out
        first = next(iter(names))
        common.update(output=folder, frame=d.get("frame") or 0, scene=scenes[first] if scenes else d.get("scene"), names=names)
        lead = leader(store, common) if len(names) == 1 and program == "scene" and d.get("share") != "one" else None
        if lead:
            job = dict(common, mode="together", name=title(first), stem=names[first], camera=first, lead=lead)
        else:
            job = dict(common, mode="views", name=title(first) if len(names) == 1 else "%s, %d cameras" % (scene, len(names)),
                       cameras="\n".join(names), scenes=scenes)
        return [{"id": store.create_job(job), "cameras": names}]


def leader(store, d):
    """The PC that leads one shared picture, or None when one PC should render it alone."""
    lead = store.options()["lead"]
    if not lead or not d["renderer"]:
        return None
    ready = [w for w in store.q("SELECT * FROM workers") if store.available(w) and store.can_help(d, w)]
    return lead if len(ready) > 1 and lead in [w["id"] for w in ready] else None


def copies_folder(store):
    """Where scene copies go: the shared folder from Settings, or a folder on this PC while it works alone."""
    return store.options()["store"] or store.local_copies or ""


def farm(store):
    """What the panel needs to know before it sends anything."""
    with store.lock:
        o, now = store.options(), time.time()
        pcs = [(w, json.loads(w["info"] or "{}")) for w in store.q("SELECT * FROM workers ORDER BY name")]
        online = [(w, i) for w, i in pcs if store.available(w, now)]
        checked = [i.get("checked") or {} for _, i in online]
        return {"pcs": len(pcs), "online": len(online), "store": copies_folder(store), "alone": bool(store.local_copies), "shares": bool(o["lead"]) and len(online) > 1,
                "versions": sorted({v for _, i in online for v in (i.get("software") or {}).get("max") or []}),
                "vantage": sum(bool(c.get("vantage")) for c in checked), "processor": any(c.get("processor") for c in checked),
                "cards": sorted({i.get("vram") or 0 for _, i in online})}


def progress(store, ids):
    """The renders this panel asked about, with the state of every camera."""
    out = []
    with store.lock:
        now, names = time.time(), {w["id"]: w["name"] for w in store.q("SELECT id, name FROM workers")}
        for jid in ids[:60]:
            j = store.one("SELECT * FROM jobs WHERE id=?", int(jid))
            if not j:
                continue
            v, p = store.job_view(j, now), json.loads(j["params"])
            if not p.get("folder"):                      # not sent from a panel
                continue
            v = {k: v[k] for k in ("id", "name", "mode", "status", "note", "waiting", "total", "done", "failed", "eta")}
            v["folder"] = p["output"]
            if j["mode"] == "views":
                v["cameras"] = [[u["label"], u["status"], names.get(u["worker_id"]) if u["status"] != "pending" else None, u["error"]]
                                for u in store.q("SELECT * FROM units WHERE job_id=? ORDER BY idx", j["id"])]
            else:
                v["cameras"] = [[p.get("camera") or "", v["status"], None, None]]
            running = store.q("SELECT progress FROM tasks WHERE job_id=? AND status='running' AND role!='helper'", j["id"])
            v["part"] = round(sum(t["progress"] for t in running), 3) if j["mode"] in ("views", "together") else 0
            out.append(v)
    return out


def tidy_copies(store, now=None):
    """Deletes scene copies that are older than the setting says and that no unfinished render needs."""
    o, now, gone, folder = store.options(), now or time.time(), [], copies_folder(store)
    if not folder or not o["keep_days"]:
        return gone
    with store.lock:
        jobs = [(j["id"], j["status"], json.loads(j["params"])) for j in store.q("SELECT id, status, params FROM jobs")]
    busy = {p.get("copy") for _, status, p in jobs if status in ("queued", "running", "paused")}
    try:
        with os.scandir(folder) as it:
            folders = [e for e in it if COPY.fullmatch(e.name) and e.is_dir(follow_symlinks=False)]
    except OSError:
        return gone
    for e in folders:
        mark = os.path.join(e.path, MARK)
        try:
            if e.name in busy or not os.path.isfile(mark) or now - os.stat(mark).st_mtime < o["keep_days"] * 86400:
                continue
            shutil.rmtree(e.path)
        except OSError:
            continue
        gone.append(e.name)
    with store.lock:
        for jid, _, p in jobs:
            if p.get("copy") in gone:
                store.run("UPDATE jobs SET params=? WHERE id=?", json.dumps(dict(p, copy_deleted=True)), jid)
        if gone:
            store.event("%d old scene %s deleted from %s." % (len(gone), "copy was" if len(gone) == 1 else "copies were", folder))
    return gone
