#!/usr/bin/env python3
"""BCP 模块工具：列举 / 提取 / 校验链 / **以未压缩形式换入自由空间**。

为什么需要它：27/35 个 BCP 模块是 LHA ``-lh5-`` 压缩的，改一个字节就会破坏压缩流。
要修改它们，只有两条路：
  A. 写一个 ``-lh5-`` 编码器（尚未实现，见 docs/BIOS_MOD_GUIDE.md §8）；
  B. **把改好的明文模块以 ``compression = 0``（不压缩）换到自由空间**，
     再修好模块头的 ``previous`` 链。这条路不需要编码器，而且本 ROM 里
     已有 8 个未压缩模块（oprom0/romexec0/romexec1/update0/decompcode0/
     acpi1/acpi2/bioscode0），说明加载器完全支持 ``compression = 0``。

本工具实现 B 路线：

    module_tool.py list    <image>
    module_tool.py free    <image>
    module_tool.py extract <image> <module> <out.bin>
    module_tool.py verify  <image>
    module_tool.py replace <image> <module> <new_plain.bin> -o <out.rom> [--at 0x2000]

``replace`` 做的事：
  1. 取模块原有 ``previous`` / 类型 / ID / load seg:off；
  2. 在最大 ``0xFF`` 自由区（排除所有模块占用）里放 27 B 新头 + 明文数据；
  3. 把 **后继模块** 的 ``previous`` 改成新偏移；
  4. 把旧位置的签名 ``\\x00 31 31`` 抹掉并填充 ``0xFF``，防止被扫描到旧模块；
  5. 重新校验整条链与全部模块解压结果。

``previous`` 的存储规则（实测）：非链首时存 ``(目标偏移 - 0x80000) & 0xFFFFFFFF``
（即 0xFFF9xxxx 形式），链首为 0；读取时 ``& (size - 1)`` 还原。

⚠️ 这些镜像目前**不能直接刷写**：整片校验（EXTD/CKSM）算法未解出，
且没有实机/仿真验证。见 docs/BIOS_MOD_GUIDE.md §6/§7。
"""

from __future__ import annotations

import hashlib
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bios_analyzer import (  # noqa: E402
    MODULE_HEADER_LEN,
    MODULE_SIG,
    checksum8,
    enumerate_bcp_modules,
)
from lh5 import lh5_decode  # noqa: E402

SIZE_MASK_BASE = 0x80000  # 512 KB


def plaintext_of(image: bytes, mod: dict) -> bytes:
    data_off = mod["offset"] + MODULE_HEADER_LEN
    blob = image[data_off:data_off + mod["packed_len"]]
    if mod["compression"] == "LH5":
        return lh5_decode(blob[4:], mod["expanded_len"])
    return blob


def occupied_ranges(image: bytes, mods: list[dict]) -> list[tuple[int, int]]:
    return [(m["offset"], m["offset"] + MODULE_HEADER_LEN + m["packed_len"]) for m in mods]


def free_runs(image: bytes, mods: list[dict]) -> list[tuple[int, int]]:
    """所有既不在模块内、又全为 0xFF 的连续区间，按长度降序。"""
    busy = bytearray(len(image))
    for start, end in occupied_ranges(image, mods):
        for i in range(start, min(end, len(image))):
            busy[i] = 1
    runs: list[tuple[int, int]] = []
    i = 0
    n = len(image)
    while i < n:
        if image[i] == 0xFF and not busy[i]:
            j = i
            while j < n and image[j] == 0xFF and not busy[j]:
                j += 1
            runs.append((i, j - i))
            i = j
        else:
            i += 1
    runs.sort(key=lambda r: -r[1])
    return runs


def build_header(old: dict, prev_target: int, payload_len: int) -> bytes:
    prev_field = 0 if prev_target == 0 else (prev_target - SIZE_MASK_BASE) & 0xFFFFFFFF
    header = bytearray(MODULE_HEADER_LEN)
    struct.pack_into("<I", header, 0, prev_field)
    header[4:7] = MODULE_SIG
    header[7] = old["id"]
    header[8] = ord(old["type_char"]) if len(old["type_char"]) == 1 else 0x42
    header[9] = MODULE_HEADER_LEN
    header[10] = 0  # compression = none
    struct.pack_into("<HH", header, 11, int(old["load_offset"], 16), int(old["load_segment"], 16))
    struct.pack_into("<III", header, 15, payload_len, payload_len, 0)
    return bytes(header)


def verify(image: bytes, verbose: bool = True) -> dict:
    mods = enumerate_bcp_modules(image)
    starts = {m["offset"] for m in mods}
    problems: list[str] = []
    if len(mods) != 35:
        problems.append(f"模块数 {len(mods)} != 35")
    heads = [m["name"] for m in mods if int(m["prev_module"], 16) == 0]
    for m in mods:
        prev = int(m["prev_module"], 16)
        if prev and prev not in starts:
            problems.append(f"{m['name']} 的 previous=0x{prev:05X} 不是模块起点")
    for m in mods:
        try:
            plain = plaintext_of(image, m)
        except Exception as exc:  # noqa: BLE001
            problems.append(f"{m['name']} 解压失败: {exc}")
            continue
        if len(plain) != m["expanded_len"]:
            problems.append(f"{m['name']} 明文长度 {len(plain)} != {m['expanded_len']}")
    # 用"后继"关系遍历：模块 A 的后继 = previous 指向 A 的那个模块。
    # 每个链首应当能走完一条链，所有模块都应被覆盖（链尾没有后继是正常的）。
    successor: dict[int, int] = {}
    for m in mods:
        prev = int(m["prev_module"], 16)
        if prev and prev in starts:
            successor[prev] = m["offset"]
    covered: set[int] = set()
    chains: list[list[str]] = []
    by_offset = {m["offset"]: m for m in mods}
    for head in [m for m in mods if int(m["prev_module"], 16) == 0]:
        chain = [head["name"]]
        covered.add(head["offset"])
        cur = head["offset"]
        while cur in successor:
            cur = successor[cur]
            if cur in covered:
                problems.append(f"链在 0x{cur:05X} 处出现回环")
                break
            covered.add(cur)
            chain.append(by_offset[cur]["name"])
        chains.append(chain)
    uncovered = [m["name"] for m in mods if m["offset"] not in covered]
    if uncovered:
        problems.append(f"有模块不在任何链上: {uncovered}")
    result = {
        "modules": len(mods),
        "chain_heads": heads,
        "chains": chains,
        "uncovered_modules": uncovered,
        "problems": problems,
        "ok": not problems,
        "sha256": hashlib.sha256(image).hexdigest(),
    }
    if verbose:
        print(f"[*] 模块数: {len(mods)}，链首: {heads}")
        print(f"[*] 链覆盖 {len(covered)}/{len(mods)} 个模块，共 {len(chains)} 条链")
        if uncovered:
            print(f"[!] 不在任何链上: {uncovered}")
        if problems:
            for p in problems:
                print(f"[-] {p}")
        else:
            print("[+] 链与模块解压全部正常")
    return result


def replace_module(image: bytes, name: str, new_plain: bytes, out_path: Path | None,
                   at: int | None = None) -> tuple[bytes, dict]:
    mods = enumerate_bcp_modules(image)
    old = next((m for m in mods if name in (m.get("unique_name"), m["name"], m["offset_hex"])), None)
    if old is None:
        raise SystemExit(
            f"未找到模块 {name}；可用: {', '.join(m['unique_name'] for m in mods)}")
    need = MODULE_HEADER_LEN + len(new_plain)
    runs = free_runs(image, mods)
    if at is not None:
        target = at
        contained = any(s <= target and target + need <= s + ln for s, ln in runs)
        if not contained:
            raise SystemExit(f"指定位置 0x{at:05X} 放不下 {need} B（需要 {need} B 的连续 0xFF 空闲区）")
    else:
        target = next((s for s, ln in runs if ln >= need), None)
        if target is None:
            raise SystemExit(
                f"没有足够大的自由区：需要 {need} B，最大空闲 {runs[0][1] if runs else 0} B @ "
                f"0x{runs[0][0]:05X}" if runs else "没有自由区"
            )
    succ = [m for m in mods if int(m["prev_module"], 16) == old["offset"]]
    new_image = bytearray(image)

    # 1) 新模块（未压缩）搬到自由区
    header = build_header(old, int(old["prev_module"], 16), len(new_plain))
    new_image[target:target + MODULE_HEADER_LEN] = header
    new_image[target + MODULE_HEADER_LEN:target + need] = new_plain
    fill_from = target + need
    fill_to = target + need
    for s, ln in runs:
        if s <= target < s + ln:
            fill_to = s + ln
            break
    if fill_to > fill_from:
        new_image[fill_from:fill_to] = b"\xff" * (fill_to - fill_from)

    # 2) 旧位置抹掉签名并填 0xFF
    old_start = old["offset"]
    old_end = old_start + MODULE_HEADER_LEN + old["packed_len"]
    new_image[old_start:old_end] = b"\xff" * (old_end - old_start)

    # 3) 后继模块的 previous 指向新位置
    for m in succ:
        field = m["offset"]
        struct.pack_into("<I", new_image, field, (target - SIZE_MASK_BASE) & 0xFFFFFFFF)

    meta = {
        "module": name,
        "old_offset": hex(old_start),
        "old_packed_len": old["packed_len"],
        "new_offset": hex(target),
        "new_len": need,
        "new_sha256": hashlib.sha256(new_plain).hexdigest(),
        "successors_updated": [m["name"] for m in succ],
        "patchable_in_place": False,
    }
    if out_path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(new_image)
    return bytes(new_image), meta


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__)
        return 1
    cmd = argv[1]
    image = Path(argv[2]).read_bytes()
    mods = enumerate_bcp_modules(image)

    if cmd == "list":
        for m in mods:
            print(f"{m['unique_name']:22s} @ {m['offset_hex']} prev {m['prev_module']} "
                  f"{m['type_name']:12s} {m['compression']:5s} "
                  f"{m['packed_len']:6d} -> {m['expanded_len']:6d} B")
        print(f"[*] 共 {len(mods)} 个模块")
        return 0

    if cmd == "free":
        for start, length in free_runs(image, mods):
            if length >= 64:
                print(f"0x{start:05X}  {length:7d} B  0x{length:05X}")
        return 0

    if cmd == "verify":
        return 0 if verify(image)["ok"] else 2

    if cmd == "extract":
        if len(argv) < 5:
            print("用法: module_tool.py extract <image> <module> <out.bin>")
            return 1
        mod = next((m for m in mods if m["name"] == argv[3]), None)
        if mod is None:
            print(f"未找到模块 {argv[3]}")
            return 1
        Path(argv[4]).write_bytes(plaintext_of(image, mod))
        print(f"[+] {argv[3]} -> {argv[4]} ({mod['expanded_len']} B)")
        return 0

    if cmd == "replace":
        if len(argv) < 5:
            print("用法: module_tool.py replace <image> <module> <new_plain.bin> [-o out.rom] [--at 0x2000]")
            return 1
        out = Path(argv[argv.index("-o") + 1]) if "-o" in argv else None
        at = int(argv[argv.index("--at") + 1], 0) if "--at" in argv else None
        new_plain = Path(argv[4]).read_bytes()
        new_image, meta = replace_module(image, argv[3], new_plain, out, at)
        for k, v in meta.items():
            print(f"[*] {k}: {v}")
        print("[*] 重建后自检：")
        ok = verify(new_image)
        print(f"[+] 写出: {out}" if out else "[*] 未指定 -o，未落盘")
        return 0 if ok["ok"] else 2

    print(__doc__)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
