"""Generate the program icon (app.ico) with the standard library only.

The icon is a round-cornered tile with a martini glass, so the exe does not
carry the build tool's default icon.

usage: python make_icon.py <output.ico> [<preview.png>]

Copyright (c) 2026 DelayNooMore
SPDX-License-Identifier: CC-BY-NC-4.0
"""

import struct
import sys
import zlib

SIZES = (16, 32, 48, 64, 256)
SUB = 4  # sub-samples per axis, for anti-aliasing
TOP = (190, 92, 30)
BOTTOM = (122, 44, 18)
GLASS = (253, 230, 138)
WINE = (251, 191, 36)
BOWL = [(0.23, 0.25), (0.77, 0.25), (0.5, 0.56)]


def tile(p):
    """True inside the round-cornered background tile; p is normalised to 0..1."""
    x, y = (p[0] - 0.5) * 2, (p[1] - 0.5) * 2
    radius = 0.44
    qx, qy = abs(x) - (1 - radius), abs(y) - (1 - radius)
    outside = max(qx, 0) ** 2 + max(qy, 0) ** 2
    return outside ** 0.5 + min(max(qx, qy), 0) - radius <= 0


def triangle(p, a, b, c):
    def side(p1, p2, p3):
        return (p1[0] - p3[0]) * (p2[1] - p3[1]) - (p2[0] - p3[0]) * (p1[1] - p3[1])

    d1, d2, d3 = side(p, a, b), side(p, b, c), side(p, c, a)
    return not ((d1 < 0 or d2 < 0 or d3 < 0) and (d1 > 0 or d2 > 0 or d3 > 0))


def bar(p, x0, y0, x1, y1):
    return x0 <= p[0] <= x1 and y0 <= p[1] <= y1


def sample(p):
    """Colour of the icon at a normalised point, or None where it is transparent."""
    if not tile(p):
        return None
    colour = tuple(round(t + (b - t) * p[1]) for t, b in zip(TOP, BOTTOM))
    if triangle(p, *BOWL):
        colour = WINE if p[1] > 0.33 else GLASS
        if abs(p[1] - BOWL[0][1]) < 0.022:
            colour = GLASS  # rim
    if bar(p, 0.47, 0.56, 0.53, 0.74) or bar(p, 0.32, 0.74, 0.68, 0.79):
        colour = GLASS  # stem and foot
    return colour


def render(size):
    """Return the image as a list of BGRA rows, top row first."""
    rows = []
    for py in range(size):
        row = bytearray()
        for px in range(size):
            red = green = blue = cover = 0
            for sy in range(SUB):
                for sx in range(SUB):
                    colour = sample(((px + (sx + 0.5) / SUB) / size, (py + (sy + 0.5) / SUB) / size))
                    if colour:
                        red += colour[0]
                        green += colour[1]
                        blue += colour[2]
                        cover += 1
            if cover:
                row += bytes((round(blue / cover), round(green / cover), round(red / cover),
                              round(255 * cover / (SUB * SUB))))
            else:
                row += b"\0\0\0\0"
        rows.append(bytes(row))
    return rows


def icon_bitmap(rows):
    """One image in an .ico file: a 32-bit DIB followed by an all-zero AND mask."""
    size = len(rows)
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, 0, 0, 0, 0, 0)
    mask = b"\0" * (((size + 31) // 32) * 4 * size)
    return header + b"".join(reversed(rows)) + mask


def write_icon(path):
    images = [(size, icon_bitmap(render(size))) for size in SIZES]
    with open(path, "wb") as f:
        f.write(struct.pack("<HHH", 0, 1, len(images)))
        offset = 6 + 16 * len(images)
        for size, data in images:
            f.write(struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), offset))
            offset += len(data)
        for _, data in images:
            f.write(data)


def write_png(path, rows):
    """Uncompressed 256px preview, so the icon can be looked at without an .ico viewer."""
    # The rows are BGRA (what .ico needs); PNG wants RGBA.
    raw = b"".join(
        b"\0" + bytes(channel for x in range(len(row) // 4)
                     for channel in (row[4 * x + 2], row[4 * x + 1], row[4 * x], row[4 * x + 3]))
        for row in rows)

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n")
        f.write(chunk(b"IHDR", struct.pack(">IIBBBBB", 256, 256, 8, 6, 0, 0, 0)))
        f.write(chunk(b"IDAT", zlib.compress(raw, 9)))
        f.write(chunk(b"IEND", b""))


if __name__ == "__main__":
    write_icon(sys.argv[1])
    if len(sys.argv) > 2:
        write_png(sys.argv[2], render(256))
    print(f"wrote {sys.argv[1]} with sizes {', '.join(map(str, SIZES))}")
