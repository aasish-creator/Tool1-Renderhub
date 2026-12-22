"""Draws small test pictures so the demo has something to show. Standard library only."""
import math
import os
import struct
import zlib


def save(path, rows, width):
    raw = b"".join(b"\0" + r for r in rows)

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, len(rows), 8, 2, 0, 0, 0)) +
                chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def load_rows(path):
    with open(path, "rb") as f:
        data = f.read()
    width, height = struct.unpack(">II", data[16:24])
    size = struct.unpack(">I", data[33:37])[0]
    raw = zlib.decompress(data[41:41 + size])
    return [raw[i * (width * 3 + 1) + 1:(i + 1) * (width * 3 + 1)] for i in range(height)], width


def tower(t, width=480, height=270, first=0, last=None):
    """Rows of a curved tower at dusk; t (0..1) moves the sun."""
    rows = []
    for y in range(first, height if last is None else last):
        v, row = y / height, bytearray()
        for x in range(width):
            u = (x - width / 2) / height
            glow = math.exp(-((u - (t - .5) * 1.4) ** 2 + (v - .62) ** 2) * 9)
            c = [40 + 60 * v + 170 * glow, 62 + 50 * v + 95 * glow, 104 + 20 * v + 30 * glow]
            half = .20 + .05 * math.sin(v * 5 + 1.2)
            if .14 < v < .93 and abs(u) < half:
                floor = (v * 26) % 1
                shade = .55 + .45 * math.cos(u / half * 1.3 + (t - .5) * 2)
                c = [232 * shade, 220 * shade, 200 * shade] if floor < .34 else [70 + 90 * shade * t, 62 + 60 * shade * t, 58 + 20 * shade]
            elif v >= .93:
                c = [44, 50, 46]
            row += bytes(max(0, min(255, int(k))) for k in c)
        rows.append(bytes(row))
    return rows


# -- larger pictures for the demo. They are drawn once and then copied, so the simulated PCs cost next to nothing.
SIZE, STEPS, KINDS = (960, 540), 12, ("dusk", "day", "room")


def mix(a, b, k):
    k = 0 if k < 0 else 1 if k > 1 else k
    return [p + (q - p) * k for p, q in zip(a, b)]


def outside(t, day):
    """A curved tower behind a long pool; t moves the sun."""
    width, height = SIZE
    top, low, sun = ([62, 116, 168], [206, 222, 228], [255, 246, 220]) if day else ([24, 34, 62], [214, 132, 92], [255, 196, 128])
    sx, sy, rows = (t - .5) * 1.5, .46 if day else .60, []

    def scene(u, v):
        glow = math.exp(-((u - sx) ** 2 + (v - sy) ** 2) * 7)
        half = .185 + .035 * math.sin(v * 5.2 + .9)
        if .10 < v < .72 and abs(u) < half:
            across, floor = u / half, ((v - .10) * 34) % 1
            light = .42 + .58 * max(0, math.cos(across * 1.45 - sx * 1.2))
            if floor < .30:
                return mix([36, 38, 44], [238, 226, 208] if day else [226, 178, 146], light)
            bay = int((across + 1) * 7) + int((v - .10) * 34) * 7
            if not day and bay * 7919 % 11 < 5:
                return mix([92, 62, 40], [255, 206, 140], .45 + .5 * (bay * 31 % 7) / 7)
            return mix([28, 40, 56], [150, 184, 204] if day else [120, 92, 92], light * .75)
        if v < .72:
            sky = mix(top, low, v / .70)
            if .60 < v and v > .70 - .05 * (1 + math.sin(u * 21) * .5 + math.sin(u * 47 + 1) * .3):
                return mix([22, 34, 28], [70, 92, 60] if day else [44, 38, 36], .5 + .5 * math.sin(u * 90))
            return mix(sky, sun, glow * .85)
        return None
    for y in range(height):
        v, row = y / height, bytearray()
        for x in range(width):
            u = (x - width / 2) / height
            c = scene(u, v)
            if c is None:
                near = (v - .72) / .28
                if abs(u) < .34 + near * .62:                      # the pool mirrors what stands behind it
                    ripple = .006 * near * math.sin(v * 420 + 9 * math.sin(u * 14 + t * 6))
                    c = mix(mix(scene(u + ripple * 2, max(.02, 1.42 - v + ripple - .001)) or low, [20, 44, 58], .30 + .25 * near), [255, 255, 255], .02)
                else:
                    joint = min((u / (.3 + near)) * 9 % 1, .12) < .02 or (near * 7) % 1 < .04
                    c = mix(mix([96, 90, 84], [188, 178, 164], .55 + .3 * math.exp(-(u - sx) ** 2)), [40, 36, 34], .35 if joint else 0 if day else .45)
            row += bytes(0 if k < 0 else 255 if k > 255 else int(k) for k in c)
        rows.append(bytes(row))
    return rows


def room(t):
    """A living room with a wide window; t walks the camera from left to right."""
    width, height = SIZE
    cx, cy, a, b, rows = (.5 - t) * .5, -.02, .40, .21, []
    for y in range(height):
        row, v = bytearray(), y / height - .5
        for x in range(width):
            u = (x - width / 2) / height
            dx, dy = u - cx, v - cy
            if abs(dx) < a and abs(dy) < b:
                p, q = dx / a, dy / b
                if abs(p) < .86 and -.74 < q < .92:
                    c = mix([126, 168, 200], [246, 226, 200], (q + .74) / 1.2)
                    if q > .42 + .10 * math.sin(p * 9) + .05 * math.sin(p * 23):
                        c = mix([74, 98, 70], [140, 156, 112], .5 + .5 * math.sin(p * 60 + q * 40))
                    if abs((p + .86) % .43 - .43) < .012 or abs(q + .74) < .02:
                        c = [44, 40, 36]
                else:
                    c = mix([214, 200, 182], [176, 160, 142], abs(p))
            elif abs(dy) / b >= abs(dx) / a:
                z = b / abs(dy)                                      # 1 at the window, 0 at the camera
                wx = dx * z / a
                if dy > 0:                                           # oak floor with the light of the window on it
                    plank = int((wx + 9) * 9)
                    c = mix([104, 74, 50], [168, 126, 88], .35 + .4 * (plank * 37 % 10) / 10 + .10 * math.sin(z * 90 + plank * 5))
                    if ((wx + 9) * 9) % 1 < .05:
                        c = mix(c, [40, 28, 20], .6)
                    lit = z > .42 and abs(wx + .25 * (1 - z)) < .86 and abs((wx + .25 * (1 - z) + .86) % .43 - .43) > .04
                    c = mix(c, [255, 232, 196], (.62 if lit else .10) * z)
                    rug = .34 < z < .60 and abs(wx + .1) < .62
                    c = mix(c, [206, 196, 180], .55 + .1 * math.sin(wx * 160)) if rug else c
                else:
                    c = mix([150, 140, 130], [246, 238, 226], z)
                    if abs(abs(wx) - .72) < .025:
                        c = [255, 226, 176]
            else:
                z = a / abs(dx)
                wy = dy * z / b
                c = mix([92, 78, 66], [210, 192, 170], z * (.95 if dx > 0 else .75))
                if dx < 0 and (z * 24) % 1 < .30:                    # timber slats on the left wall
                    c = mix(c, [58, 40, 28], .72)
                if dx > 0 and .55 < z < .84 and -.55 < wy < .25:     # a picture on the right wall
                    c = [38, 34, 32] if min(z - .55, .84 - z) < .012 or min(wy + .55, .25 - wy) < .05 else mix([176, 128, 84], [52, 76, 88], .5 + .5 * math.sin(z * 30 + wy * 7))
                if wy > .88:
                    c = [226, 214, 198]
            row += bytes(0 if k < 0 else 255 if k > 255 else int(k) for k in c)
        rows.append(bytes(row))
    return rows


def draw(job):
    kind, step, path = job
    t = step / float(STEPS - 1)
    save(path, room(t) if kind == "room" else outside(t, kind == "day"), SIZE[0])


def from_gallery(folder, text, t):
    """The drawn picture that fits a name and a moment: rooms for indoor names, otherwise the tower by day or at dusk."""
    text = text.lower()
    own = sorted({f[:-7] for f in os.listdir(folder) if f.endswith(".png") and f[:-7] in text}, key=len)      # "lobby-00.png" stands for every camera with lobby in its name
    if own:
        steps = sorted(f for f in os.listdir(folder) if f[:-7] == own[-1] and f.endswith(".png"))
        with open(os.path.join(folder, steps[int(t * len(steps)) % len(steps)]), "rb") as f:
            return f.read()
    kind = "room" if any(w in text for w in ("interior", "lobby", "gym", "lounge", "penthouse", "billiards", "kids", "living")) else \
        "day" if any(w in text for w in ("garden", "walkthrough", "play", "pergola")) else "dusk"
    with open("%s/%s-%02d.png" % (folder, kind, int(t * STEPS) % STEPS), "rb") as f:
        return f.read()
