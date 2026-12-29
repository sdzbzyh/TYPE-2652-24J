#!/usr/bin/env python3
"""逐字节比较两个 512 KB 镜像，并把差异段标注到 BCP 模块上。

用途：确认"我们改的东西"和"实际变的字节"完全一致 —— 没有多改一个字节，
      也没有被链条/压缩/校验和连带改到别处。

    python3 scripts/diff_report.py 'IBM-1EET73WW(1.19).rom' dist/1EET73WW-release.rom

输出示例：

    === 0x4ECF7..0x4ECFF (9 B)  oprom0.ROM[0x00F2..0x00FA]  ATI VBIOS
        rom: 6c 78 69 62 6d 2e 76 65 6e   lxibm.ven
        new: 74 79 70 65 32 36 35 32 6a   type2652j
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bios_analyzer import enumerate_bcp_modules  # noqa: E402


def segments(a: bytes, b: bytes, gap: int = 16) -> list[tuple[int, int]]:
    n = min(len(a), len(b))
    diffs = [i for i in range(n) if a[i] != b[i]]
    if len(a) != len(b):
        lo, hi = min(len(a), len(b)), max(len(a), len(b))
        diffs += list(range(lo, hi))
    if not diffs:
        return []
    segs, start, prev = [], diffs[0], diffs[0]
    for i in diffs[1:]:
        if i - prev > gap:
            segs.append((start, prev))
            start = i
        prev = i
    segs.append((start, prev))
    return segs


def owners(mods, lo: int, hi: int) -> list[str]:
    out = []
    for m in mods:
        ms = m["offset"]
        me = ms + 32 + m["packed_len"]          # 头部 0x20 + 压缩数据
        if lo < me and hi >= ms:
            out.append(f"{m['unique_name']}[0x{max(lo, ms) - ms:04X}..0x{min(hi, me) - ms:04X}]")
    return out


def printable(chunk: bytes, limit: int = 12) -> str:
    return "".join(chr(c) if 32 <= c < 127 else "." for c in chunk[:limit])


def parse_ranges(spec: str) -> list[tuple[int, int]]:
    out = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        lo, _, hi = part.partition("-")
        lo_i = int(lo, 16)
        out.append((lo_i, int(hi, 16) if hi else lo_i))
    return out


def main(argv: list[str]) -> int:
    argv = [a for a in argv if a != "--quiet"]
    only: list[tuple[int, int]] = []
    if "--only" in argv:
        i = argv.index("--only")
        only = parse_ranges(argv[i + 1])
        del argv[i:i + 2]
    if len(argv) != 3:
        print(__doc__)
        return 1
    pa, pb = Path(argv[1]), Path(argv[2])
    a, b = pa.read_bytes(), pb.read_bytes()
    mods = enumerate_bcp_modules(b)
    print(f"[*] A = {pa.name}  {len(a)} B")
    print(f"[*] B = {pb.name}  {len(b)} B")
    segs = segments(a, b, gap=16)
    total = sum(e - s + 1 for s, e in segs)
    print(f"[*] 差异 {len(segs)} 段，共 {total} B")
    for s, e in segs:
        own = owners(mods, s, e)
        print(f"\n=== 0x{s:X}..0x{e:X} ({e - s + 1} B)  {' + '.join(own) if own else '(模块外/表头)'}")
        print(f"    {pa.name}: {a[s:e + 1][:16].hex(' '):<48} {printable(a[s:e + 1])}")
        print(f"    {pb.name}: {b[s:e + 1][:16].hex(' '):<48} {printable(b[s:e + 1])}")
    if only:
        stray = [(s, e) for s, e in segs
                 if not any(lo <= s and e <= hi for lo, hi in only)]
        if stray:
            print(f"\n[!] 有 {len(stray)} 段差异落在允许范围之外:")
            for s, e in stray:
                print(f"    0x{s:X}..0x{e:X}")
            return 2
        print("\n[+] 所有差异段都在允许范围内")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
