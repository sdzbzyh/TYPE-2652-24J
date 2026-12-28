#!/usr/bin/env python3
"""Minimal PhoenixBIOS 4.0 R6 inspection & checksum tool for TYPE-2652-24J."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
from pathlib import Path
from typing import Any


ROM_SIZE = 524288  # 512 KB


def checksum8(data: bytes) -> int:
    return sum(data) & 0xFF


def checksum16_le(data: bytes) -> int:
    if len(data) % 2:
        data += b"\x00"
    total = sum(struct.unpack(f"<{len(data)//2}H", data))
    return total & 0xFFFF


def parse_bcp_segments(rom: bytes) -> list[dict[str, Any]]:
    base = rom.find(b"BCPSEGMENT")
    if base == -1:
        return []
    hits = []
    for m in re.finditer(rb"BCP[A-Z0-9]{2,8}", rom):
        off = m.start()
        name = m.group(0).decode("ascii")
        if name == "BCPSEGMENTB":
            continue
        hits.append({"name": name, "offset": f"0x{off:05x}"})
    return hits


def parse_acpi_info(rom: bytes) -> dict[str, Any]:
    rsdp_off = rom.find(b"RSD PTR ")
    info: dict[str, Any] = {"rsdp_offset": f"0x{rsdp_off:05x}" if rsdp_off != -1 else None}
    if rsdp_off != -1:
        rsdp = rom[rsdp_off : rsdp_off + 20]
        oem = rsdp[9:15].decode("ascii", errors="replace").strip()
        rev = rsdp[15]
        info["oem_id"] = oem
        info["revision"] = rev
        info["rsdp_checksum8_v1"] = checksum8(rsdp)
    ssdt_offsets = [f"0x{m.start():05x}" for m in re.finditer(rb"SSDT", rom)]
    info["ssdt_markers"] = ssdt_offsets
    return info


def parse_fl1_info(fl1: bytes) -> dict[str, Any]:
    return {
        "size_bytes": len(fl1),
        "magic": fl1[:6].decode("ascii", errors="replace"),
        "version_raw": fl1[11:18].decode("ascii", errors="replace").strip(),
        "date_raw": fl1[18:26].decode("ascii", errors="replace").strip(),
        "checksum8": checksum8(fl1),
        "checksum16_le": f"0x{checksum16_le(fl1):04x}",
        "sha256": hashlib.sha256(fl1).hexdigest(),
    }


def cmd_inspect(rom_path: Path, fl1_path: Path, out_json: Path | None) -> None:
    rom = rom_path.read_bytes()
    fl1 = fl1_path.read_bytes()
    if len(rom) != ROM_SIZE:
        raise ValueError(f"Expected {ROM_SIZE} byte ROM, got {len(rom)}")

    report = {
        "rom": {
            "file": rom_path.name,
            "size_bytes": len(rom),
            "sha256": hashlib.sha256(rom).hexdigest(),
            "checksum8": checksum8(rom),
            "checksum16_le": f"0x{checksum16_le(rom):04x}",
            "uvpd_offset": f"0x{rom.find(b'UVPD'):05x}",
            "bcp_count": len(parse_bcp_segments(rom)),
            "bcp_segments": parse_bcp_segments(rom),
            "acpi": parse_acpi_info(rom),
        },
        "fl1": parse_fl1_info(fl1),
    }

    text = json.dumps(report, indent=2, ensure_ascii=False)
    if out_json:
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(text + "\n", encoding="utf-8")
        print(f"Wrote {out_json}")
    else:
        print(text)


def main() -> None:
    parser = argparse.ArgumentParser(description="PhoenixBIOS 4.0 R6 inspection & checksum tool")
    parser.add_argument("--rom", type=Path, default=Path("IBM-1EET73WW(1.19).rom"))
    parser.add_argument("--fl1", type=Path, default=Path("$0182000.FL1"))
    parser.add_argument("--out", type=Path, default=None, help="Write JSON report to path")
    args = parser.parse_args()
    cmd_inspect(args.rom, args.fl1, args.out)


if __name__ == "__main__":
    main()
