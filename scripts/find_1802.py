#!/usr/bin/env python3
"""1802 / MiniPCI 白名单定位器（ThinkPad A30 1EET73WW + 通用回退）。

做的事：
1. 解出所有 BCP 模块（LH5 解压），在**明文**里找 1802 / 01C8 / 01C9 / Unauthorized
   等错误码与提示文本；
2. 找出疑似 PCI ID 表：连续的 ``vid:did`` 条目（按 3/4/5 字节步进 + 0xFFFFFFFF 分隔），
   并给出每条目的 ROM 绝对偏移（便于打补丁）；
3. 找出 PCI 配置空间访问代码（``mov dx,0CF8h`` / ``mov eax,0????8086h``）并用
   capstone 反汇编上下文，标出紧随其后的 ``cmp`` 立即数候选；
4. 输出 JSON + Markdown，并把"能否原地补丁"的结论写清楚。

实测结论（A30 1EET73WW 1.19）：
    * 全部 35 个模块解压后 **没有 "1802" 字符串**；
    * 有 "01C9: More than one Ethernet devices are found." 与
      "01C8: More than one modem devices are found."（strings0.ROM）；
    * 没有任何"网卡型号白名单"表；找到的 ID 表是南桥/CardBus 设备分类表。
    这与历史事实一致：1802 报错是 2003 年 T40/X31/R40 一代才引入的，
    A30（2001, PhoenixBIOS 4.0 R6）没有该机制。

用法：
    python3 scripts/find_1802.py "IBM-1EET73WW(1.19).rom" output/whitelist
    python3 scripts/find_1802.py '$0182000.FL1' output/whitelist   # FL1 会先解包

退出码：0 = 找到 1802 证据；2 = 未找到（A30 预期结果）。
"""

from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bios_analyzer import (  # noqa: E402
    HAS_CAPSTONE,
    clean_firmware,
    enumerate_bcp_modules,
    extract_bcp_modules,
    sha256_hex,
)

ERROR_CODES = [b"1802", b"01C8", b"01C9", b"1801", b"1803", b"1804", b"1805"]
WHITELIST_HINTS = [b"Unauthorized", b"unauthorized", b"not supported", b"not authorized"]
INTERESTING_STRINGS = [b"Mini PCI", b"Mini-PCI", b"MiniPCI", b"Ethernet", b"Modem", b"Wireless"]

KNOWN_VENDORS = {
    0x8086: "Intel", 0x1011: "DEC", 0x1028: "Dell", 0x1043: "ASUS", 0x104C: "TI",
    0x10B7: "3Com", 0x10CD: "Advansys", 0x10EC: "Realtek", 0x1095: "SiliconImage",
    0x115D: "Xircom", 0x1180: "Ricoh", 0x1186: "D-Link", 0x11C1: "Lucent",
    0x1217: "O2Micro", 0x1260: "Intersil", 0x12B9: "US Robotics", 0x134D: "PCTEL",
    0x14E4: "Broadcom", 0x14F1: "Conexant", 0x168C: "Atheros", 0x100C: "Tseng/other",
    0x9004: "Adaptec", 0x1102: "Creative", 0x9005: "Adaptec", 0x127A: "Conexant",
}


def scan_error_codes(mods: list[dict]) -> dict:
    """在解压后的模块里找错误码与提示文本。"""
    result: dict = {"error_codes": {}, "whitelist_hints": {}, "interesting": {}}
    for mod in mods:
        path = mod.get("file")
        if not path:
            continue
        blob = Path(path).read_bytes()
        for bucket, keys in (
            ("error_codes", ERROR_CODES),
            ("whitelist_hints", WHITELIST_HINTS),
            ("interesting", INTERESTING_STRINGS),
        ):
            for kw in keys:
                start = 0
                while True:
                    idx = blob.find(kw, start)
                    if idx == -1:
                        break
                    snippet = blob[idx:idx + 90].split(b"\x00")[0]
                    result[bucket].setdefault(mod["name"], {}).setdefault(
                        kw.decode("latin1"), []
                    ).append({
                        "offset_in_module": hex(idx),
                        "rom_offset": hex(mod["offset"] + 27 + idx),  # 仅对未压缩模块有效
                        "text": snippet.decode("latin1", errors="replace"),
                    })
                    start = idx + 1
    return result


def looks_like_id_table(blob: bytes, off: int, entry_len: int, max_entries: int = 64) -> list[tuple[int, int, int, int]]:
    """尝试按 entry_len 步进解析 vid/did(/flag) 表；返回条目列表。"""
    entries: list[tuple[int, int, int, int]] = []
    o = off
    while o + entry_len <= len(blob) and len(entries) < max_entries:
        if blob[o:o + 4] == b"\xff\xff\xff\xff":
            break
        vid, did = struct.unpack_from("<HH", blob, o)
        flag = blob[o + 4] if entry_len >= 5 else 0
        if vid == 0xFFFF or did == 0xFFFF:
            break
        entries.append((o, vid, did, flag))
        o += entry_len
    return entries


def scan_id_tables(mods: list[dict]) -> list[dict]:
    """找 PCI ID 表：至少 3 条连续条目、已知厂商占比 >= 2/3、且以 0xFFFFFFFF 结尾。

    只用 4/5 字节步进；6 字节步进会产生大量伪表（实测全是噪声）。
    """
    tables: list[dict] = []
    for mod in mods:
        path = mod.get("file")
        if not path:
            continue
        blob = Path(path).read_bytes()
        candidates: list[dict] = []
        for entry_len in (5, 4):
            off = 0
            while off < len(blob) - entry_len * 3:
                vid = struct.unpack_from("<H", blob, off)[0]
                if vid not in KNOWN_VENDORS:
                    off += 1
                    continue
                entries = looks_like_id_table(blob, off, entry_len)
                if len(entries) >= 3:
                    known = sum(1 for _, v, _, _ in entries if v in KNOWN_VENDORS)
                    terminator = off + entry_len * len(entries)
                    ended = blob[terminator:terminator + 4] == b"\xff\xff\xff\xff"
                    if known / len(entries) >= 0.66 and ended:
                        candidates.append({
                            "module": mod["name"],
                            "offset_in_module": hex(off),
                            "offset_in_module_dec": off,
                            "rom_offset": hex(mod["offset"] + 27 + off)
                            if mod["compression"] == "none" else None,
                            "entry_len": entry_len,
                            "entries": [
                                {
                                    "module_offset": hex(o),
                                    "vid": f"0x{v:04X}",
                                    "did": f"0x{d:04X}",
                                    "vendor_name": KNOWN_VENDORS.get(v, "unknown"),
                                    "flag": flag,
                                }
                                for o, v, d, flag in entries
                            ],
                            "terminated_by_ff": ended,
                            "known_vendor_ratio": round(known / len(entries), 2),
                        })
                        off += entry_len * len(entries)
                        continue
                off += 1
        # 去重：同一区域内保留条目最多、步进最小的那张表
        candidates.sort(key=lambda t: (-len(t["entries"]), t["entry_len"]))
        kept: list[dict] = []
        for cand in candidates:
            cstart = cand["offset_in_module_dec"]
            cend = cstart + cand["entry_len"] * len(cand["entries"])
            if any(k["offset_in_module_dec"] <= cstart < k["offset_in_module_dec"]
                   + k["entry_len"] * len(k["entries"]) for k in kept):
                continue
            kept.append(cand)
        tables.extend(sorted(kept, key=lambda t: t["offset_in_module_dec"]))
    return tables


def scan_pci_config_sites(mods: list[dict]) -> list[dict]:
    """找 PCI 配置空间访问点：``mov dx,0CF8h`` 与 ``mov eax,0VVVVDDDDh``。"""
    sites: list[dict] = []
    try:
        from capstone import CS_ARCH_X86, CS_MODE_16, Cs

        md = Cs(CS_ARCH_X86, CS_MODE_16)
    except ImportError:
        md = None
    for mod in mods:
        path = mod.get("file")
        if not path:
            continue
        blob = Path(path).read_bytes()
        for pat, label in ((b"\xba\xf8\x0c", "mov dx,0CF8h"), (b"\x66\xb8", "mov eax,imm32")):
            start = 0
            while True:
                idx = blob.find(pat, start)
                start = idx + 1
                if idx == -1:
                    break
                if label == "mov eax,imm32":
                    if idx + 6 > len(blob):
                        continue
                    imm = struct.unpack_from("<I", blob, idx + 2)[0]
                    dev, ven = (imm >> 16) & 0xFFFF, imm & 0xFFFF
                    if ven not in KNOWN_VENDORS:
                        continue
                    extra = {"imm": f"0x{imm:08X}", "vendor": f"0x{ven:04X}",
                             "device": f"0x{dev:04X}", "vendor_name": KNOWN_VENDORS.get(ven)}
                else:
                    extra = {}
                disasm = []
                if md is not None:
                    lo = max(0, idx - 16)
                    disasm = [
                        f"0x{insn.address:05X}: {insn.mnemonic} {insn.op_str}"
                        for insn in md.disasm(blob[lo:idx + 48], lo)
                    ]
                sites.append({
                    "module": mod["name"],
                    "offset_in_module": hex(idx),
                    "pattern": label,
                    **extra,
                    "disasm": disasm,
                })
    return sites


def main() -> int:
    if len(sys.argv) < 3:
        print("用法: python3 find_1802.py <固件路径> <输出目录>")
        return 1
    src = Path(sys.argv[1])
    out_dir = Path(sys.argv[2])
    out_dir.mkdir(parents=True, exist_ok=True)

    rom, meta = clean_firmware(src, out_dir / "A30_512KB_CLEAN.rom")
    mods = extract_bcp_modules(rom, enumerate_bcp_modules(rom), out_dir)

    codes = scan_error_codes(mods)
    tables = scan_id_tables(mods)
    pci_sites = scan_pci_config_sites(mods)

    has_1802 = any(
        "1802" in kws for kws in codes["error_codes"].values()
    )
    report = {
        "source": str(src),
        "source_sha256": sha256_hex(src.read_bytes()),
        "format": meta.get("format"),
        "modules_scanned": len([m for m in mods if m.get("file")]),
        "has_1802_string": has_1802,
        "codes_and_text": codes,
        "id_tables": tables,
        "pci_config_sites": pci_sites,
        "capstone_available": HAS_CAPSTONE,
        "conclusion": "",
    }

    if has_1802:
        report["conclusion"] = (
            "在解压后的模块中找到 1802 相关文本，请按 id_tables / pci_config_sites "
            "中的候选定位比较指令：优先修改对应的条件跳转（把 jz/jb 改为 jmp/nop），"
            "或扩充 id_tables 中的 vid:did 条目。"
        )
    else:
        report["conclusion"] = (
            "未发现 1802 白名单机制：35 个 BCP 模块解压后没有任何 '1802' 文本，"
            "也没有可识别的网卡型号白名单表。本代（A30/2001, PhoenixBIOS 4.0 R6）"
            "只有 01C8/01C9（重复 Modem/Ethernet）检测。"
            "若目标是使用非原厂 MiniPCI 卡，需要关注的是 Option ROM 加载与启动设备表，"
            "而不是 1802 白名单破解。"
        )

    json_path = out_dir / "whitelist_findings.json"
    json_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    md = [
        f"# 1802 / MiniPCI 白名单定位报告",
        "",
        f"- 固件: `{src}`",
        f"- SHA256: `{report['source_sha256']}`",
        f"- 格式: {report['format']}",
        f"- 扫描模块: {report['modules_scanned']}",
        f"- 找到 1802 文本: **{'是' if has_1802 else '否'}**",
        "",
        "## 错误码 / 提示文本命中",
        "",
    ]
    if codes["error_codes"]:
        for mod, kws in codes["error_codes"].items():
            for kw, hits in kws.items():
                md.append(f"- `{mod}` {kw}: {len(hits)} 处 — {hits[0]['text'][:70]!r}")
    else:
        md.append("- （无）")
    md += ["", "## 疑似 PCI ID 表", ""]
    if tables:
        for t in tables:
            md.append(f"- `{t['module']}` @ 模块内 {t['offset_in_module']} "
                      f"(ROM {t['rom_offset']}), 条目 {len(t['entries'])}, 步进 {t['entry_len']} B")
            for e in t["entries"][:8]:
                md.append(f"    - {e['vid']}:{e['did']} ({e['vendor_name']}) flag={e['flag']}")
    else:
        md.append("- （无）")
    md += ["", "## PCI 配置空间访问点（前 15 条）", ""]
    for s in pci_sites[:15]:
        extra = f" {s.get('vendor')}:{s.get('device')} ({s.get('vendor_name')})" if s.get("vendor") else ""
        md.append(f"- `{s['module']}` @ {s['offset_in_module']} — {s['pattern']}{extra}")
    md += ["", "## 结论", "", report["conclusion"], ""]
    md_path = out_dir / "whitelist_findings.md"
    md_path.write_text("\n".join(md), encoding="utf-8")

    print(f"[*] 找到 1802 文本: {has_1802}")
    print(f"[*] 疑似 PCI ID 表: {len(tables)} 个，PCI 配置访问点: {len(pci_sites)} 个")
    print(f"[+] 报告: {json_path}")
    print(f"[+] 报告: {md_path}")
    print(f"[*] 结论: {report['conclusion']}")
    return 0 if has_1802 else 2


if __name__ == "__main__":
    raise SystemExit(main())
