#!/usr/bin/env python3
"""从固件里报告"能不能现代启动"的硬事实：USB / 网络 / 启动设备清单。

    python3 scripts/boot_env_report.py 'IBM-1EET73WW(1.19).rom'

输出的是**证据**，不是结论：
  * 有哪些 PXE / UNDI / RPL 选项 ROM，它们的 PCI 厂商/设备 ID、版本；
  * USB 相关模块（键盘类 / FDD 类 / 复合）与 Setup 里的 USB 开关字符串；
  * 启动设备清单里出现的名字（FDD/HDD/CD-ROM/Network/Add-in Cards…）。
"""

from __future__ import annotations

import re
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bios_analyzer import enumerate_bcp_modules  # noqa: E402
from module_tool import plaintext_of  # noqa: E402

PCI_CLASS = {0x02: "Network controller", 0x03: "Display controller", 0x0C: "Serial bus",
             0x01: "Mass storage", 0x08: "Generic system peripheral"}

INTEREST = re.compile(
    rb"(PXE|UNDI|RPL|IBA |Boot Agent|USB|SuperDisk|El Torito|Bootable Add-in|"
    rb"Network Boot|Internal Network Option ROM|Boot device List|Legacy Floppy)", re.I)


def pci_roms(plain: bytes) -> list[dict]:
    out = []
    i = 0
    while True:
        i = plain.find(b"PCIR", i)
        if i < 0 or i + 0x18 > len(plain):
            break
        vend, dev = struct.unpack_from("<HH", plain, i + 4)
        # PCIR: +0x0A indicator, +0x0D class_code[3]
        cls = (plain[i + 0x0D] << 16) | (plain[i + 0x0E] << 8) | plain[i + 0x0F]
        out.append({"pcir": i, "vendor": vend, "device": dev, "class": cls})
        i += 4
    return out


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 1
    rom = Path(argv[1]).read_bytes()
    mods = {m["unique_name"]: m for m in enumerate_bcp_modules(rom)}

    print("=" * 72)
    print("网络启动相关")
    print("=" * 72)
    for name in ("oprom1.ROM", "oprom2.ROM"):
        if name not in mods:
            print(f"  {name}: 不存在（此固件没有该选项 ROM）")
            continue
        p = plaintext_of(rom, mods[name])
        vers = [m.group().decode() for m in re.finditer(
            rb"(Intel\(R\) Boot Agent Version[\x20-\x7e]*)", p)]
        pxe = [m.group().decode() for m in re.finditer(rb"PXE[- ]2\.\d[^\x00]*", p)]
        rpl = [m.group().decode() for m in re.finditer(rb"RPL V[\d.]+[^\x00]*", p)]
        base = [m.group().decode() for m in re.finditer(rb"Intel Base-Code[^\x00]*", p)]
        print(f"  {name}  {mods[name]['compression']:4} {len(p):6} B")
        for v in vers + pxe + rpl + base:
            print(f"      {v}")
        for r in pci_roms(p):
            cls = PCI_CLASS.get(r["class"] >> 16, "?")
            print(f"      PCIR@0x{r['pcir']:05X}  {r['vendor']:04X}:{r['device']:04X}  "
                  f"class {r['class']:06X} ({cls})")
        if b"Setup Menu" in p:
            print("      有 Ctrl+S 配置菜单（协议 / Boot Order / Show Setup Prompt / Wakeup）")
        if not pci_roms(p):
            print("      无 PCIR：这是 PXE 基础代码/UNDI 模块，由上面的选项 ROM 调用")

    print()
    print("=" * 72)
    print("USB 相关")
    print("=" * 72)
    usb_hits = 0
    for name, m in mods.items():
        try:
            p = plaintext_of(rom, m)
        except Exception:  # noqa: BLE001
            continue
        for mm in re.finditer(rb"USB[A-Z]{2,}[A-Z0-9]*-\d+\.\d+ ?", p):
            print(f"  {name:16} {mm.group().decode().strip()}")
            usb_hits += 1
    print(f"  共 {usb_hits} 个 USB 模块版本串（USBAX*=USB 软驱/大容量类，USBKB*=键盘，USBKCMPE=复合）")
    if "strings0.ROM" in mods:
        p = plaintext_of(rom, mods["strings0.ROM"])
        for pat in (b"USB BIOS Support", b"USB FDD boot", b"USB BIOS support must"):
            idx = p.find(pat)
            if idx >= 0:
                print(f"  strings0 @0x{idx:05X}  {pat.decode()}")

    print()
    print("=" * 72)
    print("启动设备清单里的名字（strings0）")
    print("=" * 72)
    if "strings0.ROM" in mods:
        p = plaintext_of(rom, mods["strings0.ROM"])
        names = ["Diskette A", "Diskette B", "Hard disk", "CD-ROM Drive", "Network",
                 "Network Boot", "Bootable Add-in Cards", "SuperDisk Boot", "Big Floppy Drive",
                 "Boot Menu", "Boot device List F12 Option", "USB BIOS Support",
                 "Internal Network Option ROM", "Boot Display Device", "Boot Mode"]
        for n in names:
            idx = p.find(n.encode())
            print(f"  {'✓' if idx >= 0 else '·'} {n:32} {('@0x%05X' % idx) if idx >= 0 else ''}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
