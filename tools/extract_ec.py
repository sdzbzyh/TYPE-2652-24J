#!/usr/bin/env python3
"""Decode and verify Motorola S-Record EC firmware ($0182000.FL2)."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path


def verify_srec_checksum(line: str) -> bool:
    raw = bytes.fromhex(line[2:])
    # Sum of count + address + data + checksum bytes must be 0xFF (mod 256)
    return (sum(raw) & 0xFF) == 0xFF


def decode_fl2(fl2_path: Path) -> tuple[bytes, dict[str, int]]:
    lines = fl2_path.read_text(encoding="ascii", errors="strict").splitlines()
    buf = bytearray()
    stats = {"S1": 0, "S2": 0, "S9": 0, "other": 0, "checksum_errors": 0}

    for lineno, line in enumerate(lines, start=1):
        line = line.strip()
        if not line:
            continue
        if not line.startswith("S") or len(line) < 6:
            stats["other"] += 1
            continue
        if not verify_srec_checksum(line):
            stats["checksum_errors"] += 1
            raise ValueError(f"Checksum mismatch at line {lineno}")

        rec_type = line[:2]
        byte_count = int(line[2:4], 16)
        if rec_type == "S1":
            payload = bytes.fromhex(line[8 : 8 + (byte_count - 3) * 2])
            buf.extend(payload)
            stats["S1"] += 1
        elif rec_type == "S2":
            payload = bytes.fromhex(line[10 : 10 + (byte_count - 4) * 2])
            buf.extend(payload)
            stats["S2"] += 1
        elif rec_type == "S9":
            stats["S9"] += 1
        else:
            stats["other"] += 1

    return bytes(buf), stats


def main() -> None:
    parser = argparse.ArgumentParser(description="Decode $0182000.FL2 (1EHT20WW EC firmware)")
    parser.add_argument("--input", type=Path, default=Path("$0182000.FL2"))
    parser.add_argument("--output", type=Path, default=Path("out/ec_1EHT20WW.bin"))
    args = parser.parse_args()

    data, stats = decode_fl2(args.input)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(data)

    sha = hashlib.sha256(data).hexdigest()
    print(f"Input : {args.input}")
    print(f"Output: {args.output} ({len(data)} bytes)")
    print(f"SHA256: {sha}")
    print(f"Stats : {stats}")


if __name__ == "__main__":
    main()
