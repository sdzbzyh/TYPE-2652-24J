#!/usr/bin/env python3
"""Inspect free-space regions and key metadata in IBM-1EET73WW(1.19).rom."""

from __future__ import annotations

import argparse
from pathlib import Path


def find_runs(data: bytes, fill_byte: int, min_len: int = 512) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    start = None
    for i, b in enumerate(data):
        if b == fill_byte:
            if start is None:
                start = i
        else:
            if start is not None and i - start >= min_len:
                runs.append((start, i - start))
            start = None
    if start is not None and len(data) - start >= min_len:
        runs.append((start, len(data) - start))
    return runs


def main() -> None:
    parser = argparse.ArgumentParser(description="Inspect free-space regions in ROM")
    parser.add_argument("--input", type=Path, default=Path("IBM-1EET73WW(1.19).rom"))
    parser.add_argument("--min-len", type=int, default=512, help="Minimum contiguous run length")
    args = parser.parse_args()

    data = args.input.read_bytes()
    print(f"ROM: {args.input} ({len(data)} bytes = 0x{len(data):x})")

    for fill in (0xFF, 0x00):
        runs = find_runs(data, fill, args.min_len)
        total = sum(length for _, length in runs)
        print(f"\n[0x{fill:02X} runs >= {args.min_len} B]: {len(runs)} region(s), total {total} B ({total/1024:.1f} KB)")
        for off, length in runs:
            print(f"  0x{off:05x} .. 0x{off + length:05x}  ({length:6d} B / {length/1024:.1f} KB)")


if __name__ == "__main__":
    main()
