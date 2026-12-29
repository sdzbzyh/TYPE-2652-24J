#!/usr/bin/env python3
"""ThinkPad A30 (1EET73WW) PhoenixBIOS 4.0 R6 固件清洗 / BCP 解析 / 反汇编审计脚本。

针对仓库内实测文件定制（已用 IBM-1EET73WW(1.19).rom 与 $0182000.FL1 验证）：

- ``IBM-1EET73WW(1.19).rom``：恰好 512 KB（0x80000），无需剥离头部。
  复位向量在 0x7FFF0 处为 ``E9 99 E0``（JMP rel16），0x7FFF8 处为
  ``EA F9 E0 00 F0``（JMP far F000:E0F9），**不是** 0x7FFF0 处的 0xEA。
- ``$0182000.FL1``：439,400 B，``BCPVPD`` 封装。压缩流起点是 **0x52**，
  解压后 526,726 B（不是"末尾 512 KB"）。解压由 ``scripts/bcpvpd.py`` 完成，
  解出的前 0x80000 B 即 BIOS 镜像（与官方 .rom 仅在 NAPI 头部 8 KB 有差异）。
- 真实 Option ROM 在 0x4EC05（非 512 对齐），必须逐字节扫描 55 AA，
  按 512 步进会漏检。SSDT 有两张 51 字节表（TP-SSDT1/2），
  其内部还包含 "SSDT" 字符串，需按表长+校验和去重。
- 35 个 BCP 模块（BIOSCODE/SETUP/ACPI/OPROM/STRINGS…）以 LHA ``-lh5-``
  压缩（模块头 Compression=5），由 ``scripts/lh5.py`` 纯 Python 解压；
  1802/01C9 之类的明文只存在于解压后的模块里。

用法：
    python3 scripts/bios_analyzer.py <输入固件路径> <输出目录>
    python3 scripts/bios_analyzer.py "IBM-1EET73WW(1.19).rom" output/python_extracted
    python3 scripts/bios_analyzer.py '$0182000.FL1' output/fl1_extracted

依赖：Python 3.8+，可选 capstone（pip install capstone）。
"""

from __future__ import annotations

import hashlib
import json
import re
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bcpvpd import unpack_fl1  # noqa: E402
from lh5 import lh5_decode  # noqa: E402

try:
    from capstone import CS_ARCH_X86, CS_MODE_16, Cs

    HAS_CAPSTONE = True
except ImportError:
    HAS_CAPSTONE = False

TARGET_SIZE = 524288  # 512 KB (4 Mbit FWH)

# 用户提供的 BCP 标签 + 实测 ROM 中额外出现的标签（BCPSEGMENT 表及后续区域）
BCP_TAGS = [
    b"BCPVPD", b"BCPSEGME", b"BCPQKB", b"BCPSYS", b"BCPOST",
    b"BCPFDD", b"BCPMCF", b"BCPMSF", b"BCPP6", b"BCPMCD",
    b"BCPHDD", b"BCPHDF", b"BCPNVS", b"BCPCI", b"BCPWFM",
    b"BCPVLG", b"BCPMB3", b"BCPUSB", b"BCPACP", b"BCPKBF",
    b"BCPMOU", b"BCPND", b"BCPSEC", b"BCPBMP", b"BCPDMI",
    b"BCPCMP", b"BCPNV", b"BCPCPU", b"BCPCHP", b"BCPPNP",
    # 实测补充（tools/phoenix_tool.py 与 ROM 0x6F2E0 表）：
    b"BCPFCP", b"BCPMCT", b"BCPMNT", b"BCPMST", b"BCPSMP",
    b"BCPQBT", b"BCPSEGMENT",
]

KEYWORDS = [
    b"1802", b"Unauthorized", b"01C9", b"1EET73WW", b"MOBILITY RADEON",
    b"ThinkPad", b"ATI Technologies", b"BK5.0.0", b"TP-SSDT",
    b"PCIR", b"UNDI", b"PXE",
]

ACPI_TABLE_SIGS = [b"RSDT", b"FACP", b"DSDT", b"SSDT", b"FADT", b"MADT", b"HPET"]


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def checksum8(data: bytes) -> int:
    return sum(data) & 0xFF


def parse_fl1_header(data: bytes) -> dict:
    """解析 IBM BCPVPD (.FL1) 头部。实测布局（$0182000.FL1）：

    0x00  "BCPVPD" (6)
    0x06  00 00
    0x08  u16le header_size_field = 0x0022（实测值，非载荷偏移）
    0x0A  82（实测字节，含义未公开）
    0x0B  version "1.19   " (7)
    0x12  date "10/16/06" (8)
    0x1A  time "00:00:00" (8)
    0x22  0xAA 分隔符
    0x23  "UVPD0RESERVE1EET73WW " (18)
    0x52  0xFF 填充
    0x53  LZINT 压缩载荷起点（NAPI 特征）
    """
    info: dict = {
        "magic": data[:6].decode("ascii", errors="replace"),
        "size_bytes": len(data),
        "sha256": sha256_hex(data),
    }
    if len(data) >= 0x53 and data[:6] == b"BCPVPD":
        info["header_size_field_u16le"] = struct.unpack_from("<H", data, 8)[0]
        info["version_raw"] = data[11:18].decode("ascii", errors="replace").strip()
        info["date_raw"] = data[18:26].decode("ascii", errors="replace").strip()
        info["time_raw"] = data[26:34].decode("ascii", errors="replace").strip()
        info["separator_byte"] = f"0x{data[34]:02X}"
        uvpd = data[35:53].split(b"\x00", 1)[0]
        info["uvpd_string"] = uvpd.decode("ascii", errors="replace")
        info["payload_offset"] = hex(0x52)
        info["payload_size_bytes"] = len(data) - 0x52
        info["payload_head_hex"] = data[0x52:0x62].hex(" ")
        info["note"] = (
            "0x52 起为 Phoenix LZSS 压缩流；用 scripts/bcpvpd.py 解压得到完整镜像，"
            "不能按 512 KB 截取。"
        )
    return info


def clean_firmware(input_path: Path, output_rom: Path | None) -> tuple[bytes, dict]:
    """清洗固件。

    - 512 KB ROM：直接使用。
    - BCPVPD (.FL1)：调用 bcpvpd 解压，取解压镜像的前 512 KB 作为 BIOS 镜像。
    - 其它 >512 KB 文件：保守地截取末尾 512 KB（并标注为猜测）。
    """
    data = input_path.read_bytes()
    print(f"[*] 原始文件大小: {len(data)} bytes (SHA256: {sha256_hex(data)})")
    meta: dict = {"source_file": str(input_path), "source_size": len(data)}

    if data[:6] == b"BCPVPD":
        meta["format"] = "BCPVPD (.FL1)"
        meta["fl1_header"] = parse_fl1_header(data)
        print(f"[+] BCPVPD 头部: 版本 {meta['fl1_header'].get('version_raw')} "
              f"日期 {meta['fl1_header'].get('date_raw')} "
              f"UVPD {meta['fl1_header'].get('uvpd_string')}")
        image, pack_meta = unpack_fl1(data)
        meta["bcpvpd_unpack"] = pack_meta
        print(f"[+] 解压完成: {len(image)} bytes (SHA256 {pack_meta['image_sha256'][:16]}…)")
        if len(image) >= TARGET_SIZE:
            rom_data = image[:TARGET_SIZE]
            meta["fl1_trailing_bytes"] = len(image) - TARGET_SIZE
            print(f"[+] 取解压镜像前 512 KB 作为 BIOS 镜像"
                  f"（尾部另有 {len(image) - TARGET_SIZE} B 附加数据表）")
        else:
            rom_data = data
            print("[!] 解压结果不足 512 KB，回退为对原始 FL1 做结构扫描。")
            meta["format"] = "BCPVPD (.FL1, 解压异常)"
            return rom_data, meta
    elif len(data) == TARGET_SIZE:
        rom_data = data
        print("[+] 文件已是标准 512KB 镜像，无需剥离头部。")
    elif len(data) > TARGET_SIZE:
        rom_data = data[-TARGET_SIZE:]
        print(f"[+] 文件大于 512KB（非 BCPVPD），按末尾 {TARGET_SIZE} B 提取（猜测行为，请核对）。")
    else:
        raise ValueError(
            f"文件过小 ({len(data)} bytes)，不足 512KB，且非 BCPVPD 封装，"
            "可能文件已损坏或被截断！"
        )

    meta["format"] = "512KB ROM"
    # 验证末尾 x86 复位向量。实测 1EET73WW：0x7FFF0=E9 99 E0（JMP rel16），
    # 0x7FFF8=EA F9 E0 00 F0（JMP far F000:E0F9）。旧脚本只认 0x7FFF0 的 0xEA 会误报。
    reset_vec = rom_data[0x7FFF0:0x7FFF5]
    far_vec = rom_data[0x7FFF8:0x7FFFD]
    print(f"[*] x86 Reset Vector (0xFFFF0): {reset_vec.hex(' ').upper()}")
    print(f"[*] x86 Far JMP (0xFFFF8): {far_vec.hex(' ').upper()}")
    meta["reset_vector_hex"] = reset_vec.hex(" ").upper()
    meta["far_jmp_hex"] = far_vec.hex(" ").upper()
    if reset_vec[0] == 0xE9 and far_vec[0] == 0xEA:
        print("[+] 复位向量正常：E9 (JMP rel16) + EA (JMP far)，与 1EET73WW 实测一致。")
        meta["reset_vector_ok"] = True
    elif reset_vec[0] == 0xEA:
        print("[+] 复位向量正常：0x7FFF0 处为 0xEA 远跳转。")
        meta["reset_vector_ok"] = True
    else:
        print("[!] 警告: 未检测到标准复位向量（E9/EA），请确认镜像字节序或完整性。")
        meta["reset_vector_ok"] = False

    if output_rom is not None:
        output_rom.write_bytes(rom_data)
        meta["clean_rom"] = str(output_rom)
    return rom_data, meta


MODULE_TYPE_NAMES = {
    "A": "acpi", "B": "bioscode", "C": "update", "D": "display", "E": "setup",
    "F": "font", "G": "decompcode", "H": "tcpa_H", "I": "bootblock", "J": "SmartCardPAS",
    "K": "tcpa_K", "L": "logo", "M": "miser", "N": "rompilotload", "O": "network",
    "P": "rompilotinit", "Q": "tcpa_Q", "R": "oprom", "S": "strings", "T": "template",
    "U": "user", "W": "wav", "X": "romexec", "$": "biosentry",
}

MODULE_SIG = b"\x00\x31\x31"   # Phoenix BCP 模块签名（\0 '1' '1'）
MODULE_HEADER_LEN = 27
COMPRESSION_NONE = 0
COMPRESSION_LH5 = 5


def enumerate_bcp_modules(rom_data: bytes) -> list[dict]:
    """枚举 BCP 模块（Phoenix 4.0 R6 模块链）。

    模块头 27 B（见 docs/BIOS_MOD_GUIDE.md）::

        +0  u32 previous      上一模块偏移（& (size-1)；0 表示链首）
        +4  "\\x00 31 31"      签名
        +7  u8  id            A0/A1… 编号
        +8  u8  type          ASCII 类型字母（B=BIOSCODE …）
        +9  u8  head_len      头部长度（本机全部为 27）
        +10 u8  compression   0=未压缩, 5=LHA -lh5-
        +11 u16 load_offset   +13 u16 load_segment
        +15 u32 expanded_len  +19 u32 packed_len   +23 u32 next_frag

    压缩模块的数据前 4 B 是展开长度，LH5 流从 +4 开始。
    """
    size = len(rom_data)
    mask = size - 1
    mods: list[dict] = []
    pos = 0
    while True:
        sig = rom_data.find(MODULE_SIG, pos)
        if sig == -1:
            break
        pos = sig + 1
        start = sig - 4
        if start < 0 or start + MODULE_HEADER_LEN > size:
            continue
        module_id = rom_data[sig + 3]
        module_type = rom_data[sig + 4]
        head_len = rom_data[sig + 5]
        compression = rom_data[sig + 6]
        load_off, load_seg = struct.unpack_from("<HH", rom_data, sig + 7)
        expanded, packed, next_frag = struct.unpack_from("<III", rom_data, sig + 11)
        if head_len != MODULE_HEADER_LEN:
            continue
        if compression not in (COMPRESSION_NONE, COMPRESSION_LH5):
            continue
        if not (0 < expanded <= TARGET_SIZE) or not (0 < packed <= TARGET_SIZE):
            continue
        if start + head_len + packed > size:
            continue
        prev = struct.unpack_from("<I", rom_data, start)[0]
        if prev not in (0, prev & mask) and (prev & mask) > size:
            continue
        type_char = chr(module_type) if 32 <= module_type < 127 else f"{module_type:02X}"
        mods.append({
            "name": f"{MODULE_TYPE_NAMES.get(type_char, 'type' + type_char)}{module_id}.ROM",
            "offset": start,
            "offset_hex": hex(start),
            "prev_module": hex(prev & mask),
            "id": module_id,
            "type_char": type_char,
            "type_name": MODULE_TYPE_NAMES.get(type_char, "unknown"),
            "compression": "LH5" if compression == COMPRESSION_LH5 else "none",
            "compression_id": compression,
            "expanded_len": expanded,
            "packed_len": packed,
            "next_frag": hex(next_frag),
            "load_offset": hex(load_off),
            "load_segment": hex(load_seg),
        })
    mods.sort(key=lambda m: m["offset"])
    # 名字会重复（例如两个 bioscode0：0x6FFF5 与 0x7CE95），补一个唯一定位名
    counts: dict[str, int] = {}
    for m in mods:
        counts[m["name"]] = counts.get(m["name"], 0) + 1
    for m in mods:
        m["unique_name"] = m["name"] if counts[m["name"]] == 1 else f"{m['name']}@{m['offset_hex']}"
    return mods


def extract_bcp_modules(rom_data: bytes, mods: list[dict], out_dir: Path) -> list[dict]:
    """把每个 BCP 模块解压写出（LH5 → 明文），并回填校验信息。"""
    mod_dir = out_dir / "modules"
    mod_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict] = []
    for mod in mods:
        entry = dict(mod)
        data_off = mod["offset"] + MODULE_HEADER_LEN
        blob = rom_data[data_off:data_off + mod["packed_len"]]
        plain: bytes | None = None
        note = ""
        if mod["compression_id"] == COMPRESSION_LH5:
            if len(blob) < 4:
                note = "数据过短，无法解压"
            else:
                declared = struct.unpack_from("<I", blob, 0)[0]
                entry["declared_expanded_len"] = declared
                try:
                    plain = lh5_decode(blob[4:], mod["expanded_len"])
                    if len(plain) != mod["expanded_len"]:
                        note = f"解压不完整 ({len(plain)}/{mod['expanded_len']} B)"
                except Exception as exc:  # noqa: BLE001 - 报告到 JSON 更实用
                    note = f"LH5 解压失败: {exc}"
        else:
            plain = blob
        if plain:
            (mod_dir / mod["name"]).write_bytes(plain)
            entry["file"] = str(mod_dir / mod["name"])
            entry["written_len"] = len(plain)
            entry["sha256"] = hashlib.sha256(plain).hexdigest()
        if note:
            entry["note"] = note
        results.append(entry)
    print(f"[+] 已解压 {sum(1 for r in results if r.get('file'))}/{len(results)} 个 BCP 模块 → {mod_dir}")
    return results


def scan_bcp_headers(rom_data: bytes) -> list[dict]:
    """扫描所有 IBM/Phoenix BCP 控制块（显式标签 + 正则兜底）。"""
    found: list[dict] = []
    seen: set[tuple[str, int]] = set()
    for tag in BCP_TAGS:
        pos = 0
        while True:
            idx = rom_data.find(tag, pos)
            if idx == -1:
                break
            key = (tag.decode("ascii"), idx)
            if key not in seen:
                seen.add(key)
                found.append({"tag": tag.decode("ascii"), "offset": hex(idx), "decimal": idx})
            pos = idx + 1
    # 正则兜底：捕获列表之外的 BCP*（如 BCPSEGMENTB）
    for m in re.finditer(rb"BCP[A-Z0-9]{2,8}", rom_data):
        key = (m.group(0).decode("ascii"), m.start())
        if key not in seen:
            seen.add(key)
            found.append({"tag": key[0], "offset": hex(key[1]), "decimal": key[1]})
    found.sort(key=lambda x: x["decimal"])
    return found


def verify_option_rom(chunk: bytes) -> dict:
    """校验 PCI Option ROM：55 AA 签名、PCIR 指针、8-bit 校验和。"""
    info: dict = {"size_blocks": chunk[2] if len(chunk) > 2 else None}
    if len(chunk) < 0x1C:
        info["valid"] = False
        info["reason"] = "chunk too small"
        return info
    info["checksum8"] = checksum8(chunk)
    info["checksum_ok"] = info["checksum8"] == 0
    pcir_ptr = struct.unpack_from("<H", chunk, 0x18)[0]
    info["pcir_pointer"] = hex(pcir_ptr)
    if 0x1C <= pcir_ptr < len(chunk) and chunk[pcir_ptr:pcir_ptr + 4] == b"PCIR":
        info["pcir_ok"] = True
        info["pcir_vendor"] = f"0x{struct.unpack_from('<H', chunk, pcir_ptr + 4)[0]:04X}"
        info["pcir_device"] = f"0x{struct.unpack_from('<H', chunk, pcir_ptr + 6)[0]:04X}"
    else:
        info["pcir_ok"] = False
    info["valid"] = bool(info["checksum_ok"] and info["pcir_ok"])
    return info


def extract_embedded_roms_and_tables(rom_data: bytes, out_dir: Path) -> list[dict]:
    """提取未压缩的 Option ROM (55 AA) 与 ACPI 表。

    注意：必须逐字节扫描 55 AA。真实 ATI VBIOS 在 0x4EC05，
    不是 512 对齐的，按 512 步进会漏检（旧脚本的 bug）。
    """
    extracted: list[dict] = []

    # 1. 扫描 PCI Option ROM（逐字节 find 55 AA，再严格校验过滤误报）
    pos = 0
    oprom_count = 0
    rejected = 0
    while True:
        idx = rom_data.find(b"\x55\xaa", pos)
        if idx == -1:
            break
        pos = idx + 1
        if idx + 3 > len(rom_data):
            continue
        size_blocks = rom_data[idx + 2]
        rom_len = size_blocks * 512
        if not (512 <= rom_len <= 131072 and idx + rom_len <= len(rom_data)):
            rejected += 1
            continue
        chunk = rom_data[idx:idx + rom_len]
        v = verify_option_rom(chunk)
        # 只接受校验和+PCIR 都通过的真 Option ROM（实测 25 个 55AA 命中仅 1 个真 ROM）
        if not v.get("valid"):
            rejected += 1
            continue
        fname = f"OPROM_{oprom_count:02d}_at_{idx:05X}.bin"
        (out_dir / fname).write_bytes(chunk)
        extracted.append({
            "type": "OptionROM",
            "file": fname,
            "offset": hex(idx),
            "size": rom_len,
            "checksum8": v["checksum8"],
            "pcir_pointer": v["pcir_pointer"],
            "pcir_vendor": v.get("pcir_vendor"),
            "pcir_device": v.get("pcir_device"),
        })
        oprom_count += 1
        pos = idx + rom_len  # 跳过已提取 ROM，避免内部重复命中
    if rejected:
        print(f"[*] Option ROM 扫描：跳过 {rejected} 个 55AA 误报（校验和/PCIR 未通过）。")

    # 2. 扫描 ACPI 表。RSD PTR 不是普通表（无 +4 长度字段），单独记录。
    rsdp_off = rom_data.find(b"RSD PTR ")
    if rsdp_off != -1:
        rsdp = rom_data[rsdp_off:rsdp_off + 36]
        extracted.append({
            "type": "RSD_PTR",
            "file": None,
            "offset": hex(rsdp_off),
            "size": 36,
            "oem_id": rsdp[9:15].decode("ascii", errors="replace").strip() if len(rsdp) >= 15 else None,
            "revision": rsdp[15] if len(rsdp) > 15 else None,
            "checksum8_first20": checksum8(rsdp[:20]) if len(rsdp) >= 20 else None,
            "note": "RSD PTR 为搜索指针，不单独落盘；模板校验和非 0 属正常（由 BIOS 运行时填充）。",
        })

    claimed: list[tuple[int, int]] = []  # 已提取表区间，用于跳过表内嵌套的同名字符串
    for acpi_sig in ACPI_TABLE_SIGS:
        p = 0
        while True:
            idx = rom_data.find(acpi_sig, p)
            if idx == -1:
                break
            p = idx + 1
            if any(s <= idx < e for s, e in claimed):
                continue  # 表内 AML 代码含同名字符串（如 SSDT 表内 0x71FDD），跳过
            if idx + 36 > len(rom_data):
                continue
            tbl_len = struct.unpack_from("<I", rom_data, idx + 4)[0]
            if not (36 <= tbl_len <= 65536 and idx + tbl_len <= len(rom_data)):
                continue
            table = rom_data[idx:idx + tbl_len]
            if checksum8(table) != 0:
                continue  # 非法表头/误报
            oem = table[10:16].decode("ascii", errors="replace").strip()
            tbl_id = table[16:24].decode("ascii", errors="replace").strip()
            fname = f"ACPI_{acpi_sig.decode().strip()}_{tbl_id or 'UNK'}_at_{idx:05X}.aml"
            (out_dir / fname).write_bytes(table)
            extracted.append({
                "type": "ACPI",
                "file": fname,
                "offset": hex(idx),
                "size": tbl_len,
                "oem_id": oem,
                "table_id": tbl_id,
                "checksum8": 0,
            })
            claimed.append((idx, idx + tbl_len))
            p = idx + tbl_len
    return extracted


def _scan_keywords(blob: bytes, keywords: list[bytes], context: int = 48) -> dict[str, list[dict]]:
    hits: dict[str, list[dict]] = {}
    for kw in keywords:
        pos = 0
        kw_hits: list[dict] = []
        while True:
            idx = blob.find(kw, pos)
            if idx == -1:
                break
            snippet = blob[max(0, idx - 16):min(len(blob), idx + context)]
            kw_hits.append({
                "offset": hex(idx),
                "decimal": idx,
                "preview": snippet.decode("latin1", errors="replace"),
            })
            pos = idx + 1
        if kw_hits:
            hits[kw.decode()] = kw_hits
    return hits


def _plausibility(asm: list[str]) -> str:
    junk = ("outsb", "insb", "daa", "das", "aaa", "aas", "arpl", "bound", "invalid")
    text = " ".join(asm)
    if any(j in text for j in junk):
        return "low"
    if len(asm) < 4:
        return "low"
    return "high"


def scan_int13(blob: bytes, limit: int = 10) -> list[dict]:
    """扫描 INT 13h（CD 13）调用点，并标注反汇编可信度。

    压缩区里随机出现的 CD 13 也会被命中（本 ROM 8 处命中里约一半是噪声），
    因此给出 high/low 可信度，而不是假装全部有效。
    """
    samples: list[dict] = []
    if not HAS_CAPSTONE:
        return samples
    md = Cs(CS_ARCH_X86, CS_MODE_16)
    pos = 0
    while len(samples) < limit:
        idx = blob.find(b"\xCD\x13", pos)
        if idx == -1:
            break
        start = max(0, idx - 12)
        asm = [
            f"0x{insn.address:05X}: {insn.mnemonic} {insn.op_str}"
            for insn in md.disasm(blob[start:idx + 10], start)
        ]
        samples.append({
            "offset": hex(idx),
            "plausibility": _plausibility(asm),
            "disasm": asm,
        })
        pos = idx + 2
    samples.sort(key=lambda s: s["plausibility"] != "high")
    return samples


def scan_int13_features(blob: bytes) -> dict:
    """统计 INT 13h 功能号（AH）分布，用于判断硬盘寻址能力。

    说明：本 ROM 的 INT 13h 实现多数在 LH5 压缩模块内，未解压前的统计
    只能代表未压缩区，因此这里同时报告样本量，避免过度解读。
    """
    import collections

    ah_hist: collections.Counter = collections.Counter()
    total = 0
    for idx in range(len(blob) - 1):
        if blob[idx] == 0xCD and blob[idx + 1] == 0x13:
            total += 1
            ah = None
            for back in range(1, 9):
                if blob[idx - back] == 0xB4:
                    ah = blob[idx - back + 1]
                    break
            ah_hist[ah] += 1
    named = {
        0x00: "reset disk", 0x01: "last status", 0x02: "read sectors (CHS)",
        0x03: "write sectors (CHS)", 0x08: "get drive params",
        0x15: "get disk type", 0x41: "check extensions (EDD)",
        0x42: "extended read (LBA)", 0x43: "extended write (LBA)",
        0x48: "get extended params (EDD 3.0)",
    }
    return {
        "int13_total_sites": total,
        "ah_histogram": {
            (None if k is None else f"0x{k:02X}"): v for k, v in sorted(
                ah_hist.items(), key=lambda kv: -kv[1])
        },
        "ah_meaning": {f"0x{k:02X}": v for k, v in named.items()},
        "note": "AH 仅能从紧邻的 `B4 xx`(mov ah,imm8) 推断；未解压区域的统计不完整。",
    }


def scan_strings_and_disasm(rom_data: bytes, modules: list[dict] | None = None) -> dict:
    """扫描关键字符串、INT 13h 特征；若给了模块列表，也对解压后的模块扫描。"""
    hits = _scan_keywords(rom_data, KEYWORDS)
    module_hits: dict[str, dict] = {}
    for mod in modules or []:
        path = mod.get("file")
        if not path:
            continue
        plain = Path(path).read_bytes()
        mh = _scan_keywords(plain, KEYWORDS)
        if mh:
            module_hits[mod["name"]] = mh

    int13_samples = scan_int13(rom_data)
    if not HAS_CAPSTONE:
        print("[!] 未安装 capstone，跳过 INT 13h 反汇编（pip install capstone）。")

    return {
        "keyword_hits": hits,
        "module_keyword_hits": module_hits,
        "int13_disasm_samples": int13_samples,
        "int13_features": scan_int13_features(rom_data),
        "note": (
            "原始 ROM 的未压缩区中 1802/01C9/Unauthorized 均为 0 命中——"
            "这些明文只存在于 LH5 压缩的 BCP 模块里，见 module_keyword_hits"
            "与 scripts/find_1802.py。"
        ),
    }


def main() -> int:
    if len(sys.argv) < 3:
        print("用法: python3 bios_analyzer.py <输入固件路径> <输出目录>")
        print("示例: python3 bios_analyzer.py 'IBM-1EET73WW(1.19).rom' output/python_extracted")
        return 1

    in_file = Path(sys.argv[1])
    out_dir = Path(sys.argv[2])
    if not in_file.is_file():
        print(f"[-] 输入文件不存在: {in_file}")
        return 1
    out_dir.mkdir(parents=True, exist_ok=True)

    is_fl1 = in_file.read_bytes()[:6] == b"BCPVPD"
    clean_rom_path = out_dir / "A30_512KB_CLEAN.rom"
    rom_data, meta = clean_firmware(in_file, clean_rom_path)

    bcp_list = scan_bcp_headers(rom_data)
    modules = extract_bcp_modules(rom_data, enumerate_bcp_modules(rom_data), out_dir)
    extracted_files = extract_embedded_roms_and_tables(rom_data, out_dir)
    audit_data = scan_strings_and_disasm(rom_data, modules)

    report = {
        "source_file": str(in_file),
        "source_sha256": sha256_hex(in_file.read_bytes()),
        "clean_meta": meta,
        "bcp_structures": bcp_list,
        "bcp_modules": modules,
        "extracted_uncompressed_modules": extracted_files,
        "audit_findings": audit_data,
        "capstone_available": HAS_CAPSTONE,
    }

    report_path = out_dir / "agent_bios_report.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[+] 分析完成！报告已生成至: {report_path}")
    print(f"[+] 共提取 {len(extracted_files)} 个未压缩独立模块 (Option ROM / ACPI / RSD PTR)，"
          f"{sum(1 for m in modules if m.get('file'))} 个 BCP 模块。")

    # 人类可读摘要（供 GitHub Actions Step Summary 直接引用）
    summary_path = out_dir / "summary.txt"
    lines = [
        f"Source: {in_file} ({in_file.stat().st_size} B)",
        f"Format: {meta.get('format')}",
        f"BCP structures: {len(bcp_list)}",
        f"BCP modules: {len(modules)} (LH5 {sum(1 for m in modules if m['compression'] == 'LH5')}, "
        f"raw {sum(1 for m in modules if m['compression'] == 'none')})",
        f"Extracted modules: {len(extracted_files)}",
    ]
    for m in extracted_files:
        lines.append(f"  - {m['type']} {m.get('file') or '(pointer)'} @ {m['offset']} ({m['size']} B)")
    for m in modules:
        lines.append(f"  - module {m['name']:14s} @ {m['offset_hex']} "
                     f"{m['type_name']:12s} {m['compression']:5s} "
                     f"{m['packed_len']:6d} -> {m['expanded_len']:6d} B")
    for kw, lst in audit_data["keyword_hits"].items():
        lines.append(f"  keyword {kw!r}: {len(lst)} hit(s), first @ {lst[0]['offset']}")
    for name, hits in audit_data.get("module_keyword_hits", {}).items():
        for kw, lst in hits.items():
            lines.append(f"  module {name}: {kw!r} x{len(lst)} first @ {lst[0]['offset']}")
    summary_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[+] 摘要已生成至: {summary_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
