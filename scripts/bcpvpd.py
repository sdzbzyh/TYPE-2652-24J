#!/usr/bin/env python3
"""IBM ``BCPVPD`` (.FL1) 固件包解压器 —— 纯 Python，无外部工具。

``$0182000.FL1`` 开头的 ``BCPVPD`` 头部共 0x52 字节，其后是 Phoenix LZSS
压缩流（4 KB 环形窗口、8 位标志位、offset 偏置 0xFEE、匹配长度 3..18）。
本脚本实现的就是 ``bcpvpd`` / phcomp 的等价解压，用来把更新包还原成
完整 BIOS 镜像。

实测结果（$0182000.FL1, 439,400 B）:
    0x00 "BCPVPD" 版本 1.19 / 日期 10/16/06
    0x23 "UVPD0RESERVE1EET73WW"
    0x52 压缩流起点（不是 0x100/0x200，也不是"末尾 512 KB"）
    解压后 526,726 B（0x80986），其中前 0x80000 B 与
    IBM-1EET73WW(1.19).rom 在 0x2000 之后逐字节相同，仅前 8 KB
    （NAPI 头部区，由刷写程序按机器重新生成）不同。

命令：
    python3 scripts/bcpvpd.py '$0182000.FL1' output/fl1/A30_from_FL1.bin
    python3 scripts/bcpvpd.py '$0182000.FL1' out.bin --compare 'IBM-1EET73WW(1.19).rom'
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

FL1_PAYLOAD_OFFSET = 0x52  # BCPVPD 头长度；0x53 处才是 "NAPI" 的第一个字节
WINDOW = 0x1000
OFFSET_BIAS = 0xFEE


def lzss_decode(src: bytes, size_hint: int | None = None) -> bytes:
    """解 Phoenix LZSS 流（bsdiff 风格：LSB 优先标志位）。"""
    out = bytearray()
    ring = bytearray(WINDOW)
    wpos = 0
    i = 0
    n = len(src)
    bitbuf = 0
    bitcount = 8
    while i < n:
        if bitcount == 8:
            bitbuf = src[i]
            bitcount = -1
        elif (bitbuf >> bitcount) & 1:
            byte = src[i]
            ring[wpos & 0xFFF] = byte
            wpos += 1
            out.append(byte)
        elif i + 1 < n:
            offset = ((src[i] | ((src[i + 1] & 0xF0) << 4)) - OFFSET_BIAS) & 0xFFF
            length = (src[i + 1] & 0x0F) + 3
            for k in range(length):
                byte = ring[(offset + k) & 0xFFF]
                ring[wpos & 0xFFF] = byte
                wpos += 1
                out.append(byte)
            i += 1
        else:
            break
        i += 1
        bitcount += 1
        if size_hint is not None and len(out) >= size_hint:
            break
    return bytes(out)


def unpack_fl1(data: bytes) -> tuple[bytes, dict]:
    """解包 BCPVPD 容器，返回 (镜像字节, 元数据)。"""
    if data[:6] != b"BCPVPD":
        raise ValueError("不是 BCPVPD/.FL1 文件")
    payload = data[FL1_PAYLOAD_OFFSET:]
    image = lzss_decode(payload)
    meta = {
        "container": "BCPVPD",
        "container_size": len(data),
        "payload_offset": hex(FL1_PAYLOAD_OFFSET),
        "payload_size": len(payload),
        "image_size": len(image),
        "image_sha256": hashlib.sha256(image).hexdigest(),
        "image_head_hex": image[:16].hex(" "),
    }
    return image, meta


def main() -> int:
    if len(sys.argv) < 3:
        print("用法: python3 bcpvpd.py <input.FL1> <output.bin> [--compare <rom>]")
        return 1
    src_path = Path(sys.argv[1])
    out_path = Path(sys.argv[2])
    compare = None
    if "--compare" in sys.argv:
        compare = Path(sys.argv[sys.argv.index("--compare") + 1])

    data = src_path.read_bytes()
    image, meta = unpack_fl1(data)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(image)
    for k, v in meta.items():
        print(f"[*] {k}: {v}")
    print(f"[+] 解压结果写入 {out_path}")

    if compare and compare.is_file():
        rom = compare.read_bytes()
        n = min(len(image), len(rom))
        diffs = [i for i in range(n) if image[i] != rom[i]]
        first = diffs[0] if diffs else None
        last = diffs[-1] if diffs else None
        print(f"[*] 与 {compare.name} 对比（前 {n} B）: 差异 {len(diffs)} 字节 "
              f"({len(diffs) / n * 100:.2f}%)")
        if diffs:
            print(f"[*] 首个差异 0x{first:05X}，最后一个差异 0x{last:05X}")
            print("[*] 结论: 差异集中在 NAPI 头部区（刷写程序按机型重算），"
                  "0x2000 之后两者一致。" if last < 0x2000 else
                  "[!] 差异超出头部区，请人工核对。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
