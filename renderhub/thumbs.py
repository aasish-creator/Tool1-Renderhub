"""Small previews of finished pictures, so the dashboard never has to load a full 8K file. Standard library only."""
import array
import base64
import collections
import itertools
import math
import os
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib

WIDTH = 960                # for EXR files, which Python reads itself
SHARP = 1600               # for everything Windows makes smaller: the dashboard shows it large
PLAIN = 1500 * 1024        # a PNG or JPG up to this size is sent as it is
MOST = 1900 * 1024         # the controller takes previews of up to 2 MB
MINUS_128 = bytes((i - 128) & 255 for i in range(256))
SHRINK = r"""Add-Type -AssemblyName System.Drawing
$i = [Drawing.Image]::FromFile($env:HUB_FROM)
$s = [Math]::Min(1, [int]$env:HUB_WIDTH / $i.Width)
$b = New-Object Drawing.Bitmap ([int][Math]::Max(1, $i.Width * $s)), ([int][Math]::Max(1, $i.Height * $s)), ([Drawing.Imaging.PixelFormat]::Format24bppRgb)
$g = [Drawing.Graphics]::FromImage($b)
$g.InterpolationMode = 'HighQualityBicubic'
$g.DrawImage($i, 0, 0, $b.Width, $b.Height)
$c = [Drawing.Imaging.ImageCodecInfo]::GetImageEncoders() | Where-Object { $_.MimeType -eq 'image/jpeg' }
$p = New-Object Drawing.Imaging.EncoderParameters 1
$p.Param[0] = New-Object Drawing.Imaging.EncoderParameter ([Drawing.Imaging.Encoder]::Quality), ([long]88)
$b.Save($env:HUB_TO, $c, $p)"""


def png(rows, width):
    """8-bit RGB rows to a PNG file."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, len(rows), 8, 2, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(b"".join(b"\0" + r for r in rows), 6)) + chunk(b"IEND", b""))


def to_screen(v):
    """Linear light to the brightness a screen expects, 0 to 255."""
    if not v > 0:
        return 0
    v = min(v, 1.0)
    return int(round(255 * (12.92 * v if v <= .0031308 else 1.055 * v ** (1 / 2.4) - .055)))


def half_table():
    out = bytearray(65536)
    for h in range(0x7C00):            # the other half of the table is negative and stays black
        e, m = h >> 10, h & 1023
        out[h] = to_screen(m * 2.0 ** -24 if e == 0 else (1 + m / 1024.0) * 2.0 ** (e - 15))
    for h in range(0x7C00, 0x7C01):    # infinitely bright
        out[h] = 255
    return bytes(out)


_table = None


def unpack_zip(data, size):
    """OpenEXR's ZIP: deflated differences, with the low and high bytes stored apart."""
    if len(data) == size:              # it did not get smaller, so it was stored as it was
        return data
    t = zlib.decompress(data)
    t = t[:1] + t[1:].translate(MINUS_128)
    t = array.array("I", itertools.accumulate(t)).tobytes()
    t = t[::4] if sys.byteorder == "little" else t[3::4]
    out = bytearray(len(t))
    middle = (len(t) + 1) // 2
    out[0::2], out[1::2] = t[:middle], t[middle:]
    return bytes(out)


def exr(path, width=WIDTH):
    """Reads an EXR (uncompressed or ZIP, one part, in lines) into 8-bit RGB rows. Returns (rows, width) or None."""
    global _table
    with open(path, "rb") as f:
        head = f.read(8)
        if len(head) < 8 or head[:4] != b"v/1\x01" or struct.unpack("<I", head[4:])[0] & 0x1A00:       # tiles, deep data, several parts
            return None

        def word():
            out = b""
            while True:
                c = f.read(1)
                if c in (b"\0", b""):
                    return out
                out += c
        info = {}
        while True:
            name = word()
            if not name:
                break
            word()
            info[name] = f.read(struct.unpack("<I", f.read(4))[0])
        lines = {0: 1, 2: 1, 3: 16}.get(info[b"compression"][0])
        if not lines:
            return None
        x0, y0, x1, y1 = struct.unpack("<4i", info[b"dataWindow"])
        w, h, raw, channels, offset = x1 - x0 + 1, y1 - y0 + 1, info[b"channels"], {}, 0
        while raw[:1] != b"\0":
            name, _, raw = raw.partition(b"\0")
            kind, _, sx, sy = struct.unpack("<iiii", raw[:16])
            raw = raw[16:]
            if (sx, sy) != (1, 1):
                return None
            channels[name] = (offset, kind)
            offset += w * (2 if kind == 1 else 4)
        want = [channels.get(c) for c in (b"R", b"G", b"B")]
        if None in want:
            grey = channels.get(b"Y")
            if not grey:
                return None
            want = [grey] * 3
        table = [struct.unpack("<Q", f.read(8))[0] for _ in range(-(-h // lines))]
        step = max(1, -(-w // width))
        if _table is None:
            _table = half_table()
        rows, block, held = [], None, -1
        for y in range(0, h - h % step or h, step):
            pair = []
            for yy in sorted({y, min(h - 1, y + step // 2)}):       # two lines and two columns per dot, for a calmer picture
                if yy // lines != held:
                    held = yy // lines
                    f.seek(table[held])
                    size = struct.unpack("<iI", f.read(8))[1]
                    block = unpack_zip(f.read(size), offset * min(lines, h - held * lines))
                start = (yy % lines) * offset
                line = []
                for at, kind in want:
                    cells = array.array("H" if kind == 1 else "f" if kind == 2 else "I")
                    cells.frombytes(block[start + at:start + at + w * (2 if kind == 1 else 4)])
                    if sys.byteorder != "little":
                        cells.byteswap()
                    for shift in sorted({0, step // 2}):
                        some = cells[shift::step][:w // step]
                        line.append(bytes(map(_table.__getitem__, some)) if kind == 1 else bytes(to_screen(v) for v in some))
                pair.append(line)
            per = len(pair[0]) // 3
            row = bytearray(3 * (w // step))
            for c in range(3):
                parts = [line[c * per + s] for line in pair for s in range(per)]
                row[c::3] = parts[0] if len(parts) == 1 else bytes(sum(p) // len(parts) for p in zip(*parts))
            rows.append(bytes(row))
        return rows, w // step


def shrink(path, width):
    """Windows makes the small JPG itself; that is much faster than Python for an 8K picture."""
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "small.jpg")
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", SHRINK], check=True, timeout=120,
                       env=dict(os.environ, HUB_FROM=path, HUB_TO=out, HUB_WIDTH=str(width)), stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=0x08000000 | 0x00004000)
        with open(out, "rb") as f:
            return f.read()


def make(path, width=WIDTH):
    """A small PNG or JPG of this picture, or None when the format cannot be read here."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".exr":
        got = exr(path, width)
        return png(*got) if got else None
    if ext in (".png", ".jpg") and os.path.getsize(path) <= PLAIN:
        with open(path, "rb") as f:
            return f.read()
    return shrink(path, SHARP) if os.name == "nt" and ext in (".png", ".jpg", ".tif") else None


class Previews:
    """Makes previews one at a time, away from the render. The agent sends one with each report."""
    EVERY = 15.0            # seconds between previews of the same animation

    def __init__(self):
        self.todo, self.ready, self.last = collections.deque(), collections.deque(maxlen=60), {}
        self.wake = threading.Event()
        threading.Thread(target=self.work, daemon=True).start()

    def offer(self, job, idx, path, single):
        now = time.time()
        if not single and now - self.last.get(job, 0) < self.EVERY:
            return
        self.last[job] = now
        self.todo.append((job, idx, path))
        self.wake.set()

    def work(self):
        while True:
            self.wake.wait()
            self.wake.clear()
            while self.todo:
                job, idx, path = self.todo.popleft()
                try:
                    data = next((d for d in (make(path, w) for w in (WIDTH, WIDTH // 2, WIDTH // 4)) if not d or len(d) <= MOST), None)
                except Exception:       # a preview is nice to have; the picture itself is fine
                    data = None
                if data:
                    self.ready.append({"job": job, "idx": idx, "data": base64.b64encode(data).decode()})


if __name__ == "__main__":              # python -m renderhub.thumbs picture.exr small.png
    start, small = time.time(), make(sys.argv[1])
    if small:
        with open(sys.argv[2], "wb") as out_file:
            out_file.write(small)
    print("%s in %.1f s" % ("%d KB" % (len(small) // 1024) if small else "no preview", time.time() - start), math.nan if not small else "")
