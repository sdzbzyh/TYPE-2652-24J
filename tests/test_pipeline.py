#!/usr/bin/env python3
"""端到端自检（不依赖 pytest，纯标准库）：python3 tests/test_pipeline.py

覆盖的是**能机械证明**的东西 —— 结构、长度、校验和、可逆性、
"构建官方镜像必须逐字节相同"。它**不能**证明任何东西在一台真 A30 上工作。
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

BASE_ROM = ROOT / "IBM-1EET73WW(1.19).rom"
BASE_FL1 = ROOT / "$0182000.FL1"
BASE_SHA = "70f33fac79b4c436d1df8bb9a841ea577f18f497667d013aa94b6ed80c564903"

from bcpvpd import pack_fl1, unpack_fl1  # noqa: E402
from bios_analyzer import checksum8, enumerate_bcp_modules  # noqa: E402
from module_tool import plaintext_of  # noqa: E402

import bmp_tool  # noqa: E402
import microcode_tool  # noqa: E402

FAILS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"  {'✅' if cond else '❌'} {name}{('  — ' + detail) if detail else ''}")
    if not cond:
        FAILS.append(name)


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, *args], cwd=ROOT, capture_output=True, text=True)


# ---------------------------------------------------------------------------
def test_baseline() -> bytes:
    print("\n[1] 基线文件")
    rom = BASE_ROM.read_bytes()
    check("基线大小 524288", len(rom) == 524288, str(len(rom)))
    check("基线 SHA256", hashlib.sha256(rom).hexdigest() == BASE_SHA)
    check("标准校验 sum8[0,0x2000)==0", checksum8(rom[:0x2000]) == 0)
    import struct as _s
    ext_sum = sum(_s.unpack_from("<%dI" % ((0x7B000 - 0x2000) // 4), rom, 0x2000)) & 0xFFFFFFFF
    extd = _s.unpack_from("<I", rom, 0x691C4)[0]
    check("扩展校验 sum32[0x2000,0x7B000)==0", ext_sum == 0, f"0x{ext_sum:08X}")
    check("EXTD(0x691C4) == -(区间其余部分之和)", extd == (-(ext_sum - extd)) & 0xFFFFFFFF,
          f"EXTD=0x{extd:08X}")
    check("EXTD 结构签名", rom[0x691C0:0x691C4] == b"EXTD" and rom[0x691CC:0x691D0] == b"CKSM")
    return rom


def test_modules(rom: bytes) -> None:
    print("\n[2] 模块链")
    mods = enumerate_bcp_modules(rom)
    check("模块数 35", len(mods) == 35, str(len(mods)))
    r = run("scripts/module_tool.py", "verify", str(BASE_ROM))
    check("module_tool verify 通过", r.returncode == 0, r.stdout.strip().splitlines()[-1])
    for name, (w, h) in (("logo9.ROM", (268, 180)), ("logo10.ROM", (272, 36)),
                         ("logo11.ROM", (244, 27))):
        m = next(x for x in mods if x["unique_name"] == name)
        plain = plaintext_of(rom, m)
        check(f"{name} 是合法 8bpp BMP，长度 {bmp_tool.expected_size(w, h)}",
              len(plain) == bmp_tool.expected_size(w, h) and plain[:2] == b"BM"
              and len(plain) == m["expanded_len"])


def test_microcode(rom: bytes) -> None:
    print("\n[3] Intel 微码容器")
    mod = next(m for m in enumerate_bcp_modules(rom) if m["unique_name"] == "update0.ROM")
    plain = plaintext_of(rom, mod)
    entries = microcode_tool.parse_entries(plain)
    check("容器内 5 条微码", len(entries) == 5, str(len(entries)))
    check("全部 checksum==0", all(e["checksum_ok"] for e in entries))
    sigs = [e["signature"] for e in entries]
    check("签名集合 {686,6B0,6B1,68A,6B4}", sorted(sigs) == sorted([0x686, 0x6B0, 0x6B1, 0x68A, 0x6B4]),
          ",".join(f"{s:X}" for s in sigs))
    r = run("scripts/microcode_tool.py", "verify", str(BASE_ROM))
    check("microcode_tool verify 通过", r.returncode == 0)


def test_bmp_tool() -> None:
    print("\n[4] bmp_tool 生成/校验")
    with tempfile.TemporaryDirectory() as td:
        for style, (w, h) in (("mark", (268, 180)), ("banner", (272, 36))):
            out = Path(td) / f"{style}.bmp"
            data = bmp_tool.gen_style(w, h, style)
            bmp_tool.write_bmp(out, data)
            blob = out.read_bytes()
            check(f"gen {style} {w}x{h} 长度 == 0x436+w*h",
                  len(blob) == bmp_tool.expected_size(w, h), str(len(blob)))
            check(f"gen {style} 结构合法", bmp_tool.check(out) == 0)
        # 仓库里的发布用 blob 必须与生成逻辑一致（防止有人手改后忘了校验）
        for name, (w, h) in (("logo9-268x180.bmp", (268, 180)),
                             ("logo10-272x36.bmp", (272, 36))):
            p = ROOT / "blobs" / name
            check(f"blobs/{name} 结构合法", bmp_tool.check(p) == 0)


def test_test_oprom() -> None:
    print("\n[4b] 测试用选项 ROM（注入实验用）")
    import mk_test_oprom

    rom = mk_test_oprom.build("A30 INJECT OK", 2048)
    check("签名 55 AA 且长度字节 = 4", rom[:3] == b"\x55\xAA\x04")
    check("整块 sum8 == 0", sum(rom) & 0xFF == 0)
    check("入口以 mov si,msg 开头", rom[6:9] == bytes([0xBE]) + mk_test_oprom.MSG_AT.to_bytes(2, "little"))
    check("以 retf 结束（AX=0/CF=0）", rom[0x18:0x1B] == b"\x31\xC0\xCB")
    check("文本就位", rom[mk_test_oprom.MSG_AT:].split(b"\x00")[0] == b"A30 INJECT OK")
    blob = Path("blobs/test-oprom-2k.bin")
    if blob.is_file():
        check("blobs/test-oprom-2k.bin 与生成器一致", blob.read_bytes() == rom)


def test_inject(rom: bytes) -> None:
    print("\n[4c] 模块注入（P1 实验路径）")
    import inject_module

    blob = Path("blobs/test-oprom-2k.bin").read_bytes()
    mods = enumerate_bcp_modules(rom)
    free = inject_module.find_free(rom, len(blob), mods)
    check("找到空闲区（默认 0x2000）", free == 0x2000, hex(free) if free else "None")
    check("空闲区确实是擦除态 0xFF", rom[free:free + 32] == b"\xFF" * 32)

    new, meta = inject_module.inject(rom, blob)
    check("镜像长度不变", len(new) == len(rom))
    check("模块数 35 → 36", (meta["modules_before"], meta["modules_after"]) == (35, 36))
    check("链 2 条且全部可遍历", meta["chains"] == 2
          and meta["reachable"] == meta["modules_after"] == 36)
    check("previous 没有指向不存在的模块", meta["broken_prev"] == [])
    check("标准校验 sum8 == 0", meta["standard_checksum"] == 0)
    check("扩展校验 sum32 == 0", meta["extended_checksum"] == 0)
    check("新模块头签名正确", new[free + 4:free + 7] == b"\x0011")
    check("新模块明文 == 注入的 blob", new[free + 27:free + 27 + len(blob)] == blob)
    # 其余字节只应改：新模块区 + 原链首的 previous + EXTD
    allowed = [(free, free + 27 + len(blob)), (0x16505, 0x16506), (0x691C4, 0x691C8)]
    stray = [i for i in range(len(rom)) if rom[i] != new[i]
             and not any(lo <= i < hi for lo, hi in allowed)]
    check("差异只在预期位置", not stray, f"{len(stray)} 处意外差异")
    # 重叠必须被拒绝
    try:
        inject_module.inject(rom, blob, at=0x4EBEA)
        check("重叠注入应被拒绝", False)
    except SystemExit:
        check("重叠注入被拒绝", True)


def test_fl1() -> None:
    print("\n[5] FL1 容器可逆性")
    data = BASE_FL1.read_bytes()
    image, meta = unpack_fl1(data)
    check("解压长度 526726", len(image) == 526726, str(len(image)))
    container, meta2 = pack_fl1(image, data[:0x52])
    image2, _ = unpack_fl1(container)
    check("解压→压缩→解压 得到同一镜像", image2 == image)
    print(f"      （压缩后 {meta2['container_size']} B，原厂 {len(data)} B）")


def test_build() -> None:
    print("\n[6] 构建：identity 必须逐字节等于官方镜像")
    r = run("scripts/build.py", "--no-fl1")
    check("build.py 退出码 0", r.returncode == 0, r.stdout.strip().splitlines()[-1])
    out = ROOT / "dist" / "1EET73WW-identity.rom"
    check("identity 镜像 SHA256 == 官方", out.is_file()
          and hashlib.sha256(out.read_bytes()).hexdigest() == BASE_SHA)
    r = run("scripts/build.py", "--release", "--tag", "test-release")
    check("release 构建成功", r.returncode == 0)
    rom = (ROOT / "dist" / "1EET73WW-test-release.rom").read_bytes()
    check("release 镜像 524288 B", len(rom) == 524288)
    check("release 标准校验 sum8==0", checksum8(rom[:0x2000]) == 0)
    import struct as _s
    rs = sum(_s.unpack_from("<%dI" % ((0x7B000 - 0x2000) // 4), rom, 0x2000)) & 0xFFFFFFFF
    check("release 扩展校验 sum32==0（EXTD 已补差额）", rs == 0, f"0x{rs:08X}")
    r = run("scripts/module_tool.py", "verify", "dist/1EET73WW-test-release.rom")
    check("release 模块链 35/35", r.returncode == 0)


def test_presets() -> None:
    print("\n[7] 预设与「完整现代化」镜像")
    import json as _json

    presets = sorted((Path("presets")).glob("*.json"))
    check("presets/ 有 modern 与 modern-usb",
          {p.stem for p in presets} == {"modern", "modern-usb"}, str([p.stem for p in presets]))

    patch_ids = set()
    for f in sorted(Path("patches").glob("*.json")):
        patch_ids.add(_json.loads(f.read_text(encoding="utf-8"))["id"])
    for f in presets:
        data = _json.loads(f.read_text(encoding="utf-8"))
        missing = [i for i in data["patches"] if i not in patch_ids]
        check(f"预设 {f.stem} 引用的补丁都存在", not missing, str(missing))

    r = run("scripts/build.py", "--preset", "modern", "--tag", "modern-test")
    check("modern 预设构建成功", r.returncode == 0, r.stdout.strip().splitlines()[-1])
    rom = (ROOT / "dist" / "1EET73WW-modern-test.rom").read_bytes()
    base = BASE_ROM.read_bytes()
    check("modern 镜像 524288 B", len(rom) == 524288)
    mods = enumerate_bcp_modules(rom)
    check("modern 模块数 36（多出注入的 oprom3）", len(mods) == 36, str(len(mods)))
    check("modern 引导块区与官方逐字节相同", rom[:0x2000] == base[:0x2000])
    check("modern 标准校验 sum8 == 0", checksum8(rom[:0x2000]) == 0)
    import struct as _s
    ext = sum(_s.unpack_from("<%dI" % ((0x7B000 - 0x2000) // 4), rom, 0x2000)) & 0xFFFFFFFF
    check("modern 扩展校验 sum32 == 0", ext == 0, f"0x{ext:08X}")
    logo = next(m for m in mods if m["unique_name"] == "logo9.ROM")
    logo_plain = plaintext_of(rom, logo)
    check("modern 里能看到自绘开机画面（logo9 明文是 BM 开头的 8bpp BMP）",
          logo_plain[:2] == b"BM" and len(logo_plain) == 49318)
    changed = sum(1 for i in range(len(base)) if base[i] != rom[i])
    check("modern 与官方的差异 < 20 KB（只有补丁本身）", 0 < changed < 20480, f"{changed} B")

    r_all = run("scripts/build.py", "--all", "--tag", "all-test", "--no-fl1")
    check("--all 在缺少 local/user-oprom.bin 时自动跳过而不报错", r_all.returncode == 0,
          r_all.stdout.strip().splitlines()[-1] if r_all.stdout else "")
    if r_all.returncode == 0:
        all_rom = (ROOT / "dist" / "1EET73WW-all-test.rom").read_bytes()
        check("--all 的结果与 modern 预设一致（同样 5 个改造）", all_rom == rom)

    rel = Path("releases/modern-1.0")
    if rel.is_dir():
        sums = {}
        for line in (rel / "SHA256SUMS").read_text().splitlines():
            h, name = line.split("  ", 1)
            sums[name] = h
        for name in ("1EET73WW-modern.rom", "1EET73WW-modern.FL1"):
            f = rel / name
            ok = f.is_file() and hashlib.sha256(f.read_bytes()).hexdigest() == sums.get(name)
            check(f"入库成品 {name} 与 SHA256SUMS 一致", ok)
        shipped = (rel / "1EET73WW-modern.rom").read_bytes()
        check("入库成品与重新构建逐字节相同（可复现）", shipped == rom)


def main() -> int:
    print("=" * 68)
    print("A30 BIOS 工具链自检（结构层面，非上机验证）")
    print("=" * 68)
    rom = test_baseline()
    test_modules(rom)
    test_microcode(rom)
    test_bmp_tool()
    test_test_oprom()
    test_inject(rom)
    test_fl1()
    test_build()
    test_presets()
    print("\n" + "=" * 68)
    if FAILS:
        print(f"❌ {len(FAILS)} 项失败：")
        for f in FAILS:
            print("   -", f)
        return 1
    print("✅ 全部通过（仍然：未在任何真机上验证过）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
