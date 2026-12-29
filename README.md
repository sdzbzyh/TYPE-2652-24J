# TYPE-2652-24J

IBM ThinkPad **TYPE-2652-24J**（A30/A31 系列）BIOS / EC 固件仓库，包含原厂固件镜像与只读分析/提取工具。

## 原始文件（保持未改动）

- `IBM-1EET73WW(1.19).rom` — 512 KB 完整 PhoenixBIOS 4.0 Release 6.0 镜像（`1EET73WW` v1.19，2006-10-16）
- `$0182000.FL1` — `BCPVPD` 封装的 BIOS 更新镜像（439,400 B）
- `$0182000.FL2` — Motorola S-Record 格式的 EC 固件（`1EHT20WW`，解码为 128 KB）
- `1euj16us.exe` — Windows PE x86 官方自解压更新包（978,024 B）

## 工具与文档

### `scripts/` — 纯 Python 解包 / 补丁套件（无外部二进制依赖）

- `scripts/bcpvpd.py` — 解 `BCPVPD`(`.FL1`)：头部 `0x52` 起是 Phoenix LZSS 流，解出 526,726 B 完整镜像
- `scripts/lh5.py` — LHA `-lh5-` 解压器（27/35 个 BCP 模块是压缩的）
- `scripts/bios_analyzer.py` — 清洗 → 解压全部 35 个 BCP 模块 → 抽 Option ROM / ACPI → 关键字 + INT 13h 反汇编 → JSON 报告
- `scripts/find_1802.py` — 1802 / MiniPCI 白名单定位（错误码文本、PCI ID 表、PCI 配置访问点）
- `scripts/patch_tools.py` — 结构/校验和总览、偏移→模块定位、安全打补丁、表校验和重算
- `docs/BIOS_MOD_GUIDE.md` — 实测固件结构、可改/不可改区域、校验和体系与验证阶梯

```bash
python3 scripts/bcpvpd.py '$0182000.FL1' output/fl1/A30_from_FL1.bin --compare 'IBM-1EET73WW(1.19).rom'
python3 scripts/bios_analyzer.py 'IBM-1EET73WW(1.19).rom' output/rom
python3 scripts/find_1802.py 'IBM-1EET73WW(1.19).rom' output/whitelist
python3 scripts/patch_tools.py inspect 'IBM-1EET73WW(1.19).rom'
```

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
