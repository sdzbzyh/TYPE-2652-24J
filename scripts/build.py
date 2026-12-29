#!/usr/bin/env python3
"""可复现的固件构建器：baseline + patches/*.json → dist/<id>.rom + .FL1 + manifest。

设计目标：**任何改动都可审计、可回退、可复现**。构建产物旁边永远有一份
manifest，记录基线 SHA256、应用了哪些补丁、每个模块改没改、校验和状态、
以及结构自检结果。

补丁文件（``patches/*.json``）格式：

    {
      "id": "vbios-oem-string",
      "description": "改 ATI VBIOS 里的 OEM 串（未压缩模块，可原地改）",
      "enabled": false,
      "type": "bytes",
      "patches": [
        {"offset": "0x4ED02", "expect": "6c7869626d", "replace": "545950453236"}
      ],
      "fixups": ["auto"]
    }

``type`` 可为：

* ``bytes``  — 直接改 ROM 里的字节（只允许落在未压缩区域；压缩模块会被拒绝）
* ``module`` — 抽出模块明文 → 按 ``edits`` 改 → 以未压缩形式换到自由空间
  （走 ``module_tool.replace``，自动修 ``previous`` 链）
* ``none``   — 不改任何字节（用于回归验证：构建结果必须与基线 SHA256 相同）

``edits`` 支持两种定位：``{"offset": <int>, "expect": hex, "replace": hex}``
（模块内偏移）或 ``{"find_hex": hex, "replace_hex": hex}``（唯一匹配）。

校验和 ``fixups``：``auto`` 表示构建结束后扫描整片镜像里的 Option ROM 与
ACPI 表，把 sum8 != 0 的表修好（这两类校验和是已知算法）。
整片 ROM 的 EXTD/CKSM 算法未知，manifest 里会明确标注 ``whole_rom_checksum: unknown``。

用法：
    python3 scripts/build.py                        # 只构建 identity（应等于基线 SHA256）
    python3 scripts/build.py --all                  # 启用所有补丁（含实验性）
    python3 scripts/build.py --enable vbios-oem-string
    python3 scripts/build.py --no-fl1               # 只出 .rom
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import struct
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bcpvpd import pack_fl1  # noqa: E402
from bios_analyzer import MODULE_HEADER_LEN, checksum8, enumerate_bcp_modules  # noqa: E402

# ---- 整片校验（本仓库实测结论，见 docs/FLASHING.md） ----
# 标准校验：前 8 KB 的字节和 mod 256 == 0，校验字节在 0x1FFF
#            （官方 ROM 与 FL1 解压镜像的该区差异 5817 B，但两者都满足，已双样本验证）
# 扩展校验：PHLASH16 会打印 "Extended checksum starts at %lx"，
#            [0x2000, 0x7B000) 的 32 位小端累加 == 0。
#
# 为什么认定 0x691C4 就是"余额吸收字段"（比 round 4 强得多的证据）：
#   romexec0.ROM 里有个 Phoenix 结构  "EXTD" + u32 + u32(0)   @0x691C0
#   对**两个官方样本**（官方 ROM、FL1 解压镜像）都成立：
#       EXTD值(0x691C4) == -(区间其余部分的 32 位累加)
#   也就是"该字段的定义 = 让整个区间和到 0 的那点差额"。所以补丁改动了区间内容后，
#   把差额补回这个字段，正好恢复两个官方样本都满足的那条不变式。
#   仍未验证的是"PHLASH16 是否真的检查它"（无法离线证明），因此 manifest 里
#   verified=false；但修正是默认开启的 —— 不修就等于主动留一个已知不一致。
#   0x691C4 位于未压缩的 romexec0.ROM，原位可改（代码里有压缩模块守卫）。
HEADER_CHK_RANGE = (0x0000, 0x2000)
HEADER_CHK_BYTE = 0x1FFF
EXT_CHK_RANGE = (0x2000, 0x7B000)
EXTD_VALUE_OFF = 0x691C4
from inject_module import inject as inject_module  # noqa: E402
from module_tool import plaintext_of, replace_module, verify  # noqa: E402
from patch_tools import ACPI_SIGS, find_oproms, locate_offset  # noqa: E402

BASELINE_NAME = "IBM-1EET73WW(1.19).rom"
BASELINE_SHA256 = "70f33fac79b4c436d1df8bb9a841ea577f18f497667d013aa94b6ed80c564903"
FL1_NAME = "$0182000.FL1"
TARGET_SIZE = 524288
REPO = Path(__file__).resolve().parent.parent


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def find_acpi_tables(image: bytes) -> list[tuple[int, int]]:
    """返回 (offset, length) 列表：ACPI 表头 + 长度字段合法 + 校验和为 0。"""
    found: list[tuple[int, int]] = []
    for sig in ACPI_SIGS:
        start = 0
        while True:
            idx = image.find(sig, start)
            start = idx + 1
            if idx == -1:
                break
            if idx in {o for o, _ in found}:
                continue
            if idx + 36 > len(image):
                continue
            length = struct.unpack_from("<I", image, idx + 4)[0]
            if 36 <= length <= 65536 and idx + length <= len(image):
                table = image[idx:idx + length]
                oem = table[10:16]
                if all(32 <= b < 127 for b in oem):  # 真实表头才会带可打印 OEM ID
                    found.append((idx, length))
    return sorted(found)


def fix_touched_checksums(image: bytearray, changed: list[tuple[int, int]],
                          oproms: list[tuple[int, int]],
                          acpi: list[tuple[int, int]]) -> list[dict]:
    """只修**基线里已确认存在**的 Option ROM / ACPI 表的校验和。

    必须用基线快照，不能在改过的镜像上重新扫描：压缩模块的随机字节里也会
    出现 `SSDT`/`55 AA` 之类的"表头"，误修会把压缩流改坏（实测踩过）。
    """
    log: list[dict] = []
    for off, size in oproms:
        if any(lo < off + size and off < hi for lo, hi in changed) and checksum8(bytes(image[off:off + size])):
            before = checksum8(bytes(image[off:off + size]))
            image[off + size - 1] = (-(before - image[off + size - 1])) & 0xFF
            log.append({"kind": "OptionROM", "offset": hex(off), "size": size,
                        "sum8_before": before, "sum8_after": checksum8(bytes(image[off:off + size]))})
    for off, size in acpi:
        if any(lo < off + size and off < hi for lo, hi in changed) and checksum8(bytes(image[off:off + size])):
            before = checksum8(bytes(image[off:off + size]))
            image[off + 9] = (-(before - image[off + 9])) & 0xFF
            log.append({"kind": "ACPI", "offset": hex(off), "size": size,
                        "sum8_before": before, "sum8_after": checksum8(bytes(image[off:off + size]))})
    return log


def standard_checksum_sum(image: bytes) -> int:
    """前 8 KB 字节和 mod 256（==0 表示标准校验通过）。"""
    return sum(image[HEADER_CHK_RANGE[0]:HEADER_CHK_RANGE[1]]) & 0xFF


def fix_standard_checksum(image: bytearray) -> int:
    """把 0x1FFF 的校验字节调回使前 8 KB 字节和为 0，返回修正量。"""
    delta = standard_checksum_sum(bytes(image))
    if delta:
        image[HEADER_CHK_BYTE] = (image[HEADER_CHK_BYTE] - delta) & 0xFF
    return delta


def extended_checksum_sum(image: bytes) -> int:
    """[0x2000, 0x7B000) 的 32 位小端累加（官方镜像为 0）。"""
    start, end = EXT_CHK_RANGE
    n = (end - start) // 4
    return sum(struct.unpack_from("<%dI" % n, image, start)) & 0xFFFFFFFF


def fix_extended_checksum(image: bytearray) -> int:
    """把差额补进 EXTD 数值字段（该字段 = 让区间和到 0 的余额，见文件头注释）。"""
    delta = extended_checksum_sum(bytes(image))
    if delta:
        loc = locate_offset(enumerate_bcp_modules(bytes(image)), EXTD_VALUE_OFF)
        if loc.get("module") and not loc.get("patchable_in_place"):
            raise SystemExit(f"[!] EXTD 字段 0x{EXTD_VALUE_OFF:05X} 落在压缩模块 "
                             f"{loc['module']} 内，不能直接改")
        cur = struct.unpack_from("<I", image, EXTD_VALUE_OFF)[0]
        struct.pack_into("<I", image, EXTD_VALUE_OFF, (cur - delta) & 0xFFFFFFFF)
    return delta


def guard_compressed(image: bytes, offset: int, length: int) -> str | None:
    loc = locate_offset(enumerate_bcp_modules(image), offset)
    if loc.get("module") and not loc.get("patchable_in_place"):
        return (f"0x{offset:05X}+{length} 落在压缩模块 {loc['module']} 内，"
                f"必须改用 type=module 走解压→改→重放流程")
    return None


def apply_bytes_patch(image: bytearray, patch: dict) -> tuple[bytes, list[dict]]:
    changed: list[dict] = []
    ranges: list[tuple[int, int]] = []
    for item in patch.get("patches", []):
        off = int(item["offset"], 0) if isinstance(item["offset"], str) else int(item["offset"])
        expect = bytes.fromhex(item["expect"]) if item.get("expect") else None
        repl = bytes.fromhex(item["replace"])
        if off + len(repl) > len(image):
            raise SystemExit(f"[{patch['id']}] 偏移 0x{off:X} 越界")
        problem = guard_compressed(bytes(image), off, len(repl))
        if problem:
            raise SystemExit(f"[{patch['id']}] {problem}")
        actual = bytes(image[off:off + len(repl)])
        if expect is not None and actual != expect:
            raise SystemExit(
                f"[{patch['id']}] 0x{off:05X} 期望 {expect.hex()} 实际 {actual.hex()}（基线不匹配？）")
        image[off:off + len(repl)] = repl
        ranges.append((off, off + len(repl)))
        changed.append({"offset": hex(off), "before": actual.hex(), "after": repl.hex()})
    return bytes(image), changed, ranges


def apply_module_patch(image: bytes, patch: dict) -> tuple[bytes, dict]:
    mods = enumerate_bcp_modules(image)
    mod = next((m for m in mods
                if patch["module"] in (m.get("unique_name"), m["name"], m["offset_hex"])), None)
    if mod is None:
        raise SystemExit(f"[{patch['id']}] 未找到模块 {patch['module']}；"
                         f"可用: {', '.join(m['unique_name'] for m in mods)}")
    if "replace_with_file" in patch:
        src = Path(patch["replace_with_file"])
        if not src.is_file():
            raise SystemExit(f"[{patch['id']}] 找不到替换文件 {src}（先跑 "
                             f"python3 scripts/bmp_tool.py gen {src} ... 或用 fetch 脚本取）")
        plain = bytearray(src.read_bytes())
        edits_log = [{"replace_whole_plaintext": str(src), "size": len(plain),
                      "sha256": sha256(bytes(plain))}]
    else:
        plain = bytearray(plaintext_of(image, mod))
        edits_log = []
    for edit in ([] if "replace_with_file" in patch else patch.get("edits", [])):
        if "find_hex" in edit:
            needle = bytes.fromhex(edit["find_hex"])
            repl = bytes.fromhex(edit["replace_hex"])
            count = plain.count(needle)
            if count != 1:
                raise SystemExit(f"[{patch['id']}] find_hex 匹配 {count} 次（要求恰好 1 次）: {edit['find_hex']}")
            pos = bytes(plain).find(needle)
            plain[pos:pos + len(needle)] = repl
            edits_log.append({"find": edit["find_hex"], "at": hex(pos), "replace": edit["replace_hex"]})
        else:
            off = int(edit["offset"], 0) if isinstance(edit["offset"], str) else int(edit["offset"])
            repl = bytes.fromhex(edit["replace"])
            actual = bytes(plain[off:off + len(repl)])
            if "expect" in edit and actual != bytes.fromhex(edit["expect"]):
                raise SystemExit(f"[{patch['id']}] 模块内 0x{off:X} 期望 {edit['expect']} 实际 {actual.hex()}")
            plain[off:off + len(repl)] = repl
            edits_log.append({"offset_in_module": hex(off), "before": actual.hex(), "after": repl.hex()})
    if patch.get("require_same_length") and len(plain) != mod["expanded_len"]:
        raise SystemExit(
            f"[{patch['id']}] 明文长度必须不变（{mod['expanded_len']} B），实际 {len(plain)} B —— "
            "字符串表是按模块内偏移引用的，插删字节会让所有引用错位")
    new_image, meta = replace_module(image, patch["module"], bytes(plain), None,
                                     compression=patch.get("compression", "lh5"))
    meta["edits"] = edits_log
    return new_image, meta


def main() -> int:
    ap = argparse.ArgumentParser(description="ThinkPad A30 BIOS reproducible builder")
    ap.add_argument("--baseline", default=BASELINE_NAME)
    ap.add_argument("--patches", default="patches")
    ap.add_argument("--out", default="dist")
    ap.add_argument("--fl1-header", default=FL1_NAME)
    ap.add_argument("--fix-extended", dest="fix_extended", action="store_true", default=True,
                    help="修正扩展校验和（默认开启：把差额补进 EXTD 数值字段）")
    ap.add_argument("--no-fix-extended", dest="fix_extended", action="store_false",
                    help="不修正扩展校验和（只报告；用于对照实验）")
    ap.add_argument("--no-fl1", action="store_true")
    ap.add_argument("--enable", action="append", default=[], help="只启用指定 id（可多次）")
    ap.add_argument("--all", action="store_true", help="启用所有补丁（含实验项）")
    ap.add_argument("--release", action="store_true",
                    help="只构建 patch 里标了 \"release\": true 的补丁（发布集）")
    ap.add_argument("--preset", default=None,
                    help="按 presets/<name>.json 里列出的补丁集构建（如 modern）")
    ap.add_argument("--tag", default=None, help="构建名，默认按启用的补丁自动生成")
    args = ap.parse_args()

    base_path = Path(args.baseline)
    if not base_path.is_file():
        print(f"[-] 找不到基线 {base_path}")
        return 1
    base = base_path.read_bytes()
    base_sha = sha256(base)
    print(f"[*] 基线: {base_path} ({len(base)} B, SHA256 {base_sha[:16]}…)")
    if base_path.name == BASELINE_NAME and base_sha != BASELINE_SHA256:
        print("[!] 警告: 基线 SHA256 与仓库记录的官方值不一致，构建结果不可与官方镜像比较")

    patch_dir = Path(args.patches)
    files = sorted(patch_dir.glob("*.json")) if patch_dir.is_dir() else []
    patches = []
    for f in files:
        data = json.loads(f.read_text(encoding="utf-8"))
        data["_file"] = str(f)
        patches.append(data)
    print(f"[*] 发现 {len(patches)} 个补丁定义")

    preset_ids = None
    if args.preset:
        preset_path = REPO / "presets" / f"{args.preset}.json"
        if not preset_path.is_file():
            raise SystemExit(f"[!] 找不到预设 {preset_path}")
        preset_ids = json.loads(preset_path.read_text(encoding="utf-8"))["patches"]
        known = {p["id"] for p in patches}
        missing = [i for i in preset_ids if i not in known]
        if missing:
            raise SystemExit(f"[!] 预设 {args.preset} 引用了不存在的补丁: {missing}")
        print(f"[*] 预设 {args.preset}: {len(preset_ids)} 个补丁 {preset_ids}")

    selected = []
    for p in patches:
        if preset_ids is not None:
            if p["id"] in preset_ids:
                selected.append(p)
        elif args.release:
            if p.get("release"):
                selected.append(p)
        elif args.all:
            if p.get("requires_blob") and not (REPO / p["blob"]).is_file():
                print(f"[*] 跳过 {p['id']}：需要外部 blob {p['blob']}（--all 不强制）")
                continue
            selected.append(p)
        elif args.enable:
            if p["id"] in args.enable:
                selected.append(p)
        elif p.get("enabled"):
            selected.append(p)

    base_oproms = [(o["offset"], o["size"]) for o in find_oproms(base)]
    base_acpi = find_acpi_tables(base)
    print(f"[*] 基线内已确认: Option ROM {[hex(o) for o, _ in base_oproms]}，"
          f"ACPI 表 {[(hex(o), n) for o, n in base_acpi]}")

    image = base
    applied = []
    for p in selected:
        kind = p.get("type", "none")
        print(f"[*] 应用 {p['id']} (type={kind}) …")
        if kind == "bytes":
            image, changed, ranges = apply_bytes_patch(bytearray(image), p)
            fix_log = []
            if "auto" in p.get("fixups", []):
                buf = bytearray(image)
                fix_log = fix_touched_checksums(buf, ranges, base_oproms, base_acpi)
                image = bytes(buf)
            applied.append({"id": p["id"], "type": kind, "description": p.get("description"),
                            "changed": changed, "checksum_fixups": fix_log,
                            "notes": p.get("notes")})
        elif kind == "module":
            image, meta = apply_module_patch(image, p)
            applied.append({"id": p["id"], "type": kind, "description": p.get("description"),
                            "module_meta": meta, "notes": p.get("notes")})
        elif kind == "inject":
            blob_path = Path(p["blob"])
            if not blob_path.is_file():
                raise SystemExit(f"[{p['id']}] 找不到要注入的文件 {blob_path}")
            image, meta = inject_module(
                image, blob_path.read_bytes(),
                type_char=p.get("module_type", "R"),
                module_id=p.get("module_id"),
                at=int(p["at"], 0) if p.get("at") else None,
                load_segment=int(p.get("load_segment", "0x0"), 0),
                load_offset=int(p.get("load_offset", "0x0"), 0),
                chain=p.get("chain", True))
            applied.append({"id": p["id"], "type": kind, "description": p.get("description"),
                            "inject_meta": meta, "notes": p.get("notes")})
        else:
            applied.append({"id": p["id"], "type": "none", "description": p.get("description")})

    # ---- 整片校验和 ----
    chk_standard = standard_checksum_sum(image)
    chk_extended = extended_checksum_sum(image)
    chk_actions = []
    if chk_standard and any(lo < HEADER_CHK_RANGE[1] and HEADER_CHK_RANGE[0] < hi
                            for a in applied for r in a.get("changed", []) for lo, hi in [(r["offset"], r["offset"] + r["length"])]):
        buf = bytearray(image)
        delta = fix_standard_checksum(buf)
        image = bytes(buf)
        chk_actions.append({"kind": "standard", "adjusted_byte": hex(HEADER_CHK_BYTE),
                            "delta": delta, "sum_after": standard_checksum_sum(image)})
        chk_standard = standard_checksum_sum(image)
        print(f"[*] 标准校验和: 0x1FFF 修正 0x{delta:02X} → sum8={chk_standard}")
    if chk_extended and args.fix_extended:
        buf = bytearray(image)
        delta = fix_extended_checksum(buf)
        image = bytes(buf)
        chk_actions.append({"kind": "extended", "field": hex(EXTD_VALUE_OFF),
                            "delta": hex(delta), "sum_after": extended_checksum_sum(image),
                            "verified": False,
                            "why": "该字段 == -(区间其余部分之和)，两个官方样本都成立；"
                                   "flasher 是否检查未验证"})
        chk_extended = extended_checksum_sum(image)
        print(f"[*] 扩展校验和: EXTD(0x{EXTD_VALUE_OFF:X}) 补差额 0x{delta:08X} → sum32={chk_extended}")

    tag = args.tag or (args.preset or ("baseline" if not applied else "+".join(p["id"] for p in applied)))
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    rom_path = out_dir / f"1EET73WW-{tag}.rom"
    rom_path.write_bytes(image)

    # ---- 验证 ----
    base_count = len(enumerate_bcp_modules(base))
    extra = sum(1 for a in applied if a.get("type") == "inject")
    ver = verify(image, verbose=True, expect_modules=base_count + extra)
    mods_after = enumerate_bcp_modules(image)
    mods_before = enumerate_bcp_modules(base)
    before_plain = {}
    for m in mods_before:
        try:
            before_plain[m["unique_name"]] = sha256(plaintext_of(base, m))
        except Exception:  # noqa: BLE001
            before_plain[m["name"]] = None
    module_changes = []
    for m in mods_after:
        try:
            digest = sha256(plaintext_of(image, m))
        except Exception:  # noqa: BLE001
            digest = None
        if before_plain.get(m["unique_name"]) != digest:
            module_changes.append({"module": m["unique_name"], "new_offset": m["offset_hex"],
                                   "compression": m["compression"], "sha256": digest})

    oproms = [{"offset": hex(o["offset"]), "size": o["size"], "sum8": o["checksum8"]}
              for o in find_oproms(image)]
    acpi = [{"offset": hex(o), "size": n, "sum8": checksum8(image[o:o + n])}
            for o, n in find_acpi_tables(image)]
    identity = sha256(image) == base_sha

    fl1_meta = None
    fl1_path = None
    if not args.no_fl1:
        header_src = Path(args.fl1_header)
        if header_src.is_file():
            header = header_src.read_bytes()
            trailer = b""
            trailer_note = None
            fl1_image = image
            boot_note = "整片用本仓库构建的镜像（未取原厂 FL1 的 0~0x2000 区）"
            try:
                from bcpvpd import unpack_fl1

                ref_image, _ = unpack_fl1(header)
                if len(ref_image) > TARGET_SIZE:
                    trailer = ref_image[TARGET_SIZE:]
                    trailer_note = (
                        f"沿用原厂 FL1 解压后 0x80000 之后的 {len(trailer)} B 附加数据表"
                        "（ZQDS/ZFLPF 等，原样复制）"
                    )
                # 原厂 FL1 解压镜像与官方 ROM 只差 [0,0x2000) 这一块（5817 B）：
                # 那是 FL1 自己的引导块头部变体。因此 FL1 里沿用原厂那 8 KB，
                # 只把 0x2000 以上换成我们构建的镜像 —— 这样生成的 FL1 与原厂 FL1
                # 的差异**恰好等于**补丁本身，不多改一个字节。
                if len(ref_image) >= HEADER_CHK_RANGE[1]:
                    fl1_image = ref_image[:HEADER_CHK_RANGE[1]] + image[HEADER_CHK_RANGE[1]:]
                    boot_note = ("沿用原厂 FL1 的 [0,0x2000) 引导块区，"
                                 "0x2000 以上用构建镜像（与原厂 FL1 的差异恰好等于补丁）")
            except Exception as exc:  # noqa: BLE001
                trailer_note = f"附加表提取失败: {exc}"
            container, meta = pack_fl1(fl1_image + trailer, header[:0x52])
            meta["boot_block_note"] = boot_note
            meta["trailer_bytes"] = len(trailer)
            meta["trailer_note"] = trailer_note
            fl1_path = out_dir / f"1EET73WW-{tag}.FL1"
            fl1_path.write_bytes(container)
            fl1_meta = meta
            print(f"[+] FL1 容器: {fl1_path} ({meta['container_size']} B, 回读一致)")
        else:
            print(f"[!] 找不到 FL1 头部来源 {header_src}，跳过 .FL1 打包")

    manifest = {
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "tag": tag,
        "baseline": {"file": str(base_path), "size": len(base), "sha256": base_sha},
        "output": {
            "rom": str(rom_path),
            "rom_size": len(image),
            "rom_sha256": sha256(image),
            "fl1": str(fl1_path) if fl1_path else None,
            "fl1_meta": fl1_meta,
            "identical_to_baseline": identity,
        },
        "patches": applied,
        "verification": {
            "module_count": ver["modules"],
            "chain_heads": ver["chain_heads"],
            "chains": ver["chains"],
            "problems": ver["problems"],
            "ok": ver["ok"],
        },
        "module_changes": module_changes,
        "checksums": {
            "option_roms": oproms,
            "acpi_tables": acpi,
            "standard": {
                "range": [hex(HEADER_CHK_RANGE[0]), hex(HEADER_CHK_RANGE[1])],
                "checksum_byte": hex(HEADER_CHK_BYTE),
                "sum8": chk_standard,
                "ok": chk_standard == 0,
                "confidence": "verified (official ROM 与 FL1 解压镜像双样本)",
            },
            "extended": {
                "range": [hex(EXT_CHK_RANGE[0]), hex(EXT_CHK_RANGE[1])],
                "sum32": chk_extended,
                "ok": chk_extended == 0,
                "field": hex(EXTD_VALUE_OFF),
                "confidence": ("strong inference —— 两个官方样本都满足 "
                               "sum32==0 且 EXTD 值 == -(其余部分之和)；"
                               "但\"flasher 是否检查\"无法离线证明"),
            },
            "fix_actions": chk_actions,
            "whole_rom_note": (
                "标准校验已实测：[0x0,0x2000) 字节和==0，校验字节在 0x1FFF；"
                "扩展校验按 [0x2000,0x7B000) 的 32 位累加==0 处理，可调字段假定为 EXTD 数值；"
                "PHLASH16 的 /CS 会做这两项检查且发生在编程之前（失败=安全中止）。"
                "详见 docs/FLASHING.md。"
            ),
        },
        "flashable": False,
        "flashable_reason": (
            "无 A30 实机验证；扩展校验的『可调字段』仍是假设。"
            "按 docs/FLASHING.md 的风险分级操作：先用官方危机恢复盘确认能刷回去，"
            "再刷本仓库镜像；/CS 校验失败属安全中止，可去掉 /cs 重刷。"
        ),
    }
    manifest_path = out_dir / f"1EET73WW-{tag}.manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")

    print()
    print(f"[+] ROM:      {rom_path} ({len(image)} B, SHA256 {sha256(image)[:16]}…)")
    print(f"[+] manifest: {manifest_path}")
    if identity:
        print("[+] identity 校验通过：构建结果与基线逐字节相同")
    else:
        print(f"[*] 与基线不同：{len(module_changes)} 个模块变化")
    print(f"[*] Option ROM 校验和: {[(o['offset'], o['sum8']) for o in oproms]}")
    print(f"[*] ACPI 校验和: {[(o['offset'], o['sum8']) for o in acpi]}")
    print(f"[*] 标准校验和(0x0-0x2000): sum8={chk_standard} "
          f"{'OK' if chk_standard == 0 else 'FAIL'}")
    print(f"[*] 扩展校验和(0x2000-0x7B000): sum32=0x{chk_extended:08X} "
          f"{'OK' if chk_extended == 0 else 'FAIL（去掉 --no-fix-extended 即可修正 EXTD）'}")
    return 0 if ver["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
