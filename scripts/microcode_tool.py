#!/usr/bin/env python3
"""Intel CPU 微码容器工具（ThinkPad A30 的 ``update0.ROM``）。

实测结论（`IBM-1EET73WW(1.19).rom`）
-----------------------------------
``update0.ROM``（未压缩，文件偏移 ``0x750A9``，10,256 B）就是微码容器，里面是
**5 条标准 Intel 微码更新**，每条 2048 B，**步长 0x801**（条目之间各有 1 字节 0x00 间隔），
尾部还有 12 B 的 0x00 填充：

| # | 文件偏移 | revision | date（BCD） | signature | platform | 校验和 | 对应社区库文件 |
| - | -------- | -------- | ----------- | --------- | -------- | ------ | -------------- |
| 0 | `0x0000` | `0x0B` | 2000-05-04 | `0x686` | 0x20 | `C25B0947` | `cpu00686_plat20_..._PRD_C25B0947.bin` |
| 1 | `0x0801` | `0x19` | 2001-01-29 | `0x6B0` | 0x20 | `7542A403` | `cpu006B0_plat20_..._PRD_7542A403.bin` |
| 2 | `0x1002` | `0x1D` | 2001-02-20 | `0x6B1` | 0x20 | `6D9B5661` | `cpu006B1_plat20_..._PRD_6D9B5661.bin` |
| 3 | `0x1803` | `0x05` | 2000-12-07 | `0x68A` | 0x80 | `B82BBBC1` | `cpu0068A_plat80_..._PRD_B82BBBC1.bin` |
| 4 | `0x2004` | `0x02` | 2002-01-11 | `0x6B4` | 0x20 | `F512EC8F` | `cpu006B4_plat20_..._PRD_F512EC8F.bin` |

**这 5 条已经是社区微码库（platomav/CPUMicrocodes）里对应 signature+platform 的最新版本**，
所以"升级微码"通常**无事可做**。本工具真正的用途是：

1. `verify` —— 确认容器完好（Intel 校验规则：2048 B 按小端 u32 求和 == 0）；
2. `list` —— 列出本机镜像里到底带了哪些 CPUID/platform 组合，判断某颗 CPU 会不会被更新；
3. `replace` / `append` —— 如果你有更新的（或本镜像缺失的 platform 变体）微码，
   按签名替换或追加一条（追加需要搬移模块，走 `module_tool.py` 的同一套逻辑）。

Intel 微码更新头（48 B，本容器实测字段位置）：

    +0x00 u32 header version (必须 = 1)
    +0x04 u32 update revision
    +0x08 u32 date（BCD，如 0x05042000 = 2000-04-05）
    +0x0C u32 processor signature（CPUID）
    +0x10 u32 checksum（使整条 2048 B 的 u32 和为 0）
    +0x14 u32 loader revision (1)
    +0x18 u32 processor flags（platform ID，如 0x20 / 0x80）
    +0x1C u32 data size（本容器里为 0）
    +0x20 u32 total size（本容器里为 0）
    +0x24 u32 reserved[3]
    +0x30 …   微码数据

用法：
    python3 scripts/microcode_tool.py list   'IBM-1EET73WW(1.19).rom'
    python3 scripts/microcode_tool.py verify 'IBM-1EET73WW(1.19).rom'
    python3 scripts/microcode_tool.py extract 'IBM-1EET73WW(1.19).rom' 2 out.bin
    python3 scripts/microcode_tool.py replace 'IBM-1EET73WW(1.19).rom' 2 new_microcode.bin -o out.rom
    python3 scripts/microcode_tool.py append   image.bin new_microcode.bin -o out.rom   # 需搬移，暂只做校验
"""

from __future__ import annotations

import hashlib
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bios_analyzer import enumerate_bcp_modules  # noqa: E402

ENTRY_SIZE = 0x800          # 每条微码 2048 B
ENTRY_STRIDE = 0x801        # 条目间的 1 字节 0x00 间隔（实测）
MAX_ENTRIES = 64


def locate_container(image: bytes) -> tuple[int, int]:
    """在完整镜像里找 update0 模块，返回 (数据偏移, 长度)。"""
    for m in enumerate_bcp_modules(image):
        if m["name"].startswith("update0"):
            data_off = m["offset"] + 27
            return data_off, m["packed_len"]
    raise SystemExit("镜像里找不到 update0 模块（可能是已解压的裸模块？请直接用 --raw）")


def sum32(blob: bytes) -> int:
    n = len(blob) // 4
    return sum(struct.unpack_from("<%dI" % n, blob, 0)) & 0xFFFFFFFF


def _bcd(value: int) -> int:
    """两位 BCD（0x20 → 20）。"""
    return (value >> 4) * 10 + (value & 0xF)


def _bcd4(value: int) -> int:
    """四位 BCD 年份（0x2000 → 2000）。"""
    return (((value >> 12) & 0xF) * 1000 + ((value >> 8) & 0xF) * 100
            + ((value >> 4) & 0xF) * 10 + (value & 0xF))


def bcd_date(value: int) -> str:
    """旧版 Intel 微码日期是 BCD 的 ``0xMMDDYYYY``。

    实测对照（与社区微码库文件名一一吻合）：
        0x05042000 → 2000-05-04   0x01292001 → 2001-01-29
        0x02202001 → 2001-02-20   0x12072000 → 2000-12-07
        0x01112002 → 2002-01-11
    """
    month, day, year = (value >> 24) & 0xFF, (value >> 16) & 0xFF, value & 0xFFFF
    y, mo, d = _bcd4(year), _bcd(month), _bcd(day)
    if not (1980 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31):
        return f"0x{value:08X}"
    return f"{y:04d}-{mo:02d}-{d:02d}"


def parse_entries(blob: bytes) -> list[dict]:
    """按 0x801 步长解析；对每条做头校验 + 校验和验证。"""
    entries = []
    off = 0
    while off + ENTRY_SIZE <= len(blob) and len(entries) < MAX_ENTRIES:
        ver = struct.unpack_from("<I", blob, off)[0]
        if ver != 1:
            break
        rev, date, sig, csum, loader, flags = struct.unpack_from("<IIIIII", blob, off + 4)
        data = blob[off:off + ENTRY_SIZE]
        entries.append({
            "index": len(entries),
            "offset": off,
            "revision": rev,
            "date_raw": date,
            "date": bcd_date(date),
            "signature": sig,
            "checksum": csum,
            "loader": loader,
            "platform": flags,
            "checksum_ok": sum32(data) == 0,
            "sha256": hashlib.sha256(data).hexdigest(),
        })
        off += ENTRY_STRIDE
    return entries


def describe(e: dict) -> str:
    return (f"#{e['index']} @0x{e['offset']:04X}  sig 0x{e['signature']:05X}  "
            f"plat 0x{e['platform']:02X}  rev 0x{e['revision']:02X}  {e['date']}  "
            f"csum {e['checksum']:08X} {'OK' if e['checksum_ok'] else 'BAD'}")


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__)
        return 1
    cmd = argv[1]
    path = Path(argv[2])
    image = path.read_bytes()
    if "--raw" in argv:
        base, blob = 0, image
    else:
        base, length = locate_container(image)
        blob = image[base:base + length]

    if cmd == "list":
        entries = parse_entries(blob)
        print(f"[*] 容器 @0x{base:05X}，{len(blob)} B，共 {len(entries)} 条微码")
        for e in entries:
            print("   ", describe(e))
        return 0

    if cmd == "verify":
        entries = parse_entries(blob)
        bad = [e for e in entries if not e["checksum_ok"]]
        print(f"[*] {len(entries)} 条微码，校验和异常 {len(bad)} 条")
        for e in bad:
            print("   ", describe(e))
        return 0 if entries and not bad else 2

    if cmd == "extract":
        idx = int(argv[3], 0)
        entries = parse_entries(blob)
        e = next((x for x in entries if x["index"] == idx), None)
        if e is None:
            print(f"没有第 {idx} 条（共 {len(entries)} 条）")
            return 1
        out = Path(argv[4])
        out.write_bytes(blob[e["offset"]:e["offset"] + ENTRY_SIZE])
        print(f"[+] {describe(e)} → {out}")
        return 0

    if cmd == "replace":
        idx = int(argv[3], 0)
        new = Path(argv[4]).read_bytes()
        out = Path(argv[argv.index("-o") + 1]) if "-o" in argv else None
        entries = parse_entries(blob)
        e = next((x for x in entries if x["index"] == idx), None)
        if e is None:
            print(f"没有第 {idx} 条（共 {len(entries)} 条）")
            return 1
        if len(new) != ENTRY_SIZE:
            print(f"[!] 新微码必须是 {ENTRY_SIZE} B（标准 Intel 更新），实际 {len(new)} B")
            return 1
        if sum32(new) != 0:
            print(f"[!] 新微码自身校验和不为 0（0x{sum32(new):08X}），拒绝写入")
            return 1
        new_sig = struct.unpack_from("<I", new, 12)[0]
        if new_sig != e["signature"]:
            print(f"[!] signature 不符：原 0x{e['signature']:05X}，新 0x{new_sig:05X}")
            return 1
        buf = bytearray(image)
        buf[base + e["offset"]:base + e["offset"] + ENTRY_SIZE] = new
        if out:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(buf)
        after = parse_entries(bytes(buf[base:base + len(blob)]))
        print(f"[+] 替换第 {idx} 条：rev 0x{e['revision']:02X} → "
              f"{struct.unpack_from('<I', new, 4)[0]:#04x}，校验 "
              f"{'OK' if all(x['checksum_ok'] for x in after) else 'FAIL'}")
        return 0 if out else 1

    if cmd == "append":
        print("[!] append 需要搬移 update0 模块（容器会变长），请先用 "
              "scripts/module_tool.py 的换入流程；本命令暂只做校验。")
        new = Path(argv[3]).read_bytes()
        if len(new) != ENTRY_SIZE or sum32(new) != 0:
            print("[!] 新微码必须是 2048 B 且校验和为 0")
            return 1
        sig = struct.unpack_from("<I", new, 12)[0]
        have = {e["signature"] for e in parse_entries(blob)}
        print(f"[*] 该条 signature 0x{sig:05X} "
              f"{'已存在（不会生效，除非 platform 不同）' if sig in have else '是新 signature'}")
        return 0

    print(__doc__)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
