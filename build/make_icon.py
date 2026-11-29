import math
import struct
import zlib
from pathlib import Path


def make_png(size: int) -> bytes:
    w = h = size
    rows = []
    cx, cy = w / 2.0, h / 2.0
    r_outer = w * 0.46

    for y in range(h):
        row = bytearray([0])  # filter type 0
        for x in range(w):
            # Rounded square background (#0f172a -> #13253e)
            dx = abs(x + 0.5 - cx)
            dy = abs(y + 0.5 - cy)
            corner_r = w * 0.22
            bx = max(0.0, dx - (r_outer - corner_r))
            by = max(0.0, dy - (r_outer - corner_r))
            dist = math.hypot(bx, by) - corner_r

            if dist > 0.8:
                row.extend((0, 0, 0, 0))
                continue

            alpha = 255 if dist < -0.5 else int(max(0, min(255, (0.8 - dist) / 1.3 * 255)))
            t = (x + y) / (2.0 * w)
            r = int(14 + 12 * t)
            g = int(24 + 28 * t)
            b = int(42 + 44 * t)

            # Border highlight
            if dist > -2.0:
                r, g, b = 56, 189, 248

            # Normalized coords [0..1]
            nx = (x + 0.5) / w
            ny = (y + 0.5) / h

            # Draw merge symbol: two input lines merging into one output line
            def seg_dist(px, py, x1, y1, x2, y2):
                vx, vy = x2 - x1, y2 - y1
                wx, wy = px - x1, py - y1
                c1 = vx * wx + vy * wy
                if c1 <= 0:
                    return math.hypot(px - x1, py - y1)
                c2 = vx * vx + vy * vy
                if c2 <= c1:
                    return math.hypot(px - x2, py - y2)
                b_ = c1 / c2
                return math.hypot(px - (x1 + b_ * vx), py - (y1 + b_ * vy))

            d_top = seg_dist(nx, ny, 0.24, 0.30, 0.54, 0.50)
            d_bot = seg_dist(nx, ny, 0.24, 0.70, 0.54, 0.50)
            d_out = seg_dist(nx, ny, 0.54, 0.50, 0.80, 0.50)
            d_line = min(d_top, d_bot, d_out)

            # Nodes
            d_n1 = math.hypot(nx - 0.24, ny - 0.30)
            d_n2 = math.hypot(nx - 0.24, ny - 0.70)
            d_n3 = math.hypot(nx - 0.80, ny - 0.50)

            if d_line < 0.055:
                r, g, b = 56, 189, 248  # cyan
            if d_n1 < 0.085 or d_n2 < 0.085:
                r, g, b = 167, 139, 250  # violet
            if d_n3 < 0.095:
                r, g, b = 16, 185, 129  # emerald

            row.extend((r, g, b, alpha))
        rows.append(bytes(row))

    raw = b"".join(rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def build_ico(out_path: Path) -> None:
    sizes = [64, 32]
    images = [(s, make_png(s)) for s in sizes]
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = []
    for s, png in images:
        dim = 0 if s >= 256 else s
        entries.append(struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(png), offset))
        offset += len(png)
    out_path.write_bytes(header + b"".join(entries) + b"".join(png for _, png in images))


if __name__ == "__main__":
    out = Path(__file__).resolve().parent / "app.ico"
    build_ico(out)
    print(f"Icona creata: {out}")
