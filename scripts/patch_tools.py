#!/usr/bin/env python3
"""固件补丁与校验和工具（ThinkPad A30 / PhoenixBIOS 4.0 R6）。

提供四个子命令：

    inspect <image>                  结构与校验和总览（只读）
    locate  <image> <offset>         把 ROM 绝对偏移映射到 模块/表
    patch   <image> <offset> <hex>   安全原地打补丁（默认拒绝改压缩流）
    fix-oprom <file> / fix-acpi <file>  重算独立 Option ROM / ACPI 文件校验和
    fix-in-image <image> <offset>    在整片 ROM 内就地重算表/ROM 校验和

设计要点（都是实测踩过的坑）：

* **压缩模块不能直接改字节**：BIOSCODE/SETUP/STRINGS 等 27 个模块是 LHA ``-lh5-``
  压缩流，改一个字节就会解压出错。``patch`` 会检测到并拒绝，除非 ``--force``。
  可安全原地修改的是 ``compression == none`` 的模块（如 oprom0 = ATI VBIOS 70656 B、
  romexec0/1、update0、decompcode0、以及两张未压缩的 TP-SSDT ACPI 表）。
* **Option ROM 校验和**：整块字节和 mod 256 必须为 0（ATI VBIOS 的最后一个字节
  就是校验和字节）。``fix-oprom`` 自动修。
* **ACPI 表校验和**：表内所有字节 mod 256 为 0；第 9 字节（offset 9）是校验和。
* **整片 ROM 校验和**：本 ROM 含 IBM 的 ``EXTD``(0x691C0) 与 ``CKSM``(0x691D4)
  锚点，但实测 32 位全片累加、CRC32、前缀累加都不匹配已存值——说明校验覆盖范围
  排除了 ESCD/DMI/NVRAM 等运行时区，算法未公开。本工具**不猜测**该算法：
  只报告锚点位置，并提示用 phnxcksm（x86）或刷写器自校验。

用法示例：
    python3 scripts/patch_tools.py inspect "IBM-1EET73WW(1.19).rom"
    python3 scripts/patch_tools.py locate  "IBM-1EET73WW(1.19).rom" 0x4EC05
    python3 scripts/patch_tools.py patch   rom.bin 0x4ED8D 414243 -o rom_patched.bin
    python3 scripts/patch_tools.py fix-oprom output/patch/rom_patched_oprom.bin
"""

from __future__ import annotations

import hashlib
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bios_analyzer import (  # noqa: E402
    MODULE_HEADER_LEN,
    checksum8,
    enumerate_bcp_modules,
)

TARGET_SIZE = 524288


def sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def locate_offset(modules: list[dict], offset: int) -> dict:
    """判断某个 ROM 偏移落在哪个模块/结构里。"""
    for mod in modules:
        start = mod["offset"]
        head_end = start + MODULE_HEADER_LEN
        data_end = head_end + mod["packed_len"]
        if start <= offset < data_end:
            return {
                "module": mod["name"],
                "module_offset": hex(start),
                "compression": mod["compression"],
                "region": "header" if offset < head_end else "data",
                "offset_in_module": hex(offset - start),
                "offset_in_decompressed": hex(offset - head_end)
                if mod["compression"] == "none" and offset >= head_end else None,
                "patchable_in_place": mod["compression"] == "none",
            }
    return {"module": None, "note": "偏移不在任何 BCP 模块内（可能是 BCP 表、ACPI 表、Option ROM 或空闲区）"}


def find_oproms(image: bytes) -> list[dict]:
    found = []
    pos = 0
    while True:
        idx = image.find(b"\x55\xaa", pos)
        pos = idx + 1
        if idx == -1:
            break
        if idx + 3 > len(image):
            continue
        size = image[idx + 2] * 512
        if not (512 <= size <= 131072) or idx + size > len(image):
            continue
        chunk = image[idx:idx + size]
        if image[idx + 0x18:idx + 0x1A] and struct.unpack_from("<H", image, idx + 0x18)[0] < size:
            ptr = struct.unpack_from("<H", image, idx + 0x18)[0]
            if idx + ptr + 4 <= len(image) and image[idx + ptr:idx + ptr + 4] == b"PCIR":
                found.append({
                    "offset": idx,
                    "offset_hex": hex(idx),
                    "size": size,
                    "checksum8": checksum8(chunk),
                    "checksum_ok": checksum8(chunk) == 0,
                })
                pos = idx + size
    return found


def inspect(image: bytes) -> dict:
    modules = enumerate_bcp_modules(image)
    oproms = find_oproms(image)
    info: dict = {
        "size": len(image),
        "sha256": sha256_of(image),
        "reset_vector_0x7fff0": image[0x7FFF0:0x7FFF8].hex(" "),
        "far_jmp_0x7fff8": image[0x7FFF8:0x7FFFD].hex(" "),
        "option_roms": oproms,
        "modules": [
            {
                "name": m["name"],
                "offset": m["offset_hex"],
                "type": m["type_name"],
                "compression": m["compression"],
                "packed_len": m["packed_len"],
                "expanded_len": m["expanded_len"],
                "patchable_in_place": m["compression"] == "none",
            }
            for m in modules
        ],
    }
    for anchor in (b"EXTD", b"CKSM", b"RSD PTR ", b"BCPSEGMENT"):
        idx = image.find(anchor)
        info.setdefault("anchors", {})[anchor.decode().strip()] = hex(idx) if idx != -1 else None
    if b"EXTD" in image:
        i = image.find(b"EXTD")
        info["anchors"]["EXTD_value_le"] = image[i + 4:i + 8].hex(" ")
        info["anchors"]["CKSM_value_le"] = image[i + 20:i + 24].hex(" ") if i + 24 <= len(image) else None
    info["whole_image_sum8"] = checksum8(image)
    info["checksum_note"] = (
        "整片 ROM 校验和算法未公开（EXTD/CKSM 覆盖范围排除 ESCD/DMI/NVRAM），"
        "本工具只报告锚点，不猜测算法。改过 ROM 后请在 86Box/QEMU 验证，"
        "并用官方刷写器（会自校验）或 phnxcksm 处理。"
    )
    return info


def cmd_inspect(path: Path) -> int:
    image = path.read_bytes()
    info = inspect(image)
    print(json.dumps(info, indent=2, ensure_ascii=False))
    return 0


def cmd_locate(path: Path, offset: int) -> int:
    image = path.read_bytes()
    res = locate_offset(enumerate_bcp_modules(image), offset)
    res["offset"] = hex(offset)
    res["byte_at_offset"] = f"0x{image[offset]:02X}" if offset < len(image) else None
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0


def cmd_patch(path: Path, offset: int, hexbytes: str, out: Path | None, force: bool) -> int:
    image = bytearray(path.read_bytes())
    patch = bytes.fromhex(hexbytes)
    if offset + len(patch) > len(image):
        print("[-] 补丁超出镜像末尾")
        return 1
    loc = locate_offset(enumerate_bcp_modules(bytes(image)), offset)
    print(f"[*] 目标位置: {json.dumps(loc, ensure_ascii=False)}")
    if loc.get("module") and not loc.get("patchable_in_place") and not force:
        print("[-] 该偏移位于 LH5 压缩模块内：直接改字节会破坏压缩流。")
        print("    → 需先解压模块、改明文、再重新压缩并回填（见 docs/BIOS_MOD_GUIDE.md），")
        print("      或使用 --force 明确接受风险。")
        return 3
    before = bytes(image[offset:offset + len(patch)])
    image[offset:offset + len(patch)] = patch
    after = bytes(image[offset:offset + len(patch)])
    print(f"[+] {hex(offset)}: {before.hex(' ')} -> {after.hex(' ')}")
    target = out or path
    target.write_bytes(image)
    print(f"[+] 已写入 {target} (SHA256 {sha256_of(bytes(image))[:16]}…)")

    # 若补丁落在 Option ROM 内，提示重算校验和
    for op in find_oproms(bytes(image)):
        if op["offset"] <= offset < op["offset"] + op["size"]:
            print(f"[!] 补丁位于 Option ROM @ {op['offset_hex']}，当前校验和 "
                  f"0x{op['checksum8']:02X}（应为 0x00），请运行 fix-oprom。")
    return 0


def fix_checksum_bytes(data: bytearray, field_index: int) -> int:
    """把 field_index 处 1 字节校验和调到整块 sum8 == 0。"""
    total = sum(data) & 0xFF
    needed = (-total) & 0xFF
    # 先把该字段视为 0 再算
    total_wo = (total - data[field_index]) & 0xFF
    data[field_index] = (-total_wo) & 0xFF
    assert sum(data) & 0xFF == 0
    return needed


def cmd_fix_oprom(path: Path, out: Path | None) -> int:
    data = bytearray(path.read_bytes())
    before = checksum8(data)
    if before == 0:
        print("[=] 校验和已经正确（sum8 == 0），未修改。")
        return 0
    old = data[-1]
    fix_checksum_bytes(data, len(data) - 1)
    target = out or path
    target.write_bytes(data)
    print(f"[+] Option ROM 校验和: 0x{before:02X} -> 0x{checksum8(data):02X} ；"
          f"末字节 0x{old:02X} -> 0x{data[-1]:02X}")
    print(f"[+] 已写入 {target}")
    return 0


def cmd_fix_acpi(path: Path, out: Path | None) -> int:
    data = bytearray(path.read_bytes())
    if len(data) < 36:
        print("[-] 文件太小，不像 ACPI 表")
        return 1
    before = checksum8(data)
    if before == 0:
        print("[=] 校验和已经正确（sum8 == 0），未修改。")
        return 0
    old = data[9]
    fix_checksum_bytes(data, 9)
    target = out or path
    target.write_bytes(data)
    print(f"[+] ACPI 表校验和: 0x{before:02X} -> 0x00 ；第 9 字节 0x{old:02X} -> 0x{data[9]:02X}")
    print(f"[+] 已写入 {target}")
    return 0


ACPI_SIGS = (b"SSDT", b"DSDT", b"FACP", b"FADT", b"MADT", b"HPET", b"RSDT", b"XSDT", b"APIC", b"OEMx")


def cmd_fix_in_image(path: Path, offset: int, out: Path | None) -> int:
    """在整片镜像内重算某个 ACPI 表 / Option ROM 的校验和（就地）。"""
    image = bytearray(path.read_bytes())
    if offset >= len(image) - 4:
        print("[-] 偏移越界")
        return 1
    kind = None
    length = 0
    field = 0
    if image[offset:offset + 4] in ACPI_SIGS:
        kind = "ACPI"
        length = struct.unpack_from("<I", image, offset + 4)[0]
        field = offset + 9
        if not (36 <= length <= 65536 and offset + length <= len(image)):
            print(f"[-] ACPI 表长度异常: {length}")
            return 1
    elif image[offset:offset + 2] == b"\x55\xaa":
        kind = "OptionROM"
        length = image[offset + 2] * 512
        field = offset + length - 1
        if not (512 <= length <= 131072 and offset + length <= len(image)):
            print(f"[-] Option ROM 长度异常: {length}")
            return 1
    else:
        print("[-] 该位置既不是 ACPI 表头也不是 55 AA Option ROM")
        return 1

    region = memoryview(image)[offset:offset + length]
    before = sum(region) & 0xFF
    if before == 0:
        print(f"[=] {kind} @ {hex(offset)} 校验和已经正确（sum8 == 0），未修改。")
        return 0
    old = image[field]
    total_wo = (before - image[field]) & 0xFF
    image[field] = (-total_wo) & 0xFF
    if sum(memoryview(image)[offset:offset + length]) & 0xFF != 0:
        print("[-] 校验和修正失败（长度或字段判断有误）")
        return 1
    target = out or path
    target.write_bytes(image)
    print(f"[+] {kind} @ {hex(offset)} (len {length}): sum8 0x{before:02X} -> 0x00；"
          f"校验字节 @ {hex(field)} 0x{old:02X} -> 0x{image[field]:02X}")
    print(f"[+] 已写入 {target} (SHA256 {sha256_of(bytes(image))[:16]}…)")
    return 0


USAGE = """用法:
  patch_tools.py inspect <image>
  patch_tools.py locate  <image> <offset>
  patch_tools.py patch   <image> <offset> <hexbytes> [-o out] [--force]
  patch_tools.py fix-oprom <file> [-o out]
  patch_tools.py fix-acpi  <file> [-o out]
  patch_tools.py fix-in-image <image> <offset> [-o out]
offset 支持 0x 前缀。
"""


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(USAGE)
        return 1
    cmd = argv[1]
    path = Path(argv[2])
    out = Path(argv[argv.index("-o") + 1]) if "-o" in argv else None
    force = "--force" in argv
    if not path.is_file():
        print(f"[-] 文件不存在: {path}")
        return 1
    try:
        if cmd == "inspect":
            return cmd_inspect(path)
        if cmd == "locate":
            return cmd_locate(path, int(argv[3], 0))
        if cmd == "patch":
            return cmd_patch(path, int(argv[3], 0), argv[4], out, force)
        if cmd == "fix-oprom":
            return cmd_fix_oprom(path, out)
        if cmd == "fix-acpi":
            return cmd_fix_acpi(path, out)
        if cmd == "fix-in-image":
            return cmd_fix_in_image(path, int(argv[3], 0), out)
    except IndexError:
        print(USAGE)
        return 1
    print(USAGE)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
