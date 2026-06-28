"""Generate app.ico (download-arrow glyph) using only the standard library.

Produces a multi-size .ico whose entries are PNG-encoded (valid since Vista).
Run once to (re)create app.ico; not needed at runtime.
"""
import struct
import zlib
import os

SIZES = [16, 32, 48, 64, 128, 256]

# Palette
BG_TOP = (37, 99, 235)      # blue
BG_BOT = (29, 78, 216)      # darker blue
ARROW = (255, 255, 255)     # white


def _px(buf, w, x, y, rgba):
    if 0 <= x < w and 0 <= y < w:
        i = (y * w + x) * 4
        buf[i:i + 4] = bytes(rgba)


def render(n):
    """Return raw RGBA bytes for an n x n icon."""
    buf = bytearray(n * n * 4)
    r = n / 2.0
    cx = cy = r
    for y in range(n):
        for x in range(n):
            dx, dy = x + 0.5 - cx, y + 0.5 - cy
            dist = (dx * dx + dy * dy) ** 0.5
            if dist <= r - 0.5:
                # vertical gradient background, rounded disc
                t = y / max(1, n - 1)
                bg = tuple(
                    int(BG_TOP[k] * (1 - t) + BG_BOT[k] * t) for k in range(3)
                )
                # anti-alias edge
                a = 255
                edge = dist - (r - 1.5)
                if edge > 0:
                    a = max(0, int(255 * (1 - edge / 1.0)))
                _px(buf, n, x, y, (*bg, a))

    # Draw a download arrow (vertical stem + chevron head + base bar)
    stem_w = max(1, n // 8)
    stem_top = int(n * 0.22)
    stem_bot = int(n * 0.58)
    for y in range(stem_top, stem_bot):
        for x in range(int(cx - stem_w / 2), int(cx + stem_w / 2)):
            _px(buf, n, x, y, (*ARROW, 255))

    # Arrow head (filled triangle pointing down)
    head_half = int(n * 0.20)
    head_top = stem_bot - max(1, n // 14)
    head_bot = int(n * 0.72)
    h = head_bot - head_top
    for j in range(h):
        frac = j / max(1, h)
        half = int(head_half * (1 - frac))
        y = head_top + j
        for x in range(int(cx - half), int(cx + half) + 1):
            _px(buf, n, x, y, (*ARROW, 255))

    # Base bar (the "tray")
    bar_y0 = int(n * 0.78)
    bar_y1 = bar_y0 + max(1, n // 12)
    bar_half = int(n * 0.22)
    for y in range(bar_y0, bar_y1):
        for x in range(int(cx - bar_half), int(cx + bar_half)):
            _px(buf, n, x, y, (*ARROW, 255))

    return bytes(buf)


def to_png(rgba, n):
    """Encode raw RGBA into PNG bytes (stdlib zlib)."""
    def chunk(typ, data):
        c = typ + data
        return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)

    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", n, n, 8, 6, 0, 0, 0)  # 8-bit RGBA
    raw = bytearray()
    for y in range(n):
        raw.append(0)  # filter type 0
        raw.extend(rgba[y * n * 4:(y + 1) * n * 4])
    idat = zlib.compress(bytes(raw), 9)
    return sig + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def main():
    pngs = [(n, to_png(render(n), n)) for n in SIZES]
    # ICO header
    out = bytearray()
    out += struct.pack("<HHH", 0, 1, len(pngs))  # reserved, type=icon, count
    offset = 6 + 16 * len(pngs)
    for n, data in pngs:
        w = 0 if n >= 256 else n
        h = 0 if n >= 256 else n
        out += struct.pack("<BBBBHHII", w, h, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    for _, data in pngs:
        out += data

    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.ico")
    with open(path, "wb") as f:
        f.write(out)
    print(f"Wrote {path} ({len(out)} bytes, sizes={SIZES})")


if __name__ == "__main__":
    main()
