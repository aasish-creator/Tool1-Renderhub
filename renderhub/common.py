"""Pieces shared by the controller and the program on each PC. Standard library only."""
import collections
import hashlib
import hmac
import os
import re
import time

MAX_CLOCK_DIFF = 15 * 60  # seconds a PC's clock may differ from the controller's
MAX_FRAMES = 100000       # pictures in one render, more than an hour of film


def _mac(key, *parts):
    return hmac.new(key.encode(), "\n".join(parts).encode(), hashlib.sha256).hexdigest()


def sign_request(key, method, path, stamp, nonce, body):
    return _mac(key, "request", method, path, str(stamp), nonce, hashlib.sha256(body).hexdigest())


def sign_response(key, nonce, body):
    return _mac(key, "response", nonce, hashlib.sha256(body).hexdigest())


def same(a, b):
    return hmac.compare_digest((a or "").encode(), (b or "").encode())


class NonceCache:
    """Remembers recent request numbers so a recorded request cannot be replayed."""

    def __init__(self):
        self.seen, self.order = set(), collections.deque()

    def fresh(self, nonce):
        now = time.time()
        while self.order and not 0 <= now - self.order[0][0] < 2 * MAX_CLOCK_DIFF:
            self.seen.discard(self.order.popleft()[1])
        if not nonce or nonce in self.seen:
            return False
        self.seen.add(nonce)
        self.order.append((now, nonce))
        return True


def parse_frames(text):
    """'0-119, 130, 200-300x5' -> [[0..119], [130], [200, 205, ...]]. One list per range."""
    ranges, seen = [], set()
    if len(str(text)) > 100000:
        raise ValueError("That frame list is too long.")
    for part in re.split(r"[,;\n]+", str(text)):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"([0-9]{1,7})(?:\s*-\s*([0-9]{1,7})(?:\s*x\s*([0-9]{1,7}))?)?", part)
        if not m:
            raise ValueError("I can't read the frame range '%s'. Use something like 0-119, 130, 200-300x5." % part[:40])
        first = int(m.group(1))
        last = int(m.group(2)) if m.group(2) else first
        step = int(m.group(3) or 1)
        if last < first or step < 1:
            raise ValueError("The frame range '%s' runs backwards." % part)
        if (last - first) // step + 1 + len(seen) > MAX_FRAMES:
            raise ValueError("That is more than {:,} frames. Split them into several renders.".format(MAX_FRAMES))
        frames = [f for f in range(first, last + 1, step) if f not in seen]
        seen.update(frames)
        if frames:
            ranges.append(frames)
    if not ranges:
        raise ValueError("Enter at least one frame.")
    return ranges


def compact_frames(frames):
    """[1,2,3,7] -> '1-3,7'"""
    out, i = [], 0
    while i < len(frames):
        j = i
        while j + 1 < len(frames) and frames[j + 1] == frames[j] + 1:
            j += 1
        out.append(str(frames[i]) if i == j else "%d-%d" % (frames[i], frames[j]))
        i = j + 1
    return ",".join(out)


def safe_name(text):
    """A name that is safe as a Windows file name."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f%]+', "_", str(text)).strip(" .")
    return name[:100] or "render"


def file_name(scene, camera, version):
    """Tower_Entrance, then Tower_Entrance_v02, Tower_Entrance_v03 ..."""
    base = safe_name("%s_%s" % (scene, camera) if camera else scene)
    return base if version < 2 else "%s_v%02d" % (base, version)


def write_file(path, text):
    """Writes a small file so that a power cut leaves either the old one or the new one, never an empty one."""
    with open(path + ".new", "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + ".new", path)


def open_log(path, most=5 * 2 ** 20):
    """The log of a program without a window. A long one is put aside first, so it can't fill the drive."""
    if os.path.isfile(path) and os.path.getsize(path) > most:
        os.replace(path, path + ".old")
    return open(path, "a", buffering=1, encoding="utf-8", errors="replace")
