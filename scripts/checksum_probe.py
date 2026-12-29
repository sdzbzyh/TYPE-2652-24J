#!/usr/bin/env python3
"""整片 ROM 校验和（EXTD / CKSM）探测工具。

现状（诚实记录）：**算法尚未解出**。本脚本把已经排除的假设与已发现的线索
固化下来，保证可复现，也方便以后拿到第二个版本的 BIOS 时直接验证新假设。

已知事实
--------
1. ROM 里有两处 4 字节校验字段：
   ``EXTD`` @ 0x691C0（值 0xD4D17DD8）、``CKSM`` @ 0x691CC（0x24641660、0x2E7F2B60）。
   它们都在**未压缩**的 romexec0 模块里（模块 0x69119，数据 0x69134 起）。
2. 官方 `.rom` 与 `$0182000.FL1` 解压镜像只在 NAPI 头 8 KB 有 5,817 B 差异，
   但这两处校验字段**完全相同** → 校验范围**不覆盖**前 8 KB。
3. 全片 32 位累加 0xFD3B9A37、zlib crc32 0x72C2D6E0、按 4 字节残差类分别求和、
   按锚点组合的 sum32/sum16/sum8/crc16/CRC32 变体，**都不等于**已存值。
4. 整片字节和 sum8 = 0x0C（两个镜像相同，说明 8 KB 差异区的字节和恰好抵消）。
5. POST 消息里**没有** "ROM checksum" / "BIOS checksum" 一类文本，
   只有 0251/0252（CMOS / 密码串）——所以“整片校验失败就报错停机”不一定存在，
   真正的验证很可能在刷写器（BIOSUPTP.EXE / EFLASHAS.SYS）里。
6. romexec1 模块 0x80 处有一小段 CRC-16（多项式 0xA001，反射）位运算原语：

       bswap ecx
       xor dl, ah
       mov cx, 8
   lp: clc
       ror dx, 1
       jae  +6
       xor dx, 0A001h
       loop lp
       bswap ecx
       jmp bx

   即“移位后按位异或 0xA001”的 CRC-16 循环，说明固件里确实用 CRC-16 做
   某种完整性检查（模块级？分区级？待定）。

本工具做的事
------------
* 打印上述锚点与候选范围的实际值；
* 跑一遍"假设矩阵"（范围 × 算法），报告是否有命中；
* 反汇编 CRC-16 原语，留档；
* 生成 ``checksum_probe.json``。

用法：
    python3 scripts/checksum_probe.py 'IBM-1EET73WW(1.19).rom' [outdir]
"""

from __future__ import annotations

import json
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bios_analyzer import enumerate_bcp_modules  # noqa: E402

ANCHORS = [0, 0x2000, 0x16504, 0x1BCD2, 0x27154, 0x354FD, 0x395BF, 0x3E803, 0x47A70,
           0x4A9C6, 0x4EBEA, 0x60005, 0x640EA, 0x6494F, 0x69119, 0x691C0, 0x691CC,
           0x6EF81, 0x6F010, 0x6F2E0, 0x6FFF5, 0x80000]


def _crc16_table() -> list[int]:
    table = []
    for i in range(256):
        crc = i
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
        table.append(crc)
    return table


_CRC16_TABLE = _crc16_table()


def crc16_arc(data: bytes, init: int = 0) -> int:
    """CRC-16/ARC（多项式 0xA001 反射），与 romexec1 里的位运算原语等价。"""
    crc = init & 0xFFFF
    for byte in data:
        crc = (crc >> 8) ^ _CRC16_TABLE[(crc ^ byte) & 0xFF]
    return crc & 0xFFFF


def candidates(data: bytes, start: int, end: int) -> dict[str, int]:
    chunk = data[start:end]
    n4 = len(chunk) // 4
    n2 = len(chunk) // 2
    return {
        "sum32": sum(struct.unpack_from("<%dI" % n4, chunk, 0)) & 0xFFFFFFFF,
        "sum16": sum(struct.unpack_from("<%dH" % n2, chunk, 0)) & 0xFFFF,
        "sum8": sum(chunk) & 0xFF,
        "crc32": zlib.crc32(chunk) & 0xFFFFFFFF,
        "crc16_arc": crc16_arc(chunk),
    }


def main() -> int:
    if len(sys.argv) < 2:
        print("用法: python3 checksum_probe.py <image> [outdir]")
        return 1
    path = Path(sys.argv[1])
    out_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else path.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    data = path.read_bytes()

    stored: dict[str, int] = {}
    for sig in (b"EXTD", b"CKSM"):
        idx = data.find(sig)
        stored[sig.decode()] = struct.unpack_from("<I", data, idx + 4)[0] if idx != -1 else None
    idx_extd, idx_cksm = data.find(b"EXTD"), data.find(b"CKSM")
    if idx_cksm != -1:
        stored["CKSM+8"] = struct.unpack_from("<I", data, idx_cksm + 8)[0]
    targets = set(v for v in stored.values() if v)

    hits = []
    for i, start in enumerate(ANCHORS):
        for end in ANCHORS[i + 1:]:
            for name, value in candidates(data, start, end).items():
                if value in targets:
                    hits.append({"range": [hex(start), hex(end)], "algo": name,
                                 "value": hex(value)})

    mods = enumerate_bcp_modules(data)
    romexec1 = next((m for m in mods if m["name"] == "romexec1.ROM"), None)
    disasm = []
    if romexec1 is not None:
        try:
            from capstone import CS_ARCH_X86, CS_MODE_16, Cs

            base = romexec1["offset"] + 27
            md = Cs(CS_ARCH_X86, CS_MODE_16)
            disasm = [f"0x{insn.address:05X}: {insn.mnemonic} {insn.op_str}"
                      for insn in md.disasm(data[base + 0x7D:base + 0x95], base + 0x7D)]
        except ImportError:
            disasm = ["(需要 capstone)"] 

    report = {
        "image": str(path),
        "size": len(data),
        "anchors": {
            "EXTD": {"offset": hex(idx_extd) if idx_extd != -1 else None,
                     "value": hex(stored["EXTD"]) if stored.get("EXTD") else None},
            "CKSM": {"offset": hex(idx_cksm) if idx_cksm != -1 else None,
                     "value": hex(stored["CKSM"]) if stored.get("CKSM") else None,
                     "value_plus_8": hex(stored.get("CKSM+8")) if stored.get("CKSM+8") else None},
        },
        "observations": [
            "官方 .rom 与 FL1 解压镜像只在 0x0000-0x2000 有差异，但 EXTD/CKSM 值相同 → 校验不覆盖前 8 KB",
            "整片 sum8 = 0x%02X" % (sum(data) & 0xFF),
            "全片 sum32 = 0x%08X" % candidates(data, 0, len(data))["sum32"],
            "全片 crc32 = 0x%08X" % candidates(data, 0, len(data))["crc32"],
            "POST 字符串中只有 0251/0252（CMOS/密码）校验提示，没有 ROM 校验错误文本",
            "romexec1 0x80 附近存在 CRC-16（poly 0xA001，反射）位运算原语",
        ],
        "hypothesis_hits": hits,
        "crc16_primitive_disasm": disasm,
        "status": "unknown",
        "next_steps": [
            "拿到第二个 BIOS 版本（哪怕是别的 A30 版本）作为第二个 (镜像, 校验) 样本，可大幅缩小范围",
            "或从 1euj16us.exe 覆盖层里提取 BIOSUPTP.EXE / EFLASHAS.SYS，直接反汇编其校验逻辑",
            "或用 unicorn 从复位向量起跑 POST，断在写入 EXTD 的位置观察累加过程",
        ],
    }
    out = out_dir / "checksum_probe.json"
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"[*] EXTD @ {report['anchors']['EXTD']['offset']} = {report['anchors']['EXTD']['value']}")
    print(f"[*] CKSM @ {report['anchors']['CKSM']['offset']} = {report['anchors']['CKSM']['value']} "
          f"/ +8 = {report['anchors']['CKSM']['value_plus_8']}")
    print(f"[*] 假设矩阵命中: {len(hits)}")
    for h in hits[:10]:
        print(f"    {h}")
    print("[*] romexec1 CRC-16 原语:")
    for line in disasm[:12]:
        print(f"    {line}")
    print(f"[+] 报告: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
