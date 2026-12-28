# TYPE-2652-24J

IBM ThinkPad **TYPE-2652-24J**（A30/A31 系列）BIOS / EC 固件仓库，包含原厂固件镜像与只读分析/提取工具。

## 原始文件（保持未改动）

- `IBM-1EET73WW(1.19).rom` — 512 KB 完整 PhoenixBIOS 4.0 Release 6.0 镜像（`1EET73WW` v1.19，2006-10-16）
- `$0182000.FL1` — `BCPVPD` 封装的 BIOS 更新镜像（439,400 B）
- `$0182000.FL2` — Motorola S-Record 格式的 EC 固件（`1EHT20WW`，解码为 128 KB）
- `1euj16us.exe` — Windows PE x86 官方自解压更新包（978,024 B）

## 工具与文档

- `docs/ANALYSIS_AND_ROADMAP.md` — 固件结构解析与现代化改造路线图
- `tools/bios_analyzer.py` — 结构化分析全部 4 个二进制文件（支持 `--json`）
- `tools/extract_ec.py` — 带逐行校验和验证的 `$0182000.FL2` 解码脚本（默认输出到 `out/ec_1EHT20WW.bin`）
- `tools/rom_inspect.py` — 扫描 `IBM-1EET73WW(1.19).rom` 中的 `0xFF` / `0x00` 连续空隙，评估可用空间

```bash
python3 tools/bios_analyzer.py
python3 tools/extract_ec.py
python3 tools/rom_inspect.py --min-len 1024
```
