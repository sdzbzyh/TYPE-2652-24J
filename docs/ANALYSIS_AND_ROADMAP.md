# IBM ThinkPad TYPE-2652-24J (`1EET73WW` v1.19) 固件分析与现代化改造路线图

> **⚠️ 本文是最早期的评估（round 1），其中若干条已被后续实测推翻。当前结论请看：**
>
> | 本文说法 | 现在的事实 | 出处 |
> | --- | --- | --- |
> | "需用 PhoenixTool / PBE 解包" | 已自研纯 Python 解包器：35/35 模块、27 个 LH5 压缩模块可解可压 | `docs/BIOS_MOD_GUIDE.md` |
> | "需要检查是否有更新微码" | 已检查：**5 条全是社区库最新版，无可升级** | `docs/PATCHES.md` §6 |
> | "A30 可能需要 1802 白名单补丁" | 已确认 **A30 固件里没有 1802 白名单** | `find_1802.py`（CI 里 exit 2 = 预期） |
> | "集成 Plop/iPXE 到空闲空间" | 空闲区只有 0x2000–0x16503，且塞第三方引导器属 R2 结构改动，**未做** | `docs/PLAN_ROUND3.md` §1.5 |
> | "用 iasl 修 ACPI 警告" | ROM 里只有两小块 OEM 表（`0x71FCA`/`0x72018`），没有可编译的 DSDT 源码级结构 | `bios_analyzer` 输出 |
>
> 发布镜像与刷写流程请看 `docs/RELEASE.md` / `docs/FLASHING.md`。

> 本文档基于仓库内现有文件与 `tools/bios_analyzer.py` 的实际解析结果生成。所有偏移量、大小和 SHA-256 均可复现。

## 1. 仓库文件结构与实测解析

| 文件 | 大小 | 格式 / 标识 | 关键偏移与发现 |
| :--- | ---: | :--- | :--- |
| `IBM-1EET73WW(1.19).rom` | 524,288 B (`0x80000`) | 512 KB 完整 PhoenixBIOS 4.0 Release 6.0 ROM | `NAPI`/`MSIZ`/`BBSI`/`ESCD`/`ELOG` 头、`UVPD` (`0x6ef81`)、`RSD PTR ` (`0x6f010`)、`BCPSEGMENT` (`0x6f2e0`)、`1EET73WW` (`0x6ef8d`, `0x6f33e`)、ATI Option ROM 字符串 (`0x4ecb7`)、Reset Vector 位于末尾 16 字节 |
| `$0182000.FL1` | 439,400 B (`0x6b468`) | `BCPVPD` 封装的 BIOS 更新镜像 | `UVPD` 偏移 `0x0023`，内容 `UVPD0RESERVE1EET73WW `，版本 `1.19`，日期 `10/16/06` |
| `$0182000.FL2` | 315,404 B | Motorola S-Record 文本（4,097 行） | `S1` × 2048（64 KB）+ `S2` × 2048（64 KB）+ `S9` × 1，解码总计 **131,072 B (128 KB)**，EC 版本 **`1EHT20WW`** |
| `1euj16us.exe` | 978,024 B | Windows PE x86 (`0x014c`) + Overlay | 4 个 PE 段结束于 `0x044000`，尾部附带 **699,496 B** 自解压载荷；内嵌引用 `\BIOSUPTP.EXE`、`\EFLASHAS.SYS`、`\1EUJ16US.IMG` |

### 1.1 ROM 中的 Phoenix `BCP` 段表

在 `IBM-1EET73WW(1.19).rom` 中已识别出以下 36 个 `BCP*` 段标识（位于 `0x6f2e0` 的 `BCPSEGMENT` 表及后续区域）：

`BCPACP`, `BCPBMP`, `BCPCHP`, `BCPCI`, `BCPCMP`, `BCPCPU`, `BCPDMI`, `BCPFCP`, `BCPFDD`, `BCPHDD`, `BCPHDF`, `BCPKBF`, `BCPMB3`, `BCPMCD`, `BCPMCF`, `BCPMCT`, `BCPMNT`, `BCPMOU`, `BCPMSF`, `BCPMST`, `BCPND`, `BCPNV`, `BCPNVS`, `BCPOST`, `BCPP6`, `BCPPNP`, `BCPQBT`, `BCPQKB`, `BCPSEC`, `BCPSEGMENTB`, `BCPSMP`, `BCPSYS`, `BCPUSB`, `BCPVLG`, `BCPVPD`, `BCPWFM`

## 2. 现代化改造方向评估

### 2.1 去白名单 / 解锁隐藏功能
- **目标**：绕过 Mini-PCI 网卡白名单（ThinkPad 常见 `01C9` / `1802` 检查），并排查 `BCP*` Setup 菜单中的隐藏项。
- **现状与步骤**：
  - 在未解包的原始 ROM 中，多数模块采用 Phoenix LZINT 压缩，因此直接搜索明文字符串 `1802` 或 `01C9` 不会命中。
  - 下一步需使用 **PhoenixTool / PBE（Phoenix BIOS Editor）** 对 `IBM-1EET73WW(1.19).rom` 或 `$0182000.FL1` 进行模块解包，定位 `BIOSCOD*.ROM` 中的 PCI Vendor/Device ID 校验函数并做精确跳转补丁，最后由工具重算模块与 ROM 校验和。
  - **风险提示**：A30/A31 时代机型部分版本仅做 `01C9` 资源冲突提示或支持 `no-1802` 引导盘方案，**改写 CMOS 标志位比直接改 BIOS 更安全**，建议优先评估无损方案。

### 2.2 更新微码 / Option ROM / ACPI
- **CPU 微码 (`BCPP6` / `BCPCPU`)**：需先解包出 `UPDATE*.BIN` 模块，按目标 CPUID 检查是否有更新微码（Pentium III-M / Pentium 4-M 时代微码通常停留在 2003–2006 年，且需注意 ROM 剩余空间）。
- **Option ROM**：ROM 中位于 `0x4ecb7` 附近包含 ATI Mobility Radeon Option ROM（`BK5.0.0 ... v611`）。替换 Option ROM 需要保证尺寸不超过原槽位且保持 PCI `PCIR` 结构与校验和一致；**若只是希望增强引导能力（如 USB/网络启动），集成 Plop Boot Manager 或精简版 iPXE 到空闲空间比替换 VGA Option ROM 更现实。**
- **ACPI (`RSD PTR ` @ `0x6f010`, `SSDT` 标记)**：可解包 DSDT/SSDT 后用 `iasl` 反编译修复现代 Linux 内核下的 ACPI 警告，再重新编译回填（必须严格控制大小不超过原模块）。

### 2.3 开源固件 / 现代引导增强评估
- **coreboot / SeaBIOS**：ThinkPad 2652-24J（A30/A31 平台）目前不是 coreboot 的主流支持目标，从零移植芯片组初始化与 EC 交互（`1EHT20WW`）成本极高且缺乏现代文档。
- **推荐的务实路线**：保留原厂硬件初始化与 EC 固件（`$0182000.FL2`），重点做 **Boot Manager 增强（Plop / iPXE）** 或 **硬盘/CF 卡/USB 引导层面的现代化**。

### 2.4 打包为 Windows 可刷写程序的可行性与安全边界
- **官方包机制**：`1euj16us.exe` 在 Windows 下自解压并调用 `BIOSUPTP.EXE` + 驱动 `EFLASHAS.SYS`，最终写入由 `1EUJ16US.IMG` / `$0182000.FL1` / `$0182000.FL2` 组成的更新包。
- **当前环境限制**：
  1. 本仓库工作在 Linux 沙盒中，无法直接运行 Windows 刷写器或在 2652-24J 实机上验证。
  2. 官方 `1euj16us.exe` 的 `0x044000` 之后是 699,496 B 的专有压缩 Overlay，且**修改后的 `.FL1` 若未通过原厂 `BCPVPD` 与校验和验证，直接刷写极易导致变砖**。
- **推荐的安全交付方式**：
  1. 保留原始文件不动（`IBM-1EET73WW(1.19).rom`、`$0182000.FL1`、`$0182000.FL2`、`1euj16us.exe`）。
  2. 在 Windows 虚拟机或实机中，先通过官方工具链 / 软盘镜像提取出 `BIOSUPTP.EXE` 与 `$0182000.FL1`。
  3. 仅在 **具备外部编程器（SPI/TSOP 夹具或可拆 BIOS 芯片备份）** 的前提下，再测试任何修改后的 `.FL1` 或 `.rom` 文件。

## 3. 自动化工具使用

运行仓库内附带的只读分析脚本：

```bash
# 人类可读输出
python3 tools/bios_analyzer.py

# JSON 结构化输出
python3 tools/bios_analyzer.py --json
```
