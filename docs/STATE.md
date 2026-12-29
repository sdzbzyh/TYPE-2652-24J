# 仓库当前状态 —— 从这里继续（唯一入口）

> **如果你只读一份文档，就读这份。** 它记录"现在到哪一步了、什么已经证明、什么还没、
> 下一步该做什么"。任何新会话/隔了几个月回来，读完这份就能接着干。
>
> 最后更新：round 5 结束时。对应提交见文末「版本与产物」。

---

## 1. 三十秒摘要

这是 **IBM ThinkPad A30（TYPE-2652-24J，PhoenixBIOS 4.0 R6 `1EET73WW` v1.19）** 的
纯 Python 固件工具链：解包 → 审计 → 可复现地打补丁 → 产出可刷镜像。

* **能做的事已经做到"软件层面能证明"的极限**：35 个模块全解包、LH5 编解码闭环、
  可复现构建、发布镜像逐字节可审计、63 项结构自检全绿、CI 两个 workflow 全绿。
* **剩下的全部卡在同一件事上：没有真实 A30 可验证**。所有镜像都只是"结构正确"，
  不是"验证过能用"（manifest 里 `flashable: false`）。
* **下一步只有三条路**：①拿真机按 `docs/VERIFICATION.md` 走一遍；
  ②拿编程器按 `docs/BIG_CHIP_PLAN.md` 做注入实验；③继续做纯软件的逆向
  （`setup0` 条目表）。

---

## 2. 三条命令回到工作状态

```bash
./build.sh                          # 自检 + 构建发布集 + 与原厂 FL1 差异审计（≈15 s）
python3 scripts/build.py --preset modern --tag modern   # 「完整现代化」镜像
python3 scripts/package_release.py --preset modern --name modern-1.0  # 打包成入库成品
python3 tests/test_pipeline.py      # 63 项结构自检（≈8 s）
python3 scripts/boot_env_report.py 'IBM-1EET73WW(1.19).rom'   # USB/PXE/启动设备清单
```

要求：Python 3.9+，无第三方依赖（capstone 可选，仅反汇编报告用）。
输入文件都在仓库根部：`IBM-1EET73WW(1.19).rom`、`$0182000.FL1`、`$0182000.FL2`、
`1euj16us.exe`。`dist/`、`output/` 被 gitignore，随时可重建。

---

## 3. 四象限：什么已经定了、什么还没有

### ✅ 已验证（可机械复现，不用真机）
| 结论 | 证据/命令 |
| --- | --- |
| 35 个 BCP 模块全部可解压，链 35/35 | `scripts/module_tool.py verify` |
| `-lh5-` 编码器闭环 27/27，总体积 100.1% | `scripts/lh5.py --selftest` |
| `identity` 构建与官方 ROM **SHA256 逐字节相同** | `build.py` + `tests/` |
| 标准校验 `sum8[0,0x2000)==0`（`0x1FFF`） | 两个官方样本都满足 |
| 扩展校验 `sum32[0x2000,0x7B000)==0`，余额字段 = `EXTD@0x691C4` | 该字段 == -(其余部分之和)，两个样本都成立 |
| `.FL1` 结构 = 8 KB 引导块变体 + BIOS + 2,438 B 附加表 | `bcpvpd.py` + `diff_report.py` |
| 开机画面 `logo9/10/11` 是标准 8bpp BMP，`0x436+w*h == 展开长度` | `bmp_tool.py check` |
| 微码 `update0` 是 Intel 容器（5×2048 B，步长 0x801，U32 和==0），**已是最新** | `microcode_tool.py list/verify` |
| 网络启动原生支持：Intel Boot Agent 4.0.22 / PXE 2.1（`8086:1031`） | `boot_env_report.py` |
| USB 只支持 **USB FDD**，无 USB-HDD/CD；只有 UHCI(1.1) | `boot_env_report.py` |
| 注入新模块在结构上可行（36 模块、链 2 条可遍历、校验和仍为 0） | `inject_module.py` / `patches/60-*` |
| 「完整现代化」镜像可构建：与官方只差 9 段/17,603 B，引导块区逐字节相同 | `--preset modern` + `tests/` `[7]` 段 |

### ❓ 未验证（需要真机或编程器）
| 事项 | 为什么没验证 | 怎么验证 |
| --- | --- | --- |
| 刷写链路能否接受自制 `.FL1` | 无机器 | `docs/VERIFICATION.md` 第 1–2 步 |
| 发布镜像上机表现（文案变化） | 无机器 | 同上第 3 步 |
| `EXTD` 余额字段是否被 PHLASH 检查 | 需要真刷写器 | 刷一次，看 `/cs` 是否通过 |
| 注入的选项 ROM 会不会被执行 | 需要真机 | `blobs/test-oprom-2k.bin` 实验（P1） |
| 开机画面替换效果 | 需要真机 | `--enable boot-logo` |
| `acpi-kou-constant` 的语义 | 需要 `iasl` + 真机 | 未做，保留为 demo |
| `setup0` 条目表（解锁隐藏项） | 逆向未完成 | `docs/MODERN_BOOT.md` §3 |
| 换 8 Mbit 芯片 + A/B 双镜像 | 需要编程器/硬件 | `docs/BIG_CHIP_PLAN.md` P4 |

### ⛔ 明确不做（有理由，别重复研究）
| 项目 | 原因 |
| --- | --- |
| 升级 CPU 微码 | 已是最新（社区库文件名里的 PRD 码一一吻合） |
| 1802 / MiniPCI 白名单补丁 | **A30 固件里没有 1802 白名单**（`find_1802.py` exit 2 是预期） |
| boot block / `BBID` / `1EET73WW` 标识改动 | 软刷救不回；PHLASH 与危机盘都认这些 |
| ATI VBIOS 时序 / CPU 倍频 / EC 固件 | 无验证手段 / 在硬件层 / 另一条链路 |
| coreboot | **coreboot 无 i830MP、无 ICH3(82801ca)**，Lenovo 主板最老是 T60(i945) |
| 48-bit LBA（靠原厂 IDE 代码） | 2001 年的 IDE 代码里没有 EDD 3.0 结构；要加只能注入 xTIDE |

---

## 4. 文件地图（想做什么 → 看哪里）

| 我想… | 看这里 |
| --- | --- |
| 拿到能刷的镜像 | `docs/RELEASE.md`（含哈希）→ `dist/1EET73WW-release.rom/.FL1` |
| 刷之前怎么保命、怎么回滚 | `docs/FLASHING.md` |
| 上机一步步怎么验 | `docs/VERIFICATION.md`（含记录表） |
| 每个补丁到底改了什么 | `docs/PATCHES.md` + `patches/README.md` |
| 固件结构、模块表、校验和体系 | `docs/BIOS_MOD_GUIDE.md` |
| 现代 U 盘 / 网络 / 设置项能不能做 | `docs/MODERN_BOOT.md` |
| 有编程器 / 换大芯片能做什么 | `docs/BIG_CHIP_PLAN.md` |
| 想要**已经打包好的成品** | `releases/modern-1.0/`（rom + FL1 + manifest + SHA256SUMS + README） |
| 想重新打包成品 | `python3 scripts/package_release.py --preset modern --name modern-1.0` |
| 想加新补丁 | `patches/*.json` + `patches/README.md`（字段说明与底线） |
| 想要"一次装全"的镜像 | `--preset modern`（见 `docs/RELEASE.md` §7） |
| 想在固件里加 USB 启动 | `--preset modern-usb` + `local/user-oprom.bin`（见 `docs/RELEASE.md` §8） |
| 想改工具 | `scripts/`（每个文件头部 docstring 都写了"为什么需要它"） |
| 早期（已被推翻的）评估 | `docs/ANALYSIS_AND_ROADMAP.md`（顶部有纠偏表） |

---

## 5. 工具清单（全部纯 Python）

| 文件 | 作用 |
| --- | --- |
| `scripts/bcpvpd.py` | `BCPVPD`/`.FL1` 解包与重打包（Phoenix LZSS） |
| `scripts/lh5.py` | LHA `-lh5-` 解码器 + 编码器（`--selftest` 闭环） |
| `scripts/bios_analyzer.py` | 模块枚举/解压、Option ROM、ACPI、反汇编报告 |
| `scripts/module_tool.py` | `list/free/extract/verify/replace`（原位重压缩优先，必要时搬移） |
| `scripts/inject_module.py` | **新增**：往空闲区注入新 BCP 模块并挂链（P1 实验） |
| `scripts/microcode_tool.py` | Intel 微码容器 `list/verify/extract/replace` |
| `scripts/bmp_tool.py` | 8bpp BMP 校验/生成/转换（开机画面） |
| `scripts/mk_test_oprom.py` | 生成 2 KB 测试选项 ROM（打印 `A30 INJECT OK`） |
| `scripts/diff_report.py` | 逐字节比较 + 差异段标注到模块（审计用） |
| `scripts/build.py` | 构建：`--release` / `--all` / `--enable <id>` / `--no-fix-extended` |
| `scripts/boot_env_report.py` | USB/PXE/启动设备清单的硬事实 |
| `scripts/checksum_probe.py` | 整片校验假设矩阵（已排除项留档） |
| `scripts/updater_extract.py` / `exepack.py` | 官方更新包解包、危机盘重建 |
| `tests/test_pipeline.py` | 63 项端到端结构自检 |

---

## 6. 补丁现状

| id | 默认 | 发布集 | 改什么 | 状态 |
| --- | --- | --- | --- | --- |
| `identity` | ✅ | ✅ | 空补丁（构建自证） | 已验证 |
| `vbios-oem-string` | 关 | ✅ | ATI VBIOS OEM 串 12 B + Option ROM 校验和 | 结构验证过，未上机 |
| `strings0-banner` | 关 | ✅ | 一条 POST 文案 36 B（重压缩原位写回） | 结构验证过，未上机 |
| `acpi-kou-constant` | 关 | ❌ | SSDT 常量 1 B + 表校验和 | demo，语义未确认 |
| `boot-logo` | 关 | ❌ | 整块替换 `logo9`（自绘 8bpp BMP） | 结构验证过，未上机 |
| `inject-test-oprom` | 关 | ❌ | **新增** oprom3 = 2 KB 测试 ROM | 结构验证过，未上机 |

`module_tool.verify` 现在只在显式给出期望模块数时才断言数量（注入会改变模块数）。

---

## 7. 下一步（按"需要什么条件"分组）

### A. 什么都不需要（纯软件，随时可做）
1. **`setup0` 条目表逆向**：先用 A31/R30 的 `setup0` 做跨机型差分，定位"可见位"。
   入口线索：`setup0` 以 `$INI` 开头；`strings0` 是 `STRPACK-BIOS`；31 项待解。
2. 把 `boot_env_report.py` 扩展成"启动路径图"（BBS 设备 → 段地址）。
3. 更多自检：给 `bcpvpd.py` 的 LZSS 编码器加"任意数据闭环"模糊测试。

### B. 需要真机（不需要编程器）
4. `docs/VERIFICATION.md` 第 0–3 步：危机盘 → 官方 FL1 空刷 → 自制容器 → 发布镜像。

### C. 需要编程器
5. **P0**：读原片 3 份 dump + 记录芯片 ID。
6. **P1**：刷 `--enable inject-test-oprom` 的镜像，看屏幕有没有 `A30 INJECT OK`。
7. **P2**：通了就注入 Plop（固件级 U 盘启动）。
8. **P4**：换 8 Mbit + 改 decode + A/B 双镜像。

---

## 8. 版本与产物

当前分支 `arena/f07fe61c-type-2652-24j`（合并后即 `main`）。
`dist/` 不入库，以下哈希可复现：

```
1EET73WW-identity.rom  524288 B  70f33fac79b4c436d1df8bb9a841ea577f18f497667d013aa94b6ed80c564903  (= 官方)
1EET73WW-release.rom   524288 B  0d70fde17d9225af44ee3029aea9a428e80928de1106b9d3d855be105d7d8ae1
1EET73WW-release.FL1   439392 B  159dcbe3ff0bf337a71c549a25b39a3ba42703472f679d0fa8446e484f2da974
1EET73WW-inject.rom    524288 B  fe10122c2512349095c3e731c398cfa1e7961c7e2c1b7563f87dbc7252c6d041
1EET73WW-modern.rom    524288 B  cb24a3a0b2cb44c1a2d57500a673099673ce5c15a9ad16cdc528d118917a33c1   ← 完整现代化
1EET73WW-modern.FL1    436187 B  46c63058097d90e7f5c8a3dc6466ffb30908bf0d43702173815db4e45a2b0157
```

复现：

```bash
python3 scripts/build.py --no-fl1                       # identity
python3 scripts/build.py --release --tag release        # 发布集
python3 scripts/build.py --enable inject-test-oprom --tag inject --no-fl1   # P1 实验镜像
python3 scripts/build.py --preset modern --tag modern                        # 完整现代化镜像
```

---

## 9. 约定（改这个仓库时请遵守）

1. **任何"未上机验证"的东西，manifest/文档里必须写明**，不能写成"已支持"；
2. 补丁默认 `enabled: false`，只有真正想要的才进 `release: true`；
3. 每次构建必须满足：`sum8==0`、`sum32==0`、模块链全遍历、`tests/test_pipeline.py` 全绿；
4. 新增二进制（blob）必须能由仓库内脚本重新生成（`mk_test_oprom.py` / `bmp_tool.py gen`）；
5. 只用 Python 标准库；外部工具（capstone）必须可选。
