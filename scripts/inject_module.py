#!/usr/bin/env python3
"""往固件里**新增一个 BCP 模块**（不覆盖任何现有模块），并把它挂进模块链。

这是 `docs/BIG_CHIP_PLAN.md` 里 P1 的实现：把一个选项 ROM（先是 2 KB 的测试 ROM，
将来是 Plop / xTIDE / iPXE）放进空闲区，让固件在启动时有机会扫描/加载它。

已确认的结构（见 `docs/BIOS_MOD_GUIDE.md`）：

    模块头 27 B
        +0  u32 previous      上一模块的绝对偏移（链首为 0）
        +4  \\x00 31 31       签名
        +7  u8  id            同类型内的编号（0,1,2…）
        +8  u8  type          ASCII 类型字母（'R' = oprom，'B' = bioscode …）
        +9  u8  head_len      27
        +10 u8  compression   0 = 未压缩
        +11 u16 load_offset   +13 u16 load_segment
        +15 u32 expanded_len  +19 u32 packed_len   +23 u32 next_frag（未压缩时 == 长度）

实测的空闲区（全 0xFF）：`0x2000–0x16504`，共 83,204 B。

用法：
    # 看一眼能放哪、放完长什么样
    python3 scripts/inject_module.py 'IBM-1EET73WW(1.19).rom' blobs/test-oprom-2k.bin \\
        --dry-run

    # 真的生成镜像（同时把两处整片校验和补回 0）
    python3 scripts/inject_module.py 'IBM-1EET73WW(1.19).rom' blobs/test-oprom-2k.bin \\
        -o dist/inject-test.rom --type R --chain

**这个工具只保证"结构合法"**：模块数 +1、链可遍历、两处校验和为 0。
固件到底会不会加载它，只能上机（或编程器 + 实机）验证 —— 见 P1 实验。
"""

from __future__ import annotations

import argparse
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bios_analyzer import (MODULE_HEADER_LEN, MODULE_SIG, TARGET_SIZE,  # noqa: E402
                           checksum8, enumerate_bcp_modules)

HEADER_CHK_RANGE = (0x0000, 0x2000)
HEADER_CHK_BYTE = 0x1FFF
EXT_CHK_RANGE = (0x2000, 0x7B000)
EXTD_VALUE_OFF = 0x691C4


# ---------------------------------------------------------------------------
def sum32(data: bytes) -> int:
    n = len(data) // 4
    return sum(struct.unpack_from("<%dI" % n, data, 0)) & 0xFFFFFFFF


def extended_sum(image: bytes) -> int:
    return sum32(image[EXT_CHK_RANGE[0]:EXT_CHK_RANGE[1]])


def fix_extended(image: bytearray) -> int:
    delta = extended_sum(bytes(image))
    if delta:
        cur = struct.unpack_from("<I", image, EXTD_VALUE_OFF)[0]
        struct.pack_into("<I", image, EXTD_VALUE_OFF, (cur - delta) & 0xFFFFFFFF)
    return delta


def fix_standard(image: bytearray) -> int:
    cur = image[HEADER_CHK_BYTE]
    new = (cur - checksum8(image[HEADER_CHK_RANGE[0]:HEADER_CHK_RANGE[1]])) & 0xFF
    image[HEADER_CHK_BYTE] = new
    return (new - cur) & 0xFF


# ---------------------------------------------------------------------------
def busy_ranges(mods: list[dict]) -> list[tuple[int, int]]:
    return [(m["offset"], m["offset"] + MODULE_HEADER_LEN + m["packed_len"]) for m in mods]


def find_free(image: bytes, size: int, mods: list[dict], start: int = 0x2000) -> int | None:
    """找一段长度 >= size 的全 0xFF、且不与任何模块重叠的空间，返回 16 字节对齐的起点。"""
    busy = sorted(busy_ranges(mods))
    need = MODULE_HEADER_LEN + size
    pos = start
    for lo, hi in busy + [(len(image), len(image))]:
        if hi <= pos:
            continue
        if lo - pos >= need:
            run = image[pos:lo]
            # 必须整段都是擦除态（0xFF），避免覆盖别的东西
            if run == b"\xFF" * len(run):
                return pos
        if hi > pos:
            pos = max(pos, (hi + 15) & ~15)
    return None


def chain_report(mods: list[dict]) -> dict:
    by_off = {m["offset"]: m for m in mods}
    heads = [m for m in mods if int(m["prev_module"], 16) == 0]
    broken = []
    for m in mods:
        prev = int(m["prev_module"], 16)
        if prev and prev not in by_off:
            broken.append((m["unique_name"], hex(prev)))
    # 从每个链首沿地址顺序走一遍，看是否覆盖全部
    reachable = set()
    ordered = sorted(mods, key=lambda m: m["offset"])
    for i, m in enumerate(ordered):
        prev = int(m["prev_module"], 16)
        if prev == 0 or (i and prev == ordered[i - 1]["offset"]):
            reachable.add(m["offset"])
    return {"chains": len(heads), "heads": [m["unique_name"] for m in heads],
            "broken_prev": broken, "reachable": len(reachable), "total": len(mods)}


def build_header(prev: int, module_id: int, type_char: str, load_segment: int,
                 load_offset: int, length: int) -> bytes:
    head = bytearray(MODULE_HEADER_LEN)
    struct.pack_into("<I", head, 0, prev & 0xFFFFFFFF)
    head[4:7] = MODULE_SIG
    head[7] = module_id & 0xFF
    head[8] = ord(type_char)
    head[9] = MODULE_HEADER_LEN
    head[10] = 0                                   # 未压缩
    struct.pack_into("<HH", head, 11, load_offset & 0xFFFF, load_segment & 0xFFFF)
    struct.pack_into("<III", head, 15, length, length, length)   # expanded / packed / next_frag
    return bytes(head)


def inject(image: bytes, blob: bytes, type_char: str = "R", module_id: int | None = None,
           at: int | None = None, load_segment: int = 0, load_offset: int = 0,
           chain: bool = True) -> tuple[bytes, dict]:
    if len(image) != TARGET_SIZE:
        raise SystemExit(f"[!] 镜像必须是 {TARGET_SIZE} B（现在 {len(image)}）")
    if not blob:
        raise SystemExit("[!] blob 为空")
    mods = enumerate_bcp_modules(image)

    pos = at if at is not None else find_free(image, len(blob), mods)
    if pos is None:
        raise SystemExit("[!] 找不到足够大的空闲区（全 0xFF 且不与模块重叠）")
    for m in mods:
        lo, hi = m["offset"], m["offset"] + MODULE_HEADER_LEN + m["packed_len"]
        if pos < hi and pos + MODULE_HEADER_LEN + len(blob) > lo:
            raise SystemExit(f"[!] 目标 0x{pos:X} 与模块 {m['unique_name']} 重叠")

    if module_id is None:
        same = [m["id"] for m in mods if m["type_char"] == type_char]
        module_id = (max(same) + 1) if same else 0

    old_head = next((m for m in mods if int(m["prev_module"], 16) == 0), None)
    buf = bytearray(image)
    buf[pos:pos + MODULE_HEADER_LEN] = build_header(0, module_id, type_char,
                                                    load_segment, load_offset, len(blob))
    buf[pos + MODULE_HEADER_LEN:pos + MODULE_HEADER_LEN + len(blob)] = blob

    chained_head = None
    if chain and old_head is not None:
        struct.pack_into("<I", buf, old_head["offset"], pos & (len(image) - 1))
        chained_head = old_head["unique_name"]

    std_delta = fix_standard(buf)               # 幂等：本来就 0 时 Δ=0（块从 0x2000 起，通常不动）
    ext_delta = fix_extended(buf)

    new = bytes(buf)
    mods_after = enumerate_bcp_modules(new)
    rep = chain_report(mods_after)
    meta = {
        "module": f"{ {'R': 'oprom'}.get(type_char, 'type' + type_char) }{module_id}",
        "offset": hex(pos), "type_char": type_char, "id": module_id,
        "size": len(blob), "load_segment": hex(load_segment), "load_offset": hex(load_offset),
        "chained": chained_head, "old_head": chained_head,
        "modules_before": len(mods), "modules_after": len(mods_after),
        "chains": rep["chains"], "reachable": rep["reachable"],
        "broken_prev": rep["broken_prev"],
        "standard_checksum": checksum8(new[HEADER_CHK_RANGE[0]:HEADER_CHK_RANGE[1]]),
        "extended_checksum": extended_sum(new),
        "standard_delta": std_delta, "extended_delta": ext_delta,
    }
    return new, meta


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="把 blob 作为新模块注入固件空闲区")
    ap.add_argument("rom")
    ap.add_argument("blob")
    ap.add_argument("-o", "--out")
    ap.add_argument("--type", dest="type_char", default="R", help="模块类型字母（默认 R = oprom）")
    ap.add_argument("--id", type=lambda s: int(s, 0), default=None, help="模块编号（默认自动）")
    ap.add_argument("--at", type=lambda s: int(s, 0), default=None, help="指定偏移（默认自动找空闲区）")
    ap.add_argument("--seg", type=lambda s: int(s, 0), default=0, help="load_segment")
    ap.add_argument("--off", type=lambda s: int(s, 0), default=0, help="load_offset")
    ap.add_argument("--no-chain", action="store_true", help="不改链首的 previous（做成独立链）")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv[1:])

    image = Path(a.rom).read_bytes()
    blob = Path(a.blob).read_bytes()
    new, meta = inject(image, blob, a.type_char, a.id, a.at, a.seg, a.off, not a.no_chain)

    print(f"[*] 注入 {a.blob} → 0x{int(meta['offset'], 16):X} "
          f"（{meta['size']} B，type='{meta['type_char']}' id={meta['id']}）")
    print(f"[*] 模块数 {meta['modules_before']} → {meta['modules_after']}，"
          f"链 {meta['chains']} 条，可遍历 {meta['reachable']}/{meta['modules_after']}")
    if meta["chained"]:
        print(f"[*] 已把原链首 {meta['chained']} 的 previous 指向新模块")
    print(f"[*] 标准校验 sum8={meta['standard_checksum']}（Δ={meta['standard_delta']}）  "
          f"扩展校验 sum32=0x{meta['extended_checksum']:08X}（Δ=0x{meta['extended_delta']:08X}）")
    if meta["broken_prev"]:
        print(f"[!] previous 指向不存在的模块: {meta['broken_prev']}")
    if meta["reachable"] != meta["modules_after"]:
        print(f"[!] 链只覆盖 {meta['reachable']}/{meta['modules_after']}")
    ok = not meta["broken_prev"] and meta["reachable"] == meta["modules_after"] \
        and meta["standard_checksum"] == 0 and meta["extended_checksum"] == 0
    print("[+] 结构检查通过" if ok else "[!] 结构检查未通过")

    if a.dry_run:
        print("（--dry-run：未写出镜像）")
        return 0 if ok else 2
    if not a.out:
        raise SystemExit("[!] 需要 -o/--out（或用 --dry-run）")
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_bytes(new)
    print(f"[+] 写出 {a.out}（{len(new)} B）")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
