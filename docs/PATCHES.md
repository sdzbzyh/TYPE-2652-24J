# 补丁清单与原理（面向"我要不要刷"的读者）

> 简版表格见 `patches/README.md`。本文解释**每个补丁到底动了什么、为什么安全、
> 怎么自己复核**。风险分级沿用 `docs/FLASHING.md`（R0–R4）。

刷之前请先读 `docs/FLASHING.md`：**所有镜像都还没在 A30 实机上验证过**，
但回滚路径（官方危机恢复盘）是可复现的。

---

## 0. 怎么自己复核一个镜像

```bash
python3 scripts/build.py --release                # 生成 dist/1EET73WW-release.rom
python3 scripts/module_tool.py verify dist/1EET73WW-release.rom    # 链 35/35、模块可解压
python3 scripts/patch_tools.py inspect dist/1EET73WW-release.rom   # 结构/校验和总览
python3 scripts/bcpvpd.py dist/1EET73WW-release.FL1 /tmp/x.bin     # FL1 能回读
python3 scripts/diff_report.py /tmp/oem.bin /tmp/x.bin             # 差异段标注到模块
cat dist/1EET73WW-release.manifest.json                            # 逐字节 before/after
```

另外每次构建都会自动维护两项整片校验（见 `docs/FLASHING.md`）：
标准校验 `sum8[0,0x2000)==0`（`0x1FFF`）、扩展校验 `sum32[0x2000,0x7B000)==0`
（差额补进 `romexec0.ROM` 里 `EXTD` 结构的 `0x691C4`）。

manifest 里每个补丁都会记录：改了哪个模块、改了明文哪几个字节（before/after hex）、
新偏移、压缩方式、腾出/占用了多少空间、以及所有校验和状态。

---

## 1. `identity` —— 构建链路自证（R0）

空补丁。它存在的意义是：**用同一套代码重建官方镜像，SHA256 必须逐字节相同**。
一旦哪天这条不成立，说明工具链自己出了问题，后面所有补丁的结论都不可信。

```
官方 IBM-1EET73WW(1.19).rom  SHA256 70f33fac79b4c436d1df8bb9a841ea577f18f497667d013aa94b6ed80c564903
dist/1EET73WW-identity.rom   SHA256 70f33fac79b4c436d1df8bb9a841ea577f18f497667d013aa94b6ed80c564903
```

---

## 2. `vbios-oem-string` —— 换掉 ATI VBIOS 里的 OEM 标识（R1）

* 目标：ROM `0x4ECF7`，位于未压缩的 `oprom0`（ATI VBIOS，从 `0x4EC05` 起 70,656 B）。
* 改动：`lxibm.ven`（12 B）→ `type2652j`（12 B），**等长**。
* 为什么安全：`oprom0` 是 `Compression = 0` 的未压缩区；改完自动重算该 Option ROM
  的末尾校验字节，使整块 `sum8 == 0`（PCI Option ROM 的硬要求）。
* 影响面：只是 VBIOS 里的 OEM 字符串（某些驱动/`ATICIM` 会显示），
  不碰任何初始化代码、时序、显存配置。

---

## 3. `strings0-banner` —— 改一条 POST 文案（R1 + R3）

* 目标：`strings0.ROM` 明文 `0x1587` 的 `FOR EVALUATION ONLY. NOT FOR RESALE.`（36 B）。
* 改动：等长替换成 `Unofficial community build (Arena)`（补空格凑满 36 B）。
* **为什么必须等长**：`strings0` 是 `STRPACK-BIOS` 字符串表，`setup0`/`template0`/
  `bioscode*` 都按**模块内偏移**引用它；插删字节会让所有后续字符串错位。
  补丁里用 `"require_same_length": true` 硬校验。
* 压缩处理：明文改完后用本仓库的 `-lh5-` 编码器重新压缩，压完 **10,955 B < 原槽位
  10,996 B**，于是**原位写回**（模块表 / `previous` 链一个字节都不动），还顺带省了 41 B。
* 影响面：一条字符串。

---

## 4. `boot-logo` —— 换开机画面（R1 + R3，**未上机验证**）

* 目标：`logo9.ROM`（268×180 8bpp BMP，49,318 B）—— 就是 POST 时那张
  "IBM ThinkPad" 三色条纹画面（已把原图导出来确认过）。
* 换成 `blobs/logo9-268x180.bmp`（`scripts/bmp_tool.py gen --style mark` 生成的
  深蓝渐变 + 几何 A 标记），**同尺寸同 bpp**，明文长度也是 49,318 B。
* 压缩结果：1,245 B（渐变很吃 LZ），比原 4,499 B 小很多 → **原位写回**，腾出 3,254 B。
* 为什么标"未上机"：结构合法（`bmp_tool check` 通过）不代表 BIOS 一定按预期画；
  palette/抖动/显示位置只能上机看。确认之前**不进发布集**。
* 其余 `logo0..logo8` 是 `PG` 格式的 SETUP 小图标，`logo10/logo11` 是 272×36 / 244×27
  的文字条 —— 作用未确认，**没动**。

---

## 5. `acpi-kou-constant` —— SSDT 常量（demo，**不进发布集**）

* 目标：ROM `0x71FFC`，属于未压缩的 `acpi2.ROM`（TP-SSDT2），
  是 `Method(KOU1/KOU2){Return(0x64)}` 里那个返回值。
* 改动：`0x64` → `0x5F`，然后重算 ACPI 表校验和（第 9 字节）。
* 为什么是 demo：`KOU1/KOU2` 是联想自定义方法，语义（返回的是温度阈值？风扇档位？
  还是某个上限？）**没有用 `iasl` + 实机确认**，改数值没有明确收益。
  它的真正价值是证明"ACPI 表原地改 + 校验和重算"这条链路可用。

---

## 6. 微码：现在**不需要动**（重要结论）

`update0.ROM`（未压缩，`0x750A9`，10,256 B）是 Intel 微码容器，5 条标准 2048 B 更新
（步长 `0x801`），`scripts/microcode_tool.py list` 可以列出来：

| # | signature | platform | revision | date | 校验和 |
| - | --------- | -------- | -------- | ---- | ------ |
| 0 | `0x686` | `0x20` | `0x0B` | 2000-05-04 | `C25B0947` ✓ |
| 1 | `0x6B0` | `0x20` | `0x19` | 2001-01-29 | `7542A403` ✓ |
| 2 | `0x6B1` | `0x20` | `0x1D` | 2001-02-20 | `6D9B5661` ✓ |
| 3 | `0x68A` | `0x80` | `0x05` | 2000-12-07 | `B82BBBC1` ✓ |
| 4 | `0x6B4` | `0x20` | `0x02` | 2002-01-11 | `F512EC8F` ✓ |

对照社区微码库（platomav/CPUMicrocodes）的**文件名里的 PRD 码就是校验和**，
5 条**全部一一对应**，而且都是该 signature+platform 组合的**最新版本**：

```
cpu00686_plat20_ver0000000B_2000-05-04_PRD_C25B0947.bin
cpu006B0_plat20_ver00000019_2001-01-29_PRD_7542A403.bin
cpu006B1_plat20_ver0000001D_2001-02-20_PRD_6D9B5661.bin
cpu0068A_plat80_ver00000005_2000-12-07_PRD_B82BBBC1.bin
cpu006B4_plat20_ver00000002_2002-01-11_PRD_F512EC8F.bin
```

所以"升级微码"这个计划项**结论是：无事可做**。工具保留的用途是：

* `verify` —— 确认容器完好（2048 B 按小端 u32 求和 == 0）；
* `list` —— 判断某颗 CPU（CPUID + platform ID）到底会不会被更新；
* `replace` —— 如果将来出现更新的、或本镜像缺失的 platform 变体，按签名替换一条。

---

## 7. 明确不做（R4）

| 项目 | 原因 |
| --- | --- |
| boot block / 复位向量 / `/BBL` 刷写 | 软刷救不回 |
| `BBID` / `1EET73WW` 标识 | PHLASH16 会拒绝，危机盘也认不出 |
| ATI VBIOS 时序、显存配置 | 无验证手段 |
| CPU 电压 / 倍频 | 在 EC + 硬件层，BIOS 改不了 |
| EC 固件（`$0182000.FL2` / `1EHT20WW`） | 走 `ECTLUPTP.EXE` 另一条链路，失败后果不同 |
| 48-bit LBA / EDD 3.0 | 2001 年的 IDE 代码里没有这套结构，不是补丁能"加"的能力 |
