#!/usr/bin/env python3
"""Analyzer for IBM ThinkPad TYPE-2652-24J (1EET73WW v1.19) BIOS/EC files."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
from pathlib import Path
from typing import Any


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def analyze_rom(path: Path) -> dict[str, Any]:
    data = path.read_bytes()
    markers: dict[str, list[str]] = {}
    for pat in (b"NAPI", b"MSIZ", b"BBSI", b"ESCD", b"ELOG", b"UVPD", b"RSD PTR ", b"SSDT", b"1EET73WW", b"BCPSEGMENT"):
        hits: list[str] = []
        pos = 0
        while True:
            idx = data.find(pat, pos)
            if idx == -1:
                break
            hits.append(f"0x{idx:05x}")
            pos = idx + 1
        if hits:
            markers[pat.decode("ascii").strip()] = hits

    bcp_segments = sorted({m.decode("ascii") for m in re.findall(rb"BCP[A-Z0-9]{2,8}", data)})
    ati_off = data.find(b"ATI Technologies Inc")
    reset_vec = data[-16:]
    return {
        "file": path.name,
        "size_bytes": len(data),
        "size_hex": f"0x{len(data):x}",
        "sha256": sha256_file(path),
        "markers": markers,
        "bcp_segments": bcp_segments,
        "ati_oprom_string_offset": f"0x{ati_off:05x}" if ati_off != -1 else None,
        "reset_vector_hex": reset_vec.hex(" "),
    }


def analyze_fl1(path: Path) -> dict[str, Any]:
    data = path.read_bytes()
    header_magic = data[:6].decode("ascii", errors="replace")
    uvpd_off = data.find(b"UVPD")
    uvpd_str = None
    if uvpd_off != -1:
        raw = data[uvpd_off : uvpd_off + 32].split(b"\x00", 1)[0]
        uvpd_str = raw.decode("ascii", errors="replace")
    return {
        "file": path.name,
        "size_bytes": len(data),
        "size_hex": f"0x{len(data):x}",
        "sha256": sha256_file(path),
        "header_magic": header_magic,
        "uvpd_offset": f"0x{uvpd_off:04x}" if uvpd_off != -1 else None,
        "uvpd_string": uvpd_str,
    }


def analyze_fl2(path: Path) -> dict[str, Any]:
    lines = path.read_text(encoding="ascii", errors="ignore").splitlines()
    counts: dict[str, int] = {}
    decoded_s1 = bytearray()
    decoded_s2 = bytearray()
    for line in lines:
        if not line.startswith("S") or len(line) < 4:
            continue
        rec = line[:2]
        counts[rec] = counts.get(rec, 0) + 1
        byte_count = int(line[2:4], 16)
        if rec == "S1":
            payload = bytes.fromhex(line[8 : 8 + (byte_count - 3) * 2])
            decoded_s1.extend(payload)
        elif rec == "S2":
            payload = bytes.fromhex(line[10 : 10 + (byte_count - 4) * 2])
            decoded_s2.extend(payload)

    combined = bytes(decoded_s1 + decoded_s2)
    ec_id_match = re.search(rb"1EHT\d{2}WW", combined)
    return {
        "file": path.name,
        "size_bytes": path.stat().st_size,
        "sha256": sha256_file(path),
        "line_count": len(lines),
        "record_counts": counts,
        "decoded_s1_bytes": len(decoded_s1),
        "decoded_s2_bytes": len(decoded_s2),
        "decoded_total_bytes": len(combined),
        "ec_version": ec_id_match.group(0).decode("ascii") if ec_id_match else None,
    }


def analyze_exe(path: Path) -> dict[str, Any]:
    data = path.read_bytes()
    pe_off = struct.unpack_from("<I", data, 0x3C)[0]
    machine, num_sections = struct.unpack_from("<HH", data, pe_off + 4)
    opt_size = struct.unpack_from("<H", data, pe_off + 20)[0]
    sec_off = pe_off + 24 + opt_size
    sections: list[dict[str, Any]] = []
    max_end = 0
    for i in range(num_sections):
        entry = data[sec_off + i * 40 : sec_off + (i + 1) * 40]
        name = entry[:8].rstrip(b"\x00").decode("ascii", errors="replace")
        raw_size, raw_off = struct.unpack_from("<II", entry, 16)
        max_end = max(max_end, raw_off + raw_size)
        sections.append(
            {
                "name": name,
                "raw_offset": f"0x{raw_off:06x}",
                "raw_size": raw_size,
            }
        )
    refs = sorted(
        {
            m.decode("ascii")
            for m in re.findall(rb"\\(?:BIOSUPTP\.EXE|EFLASHAS\.SYS|1EUJ16US\.IMG)", data, re.IGNORECASE)
        }
    )
    return {
        "file": path.name,
        "size_bytes": len(data),
        "sha256": sha256_file(path),
        "pe_offset": f"0x{pe_off:x}",
        "machine": f"0x{machine:04x}",
        "sections": sections,
        "overlay_offset": f"0x{max_end:06x}",
        "overlay_size_bytes": len(data) - max_end,
        "embedded_references": refs,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Analyze IBM ThinkPad 2652-24J BIOS/EC files")
    parser.add_argument("--root", type=Path, default=Path("."), help="Repository root directory")
    parser.add_argument("--json", action="store_true", help="Output JSON format")
    args = parser.parse_args()

    root = args.root
    report = {
        "rom": analyze_rom(root / "IBM-1EET73WW(1.19).rom"),
        "fl1": analyze_fl1(root / "$0182000.FL1"),
        "fl2": analyze_fl2(root / "$0182000.FL2"),
        "exe": analyze_exe(root / "1euj16us.exe"),
    }

    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return

    for key, info in report.items():
        print(f"=== {key.upper()}: {info['file']} ===")
        for k, v in info.items():
            if k != "file":
                print(f"  {k}: {v}")
        print()


if __name__ == "__main__":
    main()
