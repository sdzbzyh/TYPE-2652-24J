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

反向（打包）也实现了：同一 LZSS 格式的编码器可以把改过的镜像重新封回
``BCPVPD`` 容器，并用解压器回读校验字节级一致。

实测：把 526,726 B 镜像重新压回得到 439,353 B（原厂 payload 439,318 B，
差 35 B / 0.008%），回读与原镜像逐字节相同。

命令：
    python3 scripts/bcpvpd.py '$0182000.FL1' output/fl1/A30_from_FL1.bin
    python3 scripts/bcpvpd.py '$0182000.FL1' out.bin --compare 'IBM-1EET73WW(1.19).rom'
    python3 scripts/bcpvpd.py --pack image.bin '$0182000.FL1' out.FL1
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


MAX_MATCH = 18
MIN_MATCH = 3


def lzss_pack(data: bytes, max_match: int = MAX_MATCH) -> bytes:
    """把镜像编码成 Phoenix LZSS 流（``lzss_decode`` 的逆运算）。

    格式：每 8 个数据项前有一个标志字节（LSB 先），
    置位 = 字面量（1 B），清零 = 回溯引用（2 B，
    高 4 位右半段是 ``(offset + 0xFEE) >> 8``，低 4 位是 ``match_len - 3``）。
    """
    n = len(data)
    out = bytearray()
    index: dict[bytes, list[int]] = {}
    i = 0
    bit = 0
    flags = 0
    flag_pos = 0
    while i < n:
        if bit == 0:
            flag_pos = len(out)
            out.append(0)
            flags = 0
            bit = 1
        best_len = 0
        best_d = 0
        key = data[i:i + MIN_MATCH]
        cands = index.get(key) if i + MIN_MATCH <= n else None
        if cands:
            lo = i - WINDOW
            for j in reversed(cands):
                if j < lo:
                    break
                length = MIN_MATCH
                while (length < max_match and i + length < n
                       and data[j + length] == data[i + length]):
                    length += 1
                if length > best_len:
                    best_len, best_d = length, i - j
                    if length == max_match:
                        break
        if best_len >= MIN_MATCH:
            off = (i - best_d) & 0xFFF
            value = (off + OFFSET_BIAS) & 0xFFF
            out.append(value & 0xFF)
            out.append((((value >> 8) & 0x0F) << 4) | (best_len - MIN_MATCH))
            for k in range(best_len):
                pos = i + k
                if pos + MIN_MATCH <= n:
                    bucket = index.setdefault(data[pos:pos + MIN_MATCH], [])
                    bucket.append(pos)
                    if len(bucket) > 256:
                        del bucket[:128]
            i += best_len
        else:
            flags |= 1 << (bit - 1)
            out.append(data[i])
            if i + MIN_MATCH <= n:
                bucket = index.setdefault(key, [])
                bucket.append(i)
                if len(bucket) > 256:
                    del bucket[:128]
            i += 1
        bit += 1
        if bit == 9:
            out[flag_pos] = flags
            bit = 0
    if bit:
        out[flag_pos] = flags
    return bytes(out)


def pack_fl1(image: bytes, header: bytes) -> tuple[bytes, dict]:
    """把镜像封回 BCPVPD 容器（沿用给定 FL1 的 0x52 字节头部）并自校验。"""
    if len(header) != FL1_PAYLOAD_OFFSET:
        raise ValueError(f"头部必须是 {FL1_PAYLOAD_OFFSET:#x} 字节")
    if header[:6] != b"BCPVPD":
        raise ValueError("头部缺少 BCPVPD 签名")
    payload = lzss_pack(image)
    container = header + payload
    check = lzss_decode(payload)
    if check != image:
        raise ValueError("打包后回读与原镜像不一致")
    meta = {
        "image_size": len(image),
        "payload_size": len(payload),
        "container_size": len(container),
        "roundtrip_ok": True,
        "container_sha256": hashlib.sha256(container).hexdigest(),
    }
    return container, meta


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
    if len(sys.argv) >= 2 and sys.argv[1] == "--pack":
        if len(sys.argv) < 5:
            print("用法: python3 bcpvpd.py --pack <image.bin> <header_source.FL1> <out.FL1>")
            return 1
        image = Path(sys.argv[2]).read_bytes()
        header = Path(sys.argv[3]).read_bytes()[:FL1_PAYLOAD_OFFSET]
        container, meta = pack_fl1(image, header)
        out_path = Path(sys.argv[4])
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(container)
        for k, v in meta.items():
            print(f"[*] {k}: {v}")
        print(f"[+] 已打包 {out_path}")
        return 0
    if len(sys.argv) < 3:
        print("用法: python3 bcpvpd.py <input.FL1> <output.bin> [--compare <rom>]")
        print("      python3 bcpvpd.py --pack <image.bin> <header_source.FL1> <out.FL1>")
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
