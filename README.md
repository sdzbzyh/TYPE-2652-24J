# TYPE-2652-24J

> **只想快速接手？** 读 [`docs/STATE.md`](docs/STATE.md)：当前到哪一步、
> 什么已验证、什么还没有、下一步做什么。


IBM ThinkPad **TYPE-2652-24J**（A30/A31 系列）BIOS / EC 固件仓库：**纯 Python 的解包 → 审计 → 打补丁 → 可复现构建**工具链，附原厂固件镜像与逐补丁验证记录。
> 当前状态、已验证/未验证边界、下一步：**`docs/STATE.md`**。

## 原始文件（保持未改动）

- `IBM-1EET73WW(1.19).rom` — 512 KB 完整 PhoenixBIOS 4.0 Release 6.0 镜像（`1EET73WW` v1.19，2006-10-16）
- `$0182000.FL1` — `BCPVPD` 封装的 BIOS 更新镜像（439,400 B）
- `$0182000.FL2` — Motorola S-Record 格式的 EC 固件（`1EHT20WW`，解码为 128 KB）
- `1euj16us.exe` — Windows PE x86 官方自解压更新包（978,024 B）

## 工具与文档

### `scripts/` — 纯 Python 解包 / 补丁套件（无外部二进制依赖）

- `scripts/bcpvpd.py` — 解 `BCPVPD`(`.FL1`)：头部 `0x52` 起是 Phoenix LZSS 流，解出 526,726 B 完整镜像
- `scripts/lh5.py` — LHA `-lh5-` **编码器 + 解码器**（27/35 个 BCP 模块是压缩的；`--selftest` 做闭环自检）
- `scripts/bios_analyzer.py` — 清洗 → 解压全部 35 个 BCP 模块 → 抽 Option ROM / ACPI → 关键字 + INT 13h 反汇编 → JSON 报告
- `scripts/find_1802.py` — 1802 / MiniPCI 白名单定位（错误码文本、PCI ID 表、PCI 配置访问点）
- `scripts/patch_tools.py` — 结构/校验和总览、偏移→模块定位、安全打补丁、表校验和重算
- `scripts/module_tool.py` — 模块表 `list`/`free`/`extract`/`verify`/`replace`（搬移模块到自由区并修 `previous` 链）
- `scripts/build.py` — 可复现构建：基线 + `patches/*.json` → `dist/*.rom` + `*.FL1` + manifest
- `scripts/checksum_probe.py` — 整片校验假设矩阵与已排除项留档
- `scripts/updater_extract.py` — 从 `1euj16us.exe` 解出官方刷写引擎和**危机恢复软盘镜像**
- `scripts/exepack.py` — Microsoft EXEPACK 解包器（分析官方 DOS 工具用）
- `scripts/diff_report.py` — 逐字节比较两个镜像，并把差异段标注到 BCP 模块上
- `scripts/microcode_tool.py` — Intel 微码容器（`update0`）解析/校验/替换（2048 B、步长 0x801、U32 和 == 0）
- `scripts/inject_module.py` — 往空闲区注入新 BCP 模块并挂链（P1 注入实验）
- `scripts/mk_test_oprom.py` — 生成 2 KB 测试选项 ROM（证明"注入的 ROM 会不会被执行"）
- `scripts/boot_env_report.py` — USB / PXE / 启动设备清单的硬事实报告（能不能现代启动）
- `scripts/bmp_tool.py` — 8bpp BMP 校验/生成/转换（开机画面就是 8bpp BMP，纯 Python 无 PIL）
- `docs/BIOS_MOD_GUIDE.md` — 实测固件结构、可改/不可改区域、校验和体系与验证阶梯
- `docs/RELEASE.md` — 发布镜像里到底有什么（哈希、逐字节差异、上机预期、回滚）
- `docs/PATCHES.md` — 逐个补丁的原理与复核方法
- `docs/STATE.md` — **仓库当前状态 / 从这里继续（唯一入口）**
- `docs/BIG_CHIP_PLAN.md` — 有编程器 / 可换大容量芯片之后：能做什么、值得做什么
- `docs/MODERN_BOOT.md` — 现代 U 盘 / 网络 / 设置项三大问题的可行性评估（含证据与做法）
- `docs/VERIFICATION.md` — **上机验证阶梯**（危机盘 → 官方空刷 → 自制容器 → 发布镜像）
- `docs/FLASHING.md` — **刷写与回滚手册**（风险分级 R0–R4、PHLASH16 开关、危机盘重建）

```bash
python3 scripts/bcpvpd.py '$0182000.FL1' output/fl1/A30_from_FL1.bin --compare 'IBM-1EET73WW(1.19).rom'
python3 scripts/bios_analyzer.py 'IBM-1EET73WW(1.19).rom' output/rom
python3 scripts/find_1802.py 'IBM-1EET73WW(1.19).rom' output/whitelist
python3 scripts/patch_tools.py inspect 'IBM-1EET73WW(1.19).rom'

# round 2：构建自制镜像（identity 构建与官方 ROM 逐字节一致）
python3 scripts/build.py                     # → dist/1EET73WW-identity.rom + .FL1 + manifest
python3 tests/test_pipeline.py                # 63 项结构自检（约 6 秒）
python3 scripts/build.py --preset modern       # 「完整现代化」镜像（5 个改造全装）
# 已打包好的成品在 releases/modern-1.0/（rom + FL1 + manifest + SHA256SUMS）
python3 scripts/build.py --release            # 保守发布集（release:true 的补丁）
python3 scripts/build.py --all --tag all      # 全部补丁（含实验项）
python3 scripts/module_tool.py verify dist/1EET73WW-identity.rom
```

### 已能改什么（round 2）

| 能力 | 状态 |
| --- | --- |
| `.FL1` 重新打包（LZSS 编码 + BCPVPD 容器） | ✅ 回读逐字节一致 |
| 未压缩区原地改（ATI VBIOS、`romexec*`、TP-SSDT）+ 校验和修复 | ✅ |
| 压缩模块**重压缩**（自研 `-lh5-` 编码器） | ✅ 27 个压缩模块闭环，体积 100.1% |
| 压缩模块改动（原位重压缩优先，放不下再搬移 + 修链） | ✅ `strings0` 横幅补丁**原位**写回（模块表/链未动） |
| **开机画面替换**（`logo9` = 268×180 8bpp BMP） | ✅ 可构建（重压缩到 1,245 B，原位写回），未上机验证 |
| **Intel 微码** | ✅ 容器已解析校验；**现役 5 条已是社区库最新版，无需升级** |
| 官方更新包/危机盘重建 | ✅ `updater_extract.py` |
| 标准校验和（`[0,0x2000)`，校验字节 `0x1FFF`） | ✅ 已实测，构建时自动检查/修正 |
| 扩展校验和（`[0x2000,0x7B000)` 32 位累加 = 0） | ⚠️ 假设，`--fix-extended` 可选 |

> ⚠️ 本仓库产出的镜像**尚未在 A30 实机上验证**（该机型不在 86Box/QEMU 支持列表里）。
> 刷写前请先按 `docs/FLASHING.md` 准备好官方危机恢复盘。

### `tools/` — 早期只读检查器

- `docs/ANALYSIS_AND_ROADMAP.md` — 固件结构解析与现代化改造路线图
- `tools/bios_analyzer.py` — 结构化分析全部 4 个二进制文件（支持 `--json`）
- `tools/extract_ec.py` — 带逐行校验和验证的 `$0182000.FL2` 解码脚本（默认输出到 `out/ec_1EHT20WW.bin`）
- `tools/rom_inspect.py` — 扫描 `IBM-1EET73WW(1.19).rom` 中的 `0xFF` / `0x00` 连续空隙，评估可用空间

> 结论速览：本固件**没有 1802 白名单**（那是 2003 年 T4x 一代才引入的），
> `.FL1` 不是"头部 + 512 KB"，35 个 BCP 模块用 LHA `-lh5-` 压缩。
> 细节见 `docs/BIOS_MOD_GUIDE.md` §1 与 §5。

```bash
python3 tools/bios_analyzer.py
python3 tools/extract_ec.py
python3 tools/rom_inspect.py --min-len 1024
```
