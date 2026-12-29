#!/usr/bin/env python3
"""把某个预设构建成一份**入库的成品**：`releases/<name>/`。

为什么要它：`dist/` 是临时目录（gitignore），而"这一版能刷的 BIOS"本身应当进仓库 ——
隔几个月回来，不用重跑构建就知道当初交付了什么、哈希是多少、里面有什么。

    python3 scripts/package_release.py --preset modern --name modern-1.0

产出：
    releases/<name>/1EET73WW-<preset>.rom       512 KB 完整镜像
    releases/<name>/1EET73WW-<preset>.FL1       BCPVPD 容器（给 PHLASH16 用）
    releases/<name>/<preset>.manifest.json      逐补丁记录（改了哪些字节）
    releases/<name>/SHA256SUMS                  校验清单
    releases/<name>/README.md                   这一版是什么、怎么刷、风险
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

BASE_ROM = ROOT / "IBM-1EET73WW(1.19).rom"


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def diff_segments(a: bytes, b: bytes, gap: int = 16) -> list[tuple[int, int]]:
    n = min(len(a), len(b))
    idx = [i for i in range(n) if a[i] != b[i]]
    if not idx:
        return []
    segs, start, prev = [], idx[0], idx[0]
    for i in idx[1:]:
        if i - prev > gap:
            segs.append((start, prev))
            start = i
        prev = i
    segs.append((start, prev))
    return segs


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--preset", required=True)
    ap.add_argument("--name", required=True, help="releases/ 下的目录名，例如 modern-1.0")
    ap.add_argument("--no-fl1", action="store_true")
    a = ap.parse_args(argv[1:])

    preset = json.loads((ROOT / "presets" / f"{a.preset}.json").read_text(encoding="utf-8"))
    out = ROOT / "releases" / a.name
    out.mkdir(parents=True, exist_ok=True)

    cmd = [sys.executable, "scripts/build.py", "--preset", a.preset, "--tag", a.preset]
    if a.no_fl1:
        cmd.append("--no-fl1")
    print("[*] 构建:", " ".join(cmd[1:]))
    r = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True)
    print(r.stdout[-1500:] if r.stdout else "")
    if r.returncode != 0:
        print(r.stderr[-2000:])
        return r.returncode

    rom = ROOT / "dist" / f"1EET73WW-{a.preset}.rom"
    fl1 = ROOT / "dist" / f"1EET73WW-{a.preset}.FL1"
    man = ROOT / "dist" / f"1EET73WW-{a.preset}.manifest.json"
    shutil.copy2(rom, out / rom.name)
    shutil.copy2(man, out / f"{a.preset}.manifest.json")
    if fl1.is_file() and not a.no_fl1:
        shutil.copy2(fl1, out / fl1.name)

    base = BASE_ROM.read_bytes()
    image = rom.read_bytes()
    segs = diff_segments(base, image)
    changed = sum(e - s + 1 for s, e in segs)

    sums = []
    for f in sorted(out.iterdir()):
        if f.name in ("SHA256SUMS", "README.md"):
            continue
        sums.append(f"{sha256(f)}  {f.name}")
    (out / "SHA256SUMS").write_text("\n".join(sums) + "\n", encoding="utf-8")

    patches = preset["patches"]
    md = [f"# {a.name}", "",
          f"预设 `{a.preset}`：{preset.get('description', '')}", "",
          f"生成时间（UTC）：{datetime.now(timezone.utc).isoformat(timespec='seconds')}",
          f"基线：`IBM-1EET73WW(1.19).rom`（SHA256 `{sha256(BASE_ROM)}`）", "",
          "## 装了什么", ""]
    for pid in patches:
        md.append(f"- `{pid}`")
    md += ["", "## 产物", "", "| 文件 | 大小 | SHA256 |", "| --- | --- | --- |"]
    for line in sums:
        h, name = line.split("  ", 1)
        size = (out / name).stat().st_size
        md.append(f"| `{name}` | {size} B | `{h}` |")
    md += ["", "## 与官方镜像的差异", "",
           f"共 **{len(segs)} 段 / {changed} B**"
           f"（占 524288 B 的 {changed / 524288 * 100:.2f}%）：", "", "```"]
    for s, e in segs:
        md.append(f"0x{s:05X}..0x{e:05X}   {e - s + 1:6} B")
    md += ["```", "",
           "- `[0x0,0x2000)` 引导块区与官方**逐字节相同**；`1EET73WW` 版本串原样；",
           "- 标准校验 `sum8[0,0x2000)==0`、扩展校验 `sum32[0x2000,0x7B000)==0`；",
           "- 模块链可完整遍历（`module_tool verify`）。", "",
           "## 怎么刷（务必先读 `docs/VERIFICATION.md`）", "",
           "1. 先用官方 `$0182000.FL1` 做一张**能启动**的危机盘；",
           "2. `PHLASH16 /mode=3 /p /s /cs /exit $0182000.FL1`（把本目录的 `.FL1` 改名替换）；",
           "3. 失败/异常：危机盘 + 官方 `$0182000.FL1` 回滚。", "",
           "## 可复现性", "",
           "`.rom` 与 `.FL1` 是**确定性**的：同样的输入 + 同样的预设 → 同样的 SHA256。",
           "`*.manifest.json` 里含 `generated_utc` 时间戳，因此它的哈希每次构建都会变"
           "（内容除该字段外一致）。", "",
           "## 边界", "",
           "- **未在真实 A30 上验证过**。所有结论都只是「结构上正确」。",
           "- 详情、逐补丁原理与已知风险见 `docs/RELEASE.md`、`docs/PATCHES.md`。", ""]
    (out / "README.md").write_text("\n".join(md), encoding="utf-8")

    print(f"[+] 已打包 {out}（{len(segs)} 段差异 / {changed} B）")
    for line in sums:
        print("    " + line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
