#!/usr/bin/env python3
"""8bpp BMP 工具：校验 / 生成 / 转换（纯 Python，不依赖 PIL）。

为什么需要它：A30 的开机画面就是 **标准 8bpp BMP**，包在 BCP 模块里：

| 模块 | 尺寸 | 展开长度 | 结构 |
| ---- | ---- | -------- | ---- |
| `logo9.ROM`  | 268 × 180 | 49,318 B | `0x436 + 268×180 = 49,318` 完全吻合 |
| `logo10.ROM` | 272 × 36  | 10,870 B | 吻合 |
| `logo11.ROM` | 244 × 27  | 7,666 B  | 吻合 |

8bpp BMP 的固定结构（本工具按这个校验）：

    0x00 "BM"               0x02 文件大小        0x0A 像素数据偏移（= 0x36 + 1024 = 0x436）
    0x0E BITMAPINFOHEADER 大小 = 0x28            0x12 宽   0x16 高   0x1C 位深 = 8
    0x2E 颜色数（0 = 用 2^8）                     0x36 起 256 × 4 B 调色板（B,G,R,0）
    0x436 起 像素，行**自下而上**，每行按 4 字节对齐

用法：
    python3 scripts/bmp_tool.py check  logo9.bmp
    python3 scripts/bmp_tool.py gen    out.bmp --width 268 --height 180 --style mark
    python3 scripts/bmp_tool.py convert in.bmp out.bmp --width 272 --height 36
"""

from __future__ import annotations

import struct
import sys
from pathlib import Path

BMP_HDR = 14
INFO_HDR = 40
PALETTE = 256 * 4
DATA_OFF = BMP_HDR + INFO_HDR + PALETTE  # 0x436


def row_size(width: int) -> int:
    return ((width * 8 + 31) // 32) * 4


def expected_size(width: int, height: int) -> int:
    return DATA_OFF + row_size(width) * height


def parse(data: bytes) -> dict:
    if data[:2] != b"BM":
        raise ValueError("不是 BMP（缺 'BM' 标记）")
    size, _, pix_off = struct.unpack_from("<III", data, 2)
    info_size, w, h, planes, bpp = struct.unpack_from("<IiiHH", data, 14)
    colors = struct.unpack_from("<I", data, 46)[0]
    return {"file_size": size, "pixel_offset": pix_off, "info_size": info_size,
            "width": w, "height": abs(h), "bpp": bpp, "colors": colors,
            "top_down": h < 0}


def check(path: Path) -> int:
    data = path.read_bytes()
    try:
        info = parse(data)
    except ValueError as exc:
        print(f"[!] {path}: {exc}")
        return 1
    problems = []
    if info["info_size"] != INFO_HDR:
        problems.append(f"BITMAPINFOHEADER 大小 {info['info_size']} != 40")
    if info["bpp"] != 8:
        problems.append(f"位深 {info['bpp']} != 8")
    if info["pixel_offset"] != DATA_OFF:
        problems.append(f"像素偏移 0x{info['pixel_offset']:X} != 0x{DATA_OFF:X}")
    if info["colors"] not in (0, 256):
        problems.append(f"调色板颜色数 {info['colors']}（应为 0 或 256）")
    want = expected_size(info["width"], info["height"])
    if len(data) != want:
        problems.append(f"文件长度 {len(data)} != 期望 {want}"
                        f"（0x436 + {row_size(info['width'])}×{info['height']}）")
    if info["file_size"] != len(data):
        problems.append(f"头部记录的大小 {info['file_size']} != 实际 {len(data)}")
    print(f"[*] {path.name}: {info['width']}×{info['height']} {info['bpp']}bpp "
          f"像素@0x{info['pixel_offset']:X} {len(data)} B")
    if problems:
        for p in problems:
            print(f"    [!] {p}")
        return 2
    print("    [+] 结构合法（8bpp / 256 色调色板 / 行对齐正确）")
    return 0


# --------------------------------------------------------------------------
# 生成
# --------------------------------------------------------------------------


def _palette_332() -> bytes:
    """3-3-2 RGB 调色板（BGR0），与常见 8bpp 显示一致。"""
    pal = bytearray()
    for i in range(256):
        r = ((i >> 5) & 0x7) * 255 // 7
        g = ((i >> 2) & 0x7) * 255 // 7
        b = (i & 0x3) * 255 // 3
        pal += bytes((b, g, r, 0))
    return bytes(pal)


def _blank(width: int, height: int, rgb: tuple[int, int, int]) -> list[list[tuple[int, int, int]]]:
    return [[rgb] * width for _ in range(height)]


def _line(px, x0: float, y0: float, x1: float, y1: float,
          color, thick: int = 1) -> None:
    """在像素矩阵上画一条带粗细的线（超采样，够用即可）。"""
    h, w = len(px), len(px[0])
    steps = int(max(abs(x1 - x0), abs(y1 - y0)) * 2) + 1
    r = thick / 2.0
    for s in range(steps + 1):
        t = s / steps
        cx, cy = x0 + (x1 - x0) * t, y0 + (y1 - y0) * t
        for dy in range(-int(r), int(r) + 1):
            for dx in range(-int(r), int(r) + 1):
                if dx * dx + dy * dy > r * r:
                    continue
                x, y = int(cx) + dx, int(cy) + dy
                if 0 <= x < w and 0 <= y < h:
                    px[y][x] = color


def _rect(px, x0: int, y0: int, x1: int, y1: int, color) -> None:
    h, w = len(px), len(px[0])
    for y in range(max(0, y0), min(h, y1)):
        for x in range(max(0, x0), min(w, x1)):
            px[y][x] = color


def gen_style(width: int, height: int, style: str):
    """生成几种极简风格（无文字，避免字体依赖）。"""
    if style == "solid":
        return _blank(width, height, (10, 20, 40))

    if style == "mark":
        # 深蓝竖向渐变（上浅下深）+ 居中的几何 "A" 标记 + 底部细分隔线
        px = _blank(width, height, (10, 18, 34))
        for y in range(height):
            t = y / max(height - 1, 1)
            r = int(34 - 22 * t)
            g = int(58 - 38 * t)
            b = int(104 - 66 * t)
            px[y] = [(r, g, b)] * width
        cx, cy = width / 2, height * 0.47
        scale = min(width, height) * 0.36
        accent = (232, 240, 250)
        soft = (96, 150, 210)
        _line(px, cx - scale * 0.66, cy + scale * 0.92, cx, cy - scale, accent, 4)
        _line(px, cx, cy - scale, cx + scale * 0.66, cy + scale * 0.92, accent, 4)
        _line(px, cx - scale * 0.34, cy + scale * 0.20, cx + scale * 0.34, cy + scale * 0.20,
              soft, 4)
        return px

    if style == "banner":
        # 给 272×36 / 244×27 这类"文字条"用的低调渐变条
        px = _blank(width, height, (12, 24, 44))
        for x in range(width):
            t = x / max(width - 1, 1)
            rgb = (int(30 - 18 * t), int(54 - 30 * t), int(96 - 52 * t))
            for y in range(height):
                px[y][x] = rgb
        _rect(px, 0, height - 2, width, height, (90, 140, 200))
        return px

    raise ValueError(f"未知风格 {style}（可用 solid / mark / banner）")


def _palette_from_pixels(px) -> tuple[bytes, dict]:
    """按图像里实际出现的颜色建调色板（≤256 时无损；超出则按亮度抽 256 档近似）。"""
    uniq = {}
    for row in px:
        for c in row:
            uniq[c] = uniq.get(c, 0) + 1
    colors = list(uniq)
    exact = len(colors) <= 256
    if not exact:
        colors.sort(key=lambda c: (c[0] * 299 + c[1] * 587 + c[2] * 114))
        colors = [colors[i * len(colors) // 256] for i in range(256)]
    pal = bytearray()
    for r, g, b in colors:
        pal += bytes((b, g, r, 0))
    pal += b"\x00" * (PALETTE - len(pal))
    if exact:
        index = {c: i for i, c in enumerate(colors)}
        return bytes(pal), index
    # 近似：每个像素找最近的抽样色
    index = {}
    for c in uniq:
        best, bd = 0, 1 << 30
        for i, t in enumerate(colors):
            d = (c[0] - t[0]) ** 2 + (c[1] - t[1]) ** 2 + (c[2] - t[2]) ** 2
            if d < bd:
                best, bd = i, d
        index[c] = best
    return bytes(pal), index


def write_bmp(path: Path, px) -> None:
    height, width = len(px), len(px[0])
    pal, index = _palette_from_pixels(px)
    rs = row_size(width)
    body = bytearray()
    for y in range(height - 1, -1, -1):     # BMP 行自下而上
        if isinstance(px[0][0], tuple):
            row = bytes(index[c] for c in px[y])
        else:
            row = bytes(px[y])
        body += row + b"\x00" * (rs - width)
    data = bytearray()
    data += b"BM" + struct.pack("<IHHI", DATA_OFF + len(body), 0, 0, DATA_OFF)
    data += struct.pack("<IiiHHIIiiII", INFO_HDR, width, height, 1, 8, 0,
                        len(body), 2835, 2835, 256, 0)
    data += pal
    data += body
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(data))


# --------------------------------------------------------------------------
# 转换（任意 BMP → 目标尺寸的 8bpp BMP）
# --------------------------------------------------------------------------


def read_bmp(path: Path) -> tuple[int, int, list[list[tuple[int, int, int]]]]:
    data = path.read_bytes()
    info = parse(data)
    w, h, bpp = info["width"], info["height"], info["bpp"]
    off = info["pixel_offset"]
    rows: list[list[tuple[int, int, int]]] = []
    if bpp == 24:
        rs = ((w * 24 + 31) // 32) * 4
        for y in range(h - 1, -1, -1):
            row = []
            base = off + y * rs
            for x in range(w):
                b, g, r = data[base + x * 3: base + x * 3 + 3]
                row.append((r, g, b))
            rows.append(row)
    elif bpp == 32:
        rs = w * 4
        for y in range(h - 1, -1, -1):
            row = []
            base = off + y * rs
            for x in range(w):
                b, g, r = data[base + x * 4: base + x * 4 + 3]
                row.append((r, g, b))
            rows.append(row)
    elif bpp == 8:
        rs = row_size(w)
        pal = []
        for i in range(256):
            b, g, r = data[BMP_HDR + INFO_HDR + i * 4: BMP_HDR + INFO_HDR + i * 4 + 3]
            pal.append((r, g, b))
        for y in range(h - 1, -1, -1):
            base = off + y * rs
            rows.append([pal[data[base + x]] for x in range(w)])
    else:
        raise ValueError(f"不支持的位深 {bpp}（只支持 8/24/32）")
    return w, h, rows


def convert(src: Path, dst: Path, width: int, height: int) -> None:
    sw, sh, rows = read_bmp(src)
    out = []
    for y in range(height):
        sy = min(sh - 1, int(y * sh / height))
        line = []
        for x in range(width):
            sx = min(sw - 1, int(x * sw / width))
            r, g, b = rows[sy][sx]
            line.append(_idx(r, g, b))
        out.append(line)
    write_bmp(dst, out)
    print(f"[+] {src.name}（{sw}×{sh}）→ {dst}（{width}×{height}, 8bpp, "
          f"{expected_size(width, height)} B）")


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__)
        return 1
    cmd = argv[1]
    if cmd == "check":
        return check(Path(argv[2]))
    if cmd == "gen":
        w = int(argv[argv.index("--width") + 1]) if "--width" in argv else 268
        h = int(argv[argv.index("--height") + 1]) if "--height" in argv else 180
        style = argv[argv.index("--style") + 1] if "--style" in argv else "mark"
        out = Path(argv[2])
        write_bmp(out, gen_style(w, h, style))
        print(f"[+] {out}  {w}×{h} 8bpp  {expected_size(w, h)} B  风格={style}")
        return check(out)
    if cmd == "convert":
        w = int(argv[argv.index("--width") + 1])
        h = int(argv[argv.index("--height") + 1])
        convert(Path(argv[2]), Path(argv[3]), w, h)
        return check(Path(argv[3]))
    print(__doc__)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
