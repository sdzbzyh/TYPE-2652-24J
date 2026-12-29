#!/usr/bin/env python3
"""Microsoft EXEPACK 解包器（纯 Python，16 位 DOS EXE）。

用途：IBM 更新包里的小工具（``TPCHKS.EXE`` 等）是 EXEPACK 压缩的，
解包后才能反汇编看清它们的校验逻辑。

算法（EXEPACK 反向流）
----------------------
1. 打包流从 ``e_cparhdr*16`` 起，到 ``(e_cparhdr + e_cs)*16`` 止，整体**按字节反转**；
2. 跳过开头的 0xFF 填充；
3. 循环读指令 ``opcode, count(大端 16 位)``：
   * ``opcode & 0xFE == 0xB0`` → 用下一个字节填充 ``count`` 字节；
   * ``opcode & 0xFE == 0xB2`` → 从流中直接复制 ``count`` 字节；
   * ``opcode & 1`` → 结束；
4. 剩余字节原样复制；
5. 输出整体再反转一次，即得解包后的映像。

参考：w4kfu/unEXEPACK 的 ``unpack.c``（同算法，C 版），本文件为其 Python 重写。

用法：
    python3 scripts/exepack.py TPCHKS.EXE out.bin          # 解包成裸映像
    python3 scripts/exepack.py TPCHKS.EXE out.exe --exe    # 还原成可执行 DOS EXE
"""

from __future__ import annotations

import struct
import sys
from pathlib import Path

EXEPACK_SIG = b"RB"


def _hdr(d: bytes) -> dict:
    (magic, cblp, cp, crlc, cparhdr, minalloc, maxalloc, ss, sp, csum, ip, cs,
     lfarlc, ovno) = struct.unpack_from("<2sHHHHHHHHHHHHH", d, 0)
    if magic != b"MZ":
        raise ValueError("不是 DOS EXE（缺 MZ 头）")
    return dict(cblp=cblp, cp=cp, cparhdr=cparhdr, ss=ss, sp=sp, ip=ip, cs=cs, ovno=ovno)


def is_exepack(d: bytes) -> bool:
    """EXEPACK 的简单判据：``e_cs`` 指向的段落里有 "RB" 签名。"""
    try:
        h = _hdr(d)
    except ValueError:
        return False
    off = (h["cparhdr"] + h["cs"]) * 16
    return off + 18 <= len(d) and d[off + 16:off + 18] == EXEPACK_SIG


def unpack(d: bytes) -> tuple[bytes, dict]:
    h = _hdr(d)
    exepack_offset = (h["cparhdr"] + h["cs"]) * 16
    (real_ip, real_cs, mem_start, exepack_size, real_sp, real_ss,
     dest_paras, skip_len, sig) = struct.unpack_from("<HHHHHHHHH", d, exepack_offset)
    if sig != EXEPACK_SIG and skip_len != 0x4252:
        raise ValueError("没有 EXEPACK 签名（RB）")

    out_size = dest_paras * 16
    packed = bytearray(d[h["cparhdr"] * 16:exepack_offset])
    packed.reverse()
    src = 0
    while src < len(packed) and packed[src] == 0xFF:
        src += 1

    out = bytearray()
    while True:
        if src + 3 > len(packed):
            break
        opcode = packed[src]
        count = (packed[src + 1] << 8) | packed[src + 2]
        src += 3
        if (opcode & 0xFE) == 0xB0:
            fill = packed[src]
            src += 1
            out += bytes([fill]) * count
        elif (opcode & 0xFE) == 0xB2:
            out += packed[src:src + count]
            src += count
        else:
            raise ValueError(f"未知 EXEPACK 操作码 0x{opcode:02X} @ {src - 3}")
        if opcode & 1:
            break
    out += packed[src:]
    if len(out) > out_size:
        raise ValueError(f"解包溢出 {len(out)} > {out_size}")
    out.reverse()
    info = dict(real_ip=real_ip, real_cs=real_cs, real_sp=real_sp, real_ss=real_ss,
                mem_start=mem_start, exepack_size=exepack_size,
                unpacked_size=out_size, produced=len(out))
    return bytes(out), info


def rebuild_exe(d: bytes, image: bytes, info: dict) -> bytes:
    """把解包映像拼回一个可运行的 DOS EXE（简单版：不使用原重定位表）。"""
    hdr = bytearray(d[:0x20])
    pages = (len(image) + 0x20 + 511) // 512
    last = (len(image) + 0x20) % 512 or 512
    struct.pack_into("<H", hdr, 2, last)              # e_cblp
    struct.pack_into("<H", hdr, 4, pages)             # e_cp
    struct.pack_into("<H", hdr, 6, 0)                 # e_crlc
    struct.pack_into("<H", hdr, 0x0C, 0x1E)           # e_lfarlc
    struct.pack_into("<H", hdr, 0x0E, 0)              # e_ovno
    struct.pack_into("<H", hdr, 0x08, info["real_ss"])  # e_ss
    struct.pack_into("<H", hdr, 0x0A, info["real_sp"])  # e_sp
    struct.pack_into("<H", hdr, 0x14, info["real_ip"])  # e_ip
    struct.pack_into("<H", hdr, 0x16, info["real_cs"])  # e_cs
    body = bytes(hdr) + image
    if len(body) % 512:
        body += bytes(512 - len(body) % 512)
    return body


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print("用法: python3 exepack.py <in.exe> <out> [--exe]")
        return 1
    src, dst = Path(argv[1]), Path(argv[2])
    data = src.read_bytes()
    image, info = unpack(data)
    if "--exe" in argv:
        image = rebuild_exe(data, image, info)
    dst.write_bytes(image)
    print(f"[+] {src.name}: {len(data)} B → {len(image)} B "
          f"(cs:ip={info['real_cs']:04X}:{info['real_ip']:04X}, "
          f"ss:sp={info['real_ss']:04X}:{info['real_sp']:04X}) → {dst}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
