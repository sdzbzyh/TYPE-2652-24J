# ThinkPad A30 (1EET73WW) BIOS 解包 / 补丁手册

本文记录本仓库对 `1EET73WW`（PhoenixBIOS 4.0 Release 6.0，2006-10-16）实测得到的
固件结构，以及 `scripts/` 下纯 Python 工具链的用法。所有结论都能用仓库内文件复现。

---

## 1. 实测固件形态（与原方案假设的差异）

| 项目 | 原方案假设 | 实测结果（本仓库文件） |
| --- | --- | --- |
| `.FL1` 头部长度 | 0x100 / 0x200 或"截取末尾 512 KB" | 头 0x52 字节，其后是 **Phoenix LZSS 压缩流**；`$0182000.FL1` 只有 439,400 B，比 512 KB 小，原方案会直接抛 `ValueError` |
| 复位向量 | `0x7FFF0` 处应为 `0xEA` | `0x7FFF0` = `E9 99 E0`（JMP rel16），`0x7FFF8` = `EA F9 E0 00 F0`（JMP far F000:E0F9）；只查 `0x7FFF0` 会误报 |
| Option ROM 偏移 | 按 512 B 步进扫 `55 AA` | 真实 ATI VBIOS 在 `0x4EC05`，**非 512 对齐**；按步进会漏掉，逐字节扫会得到 25 个 `55 AA` 命中，仅 1 个是真 ROM（其余校验和/PCIR 不通过） |
| 模块压缩 | "LZINT" | 实际是 LHA **`-lh5-`**（模块头 `compression = 5`），27/35 个模块压缩，8 个未压缩 |
| 1802 白名单 | 存在，可定位并 patch | **本代不存在**，见 §5 |
| `phnxdeco` 编译 | `git clone https://github.com`（截断 URL）+ 假定 `firmware/`、`scripts/` 布局 | 不需要任何外部二进制：`scripts/lh5.py` + `scripts/bcpvpd.py` 已能完整解压 |

`$0182000.FL1` 解压结果（`scripts/bcpvpd.py`）：

```
0x000  "NAPI" …              ← 解压镜像 526,726 B (0x80986)
0x2000 ... 0x7FFFF           ← 与 IBM-1EET73WW(1.19).rom 逐字节相同
0x80000 ...                  ← 2,438 B 附加数据表（ZQDS / ZFLPF 等）
```

前 8 KB（NAPI 头区，含 NAPI 子表、ESCD 指针等）与官方 `.rom` 有 5,817 B 差异——
这是刷写程序按机台重算的区域，`0x2000` 之后两者完全一致。因此
**"从 FL1 得到 512 KB 干净镜像" = 解压后取前 0x80000 B**，而不是截取末尾。

---

## 2. 工具清单

| 脚本 | 作用 |
| --- | --- |
| `scripts/bcpvpd.py` | 解 `BCPVPD`(.FL1)：0x52 起的 Phoenix LZSS 流 → 完整镜像（含与 `.rom` 的差异对比） |
| `scripts/lh5.py` | 纯 Python LHA `-lh5-` 解压器（BCP 模块用），另含 LHA CRC-16 |
| `scripts/bios_analyzer.py` | 主分析器：清洗 → 枚举/解压 35 个 BCP 模块 → 抽 Option ROM/ACPI → 关键字 + INT 13h 反汇编 → JSON 报告 |
| `scripts/find_1802.py` | 1802 / MiniPCI 白名单定位（错误码文本、PCI ID 表、PCI 配置访问点） |
| `scripts/patch_tools.py` | 结构与校验和总览、偏移定位、安全打补丁、表校验和重算 |
| `tools/` | 早期的只读检查器（`bios_analyzer.py`、`phoenix_tool.py`、`rom_inspect.py`、`extract_ec.py`），保留不动 |

命令（在本仓库根目录执行）：

```bash
# 1) FL1 → 镜像（并和官方 ROM 对比）
python3 scripts/bcpvpd.py '$0182000.FL1' output/fl1/A30_from_FL1.bin \
        --compare 'IBM-1EET73WW(1.19).rom'

# 2) 完整解包审计（模块会写到 output/rom/modules/）
python3 scripts/bios_analyzer.py 'IBM-1EET73WW(1.19).rom' output/rom
python3 scripts/bios_analyzer.py '$0182000.FL1'          output/fl1/analysis

# 3) 1802 / 白名单定位（退出码 2 = 未发现，A30 的正常结果）
python3 scripts/find_1802.py 'IBM-1EET73WW(1.19).rom' output/whitelist

# 4) 结构与校验和
python3 scripts/patch_tools.py inspect 'IBM-1EET73WW(1.19).rom'

# 5) 偏移定位 / 打补丁 / 修校验和
python3 scripts/patch_tools.py locate  'IBM-1EET73WW(1.19).rom' 0x4EC05
python3 scripts/patch_tools.py patch   rom.bin 0x71FFC 00 -o rom_new.bin
python3 scripts/patch_tools.py fix-in-image rom_new.bin 0x71FCA
```

依赖：Python 3.8+；`capstone` 可选（只影响反汇编样本，缺失时自动降级）。

---

## 3. ROM 结构（实测偏移）

| 偏移 | 内容 |
| --- | --- |
| `0x00000` | `NAPI` 头区（子表：`SCD`、`ACFG`、`BSI`、`ESCD`、`ELOG` …） |
| `0x02000`–`0x16503` | 83,204 B 自由空间（`0xFF`） |
| `0x16504` | `bioscode3`（LH5，22,451 → 32,544 B） |
| `0x1BCD2` / `0x27154` | `bioscode2`（46,183 → 65,888）/ `bioscode1`（44,774 → 64,960） |
| `0x354FD` | `acpi3`（LH5，16,551 → 44,790 B） |
| `0x395BF` | `tcpa_Q0`（LH5，21,033 → 41,088 B） |
| `0x3E803` | `miser0`（LH5，37,458 → 55,376 B） |
| `0x47A70` | `template0`（LH5，12,091 → 26,192 B，BIOS 设置项模板） |
| `0x4A9C6` | `setup0`（LH5，16,905 → 41,642 B） |
| `0x4EBEA` | `oprom0` = **ATI Mobility Radeon VBIOS**，未压缩 70,656 B（数据起点 `0x4EC05`） |
| `0x60005` / `0x69119` | `romexec1`（9,984）/ `romexec0`（28,352），未压缩 |
| `0x640EA` … `0x7204B` | 11 个 `logo*`、`acpi0/1/2/3`、`oprom2`(PXE) 等 |
| `0x6EF81` | `UVPD`（`1EET73WW` 版本串，`0x6EF8D`） |
| `0x6F010` | `RSD PTR `（OEM `IBM   `，rev 2） |
| `0x6F2E0` | `BCPSEGMENT` → `BCPCAC`/`BCPQKB`/`BCPSYS`/`BCPOST`/…/`BCPPNP` 共 41 个 `BCP*` 结构 |
| `0x6FF95` | 顶级 `bioscode0`（LH5，1,105 → 31,692 B） |
| `0x71FCA` | `SSDT` **TP-SSDT2**（51 B，`Method(KOU2){Return(100)}`） |
| `0x72018` | `SSDT` **TP-SSDT1**（51 B，`Method(KOU1){Return(100)}`） |
| `0x74000`+ | `decompcode0` / `update0` / `strings0` / `display0` / 末尾 `bioscode` |
| `0x778D4` | `strings0`（LH5，10,996 → 26,494 B）——所有 POST 文本都在这里 |
| `0x7FFF0` | `E9 99 E0` + `0x7FFF8` `EA F9 E0 00 F0`（复位向量） |

### BCP 模块头（27 B，全部模块一致）

```
+0   u32 previous      上一模块偏移 & (size-1)；0 = 链首
+4   "\x00 31 31"      签名
+7   u8  id            A0/A1/B0… 编号
+8   u8  type          ASCII：A=ACPI B=BIOSCODE C=UPDATE D=DISPLAY E=SETUP
                             G=DECOMPCODE L=LOGO M=MISER Q=TCPA R=OPROM
                             S=STRINGS T=TEMPLATE X=ROMEXEC
+9   u8  head_len      27
+10  u8  compression   0 = 未压缩，5 = LHA -lh5-
+11  u16 load_offset   +13 u16 load_segment
+15  u32 expanded_len  +19 u32 packed_len   +23 u32 next_frag
```

LH5 模块的数据区前 4 B = 展开长度（与 `expanded_len` 相等），LH5 流从 `+4` 开始。
`scripts/bios_analyzer.py` 会校验这个等式，35/35 模块全部解压到声明长度（CI 自检项）。

---

## 4. 可直接原地修改 vs 必须重压缩

| 区域 | 可否原地改 | 说明 |
| --- | --- | --- |
| `oprom0` = ATI VBIOS（`0x4EC05`，70,656 B） | ✅ | 未压缩；末尾字节 = 8-bit 校验和（当前 sum8 = 0） |
| `romexec0/1`、`update0`、`decompcode0`（`0x60005`…） | ✅ | 未压缩 |
| `acpi1/acpi2` = TP-SSDT1/2（`0x71FCA`/`0x72018`） | ✅ | 未压缩 ACPI 表，第 9 字节是校验和 |
| `bioscode*`、`setup0`、`strings0`、`acpi3`、`miser0`、`logo*`、`oprom2` | ❌ | LH5 压缩流；改 1 字节即破坏解压，必须"解压 → 改明文 → 重新压缩 → 回填头部 packed_len/偏移" |

`patch_tools.py patch` 会自动检测目标偏移落在哪类模块里，压缩模块默认**拒绝**执行
（需要 `--force` 才继续），避免产出"刷进去就变砖"的镜像。

VBIOS 关键信息（实测）：

```
Option ROM @ 0x4EC05, 70,656 B (138 × 512), sum8 = 0
PCIR @ +0x016C: vendor 0x1002, device 0x4C59 (Rage Mobility M6 / "LY"),
                class 0x030000 (VGA), struct len 24, indicator 0x0080
版本串: "ATI Technologies Inc. BK5.0.0 VR005.000.006.003.019.001.001.001 lxibm.ven v611"
内存/面板表: "P6  AGP DGD1UN" / "P6 SAMSUNG/MICRON DDR with DLL"
```

---

## 5. 1802 / MiniPCI 白名单：本代不存在

`scripts/find_1802.py` 对 35 个解压后模块（共 ~880 KB 明文）做了穷举：

* `1802`：**0 命中**（原始 ROM、解压模块、FL1 解压镜像里都没有）；
* 实际存在的是 `strings0` 里的：

  ```
  01C8: More than one modem devices are found. Remove one of them.
  01C9: More than one Ethernet devices are found. Remove one of them.
  1801: Attached docking station is not supported - Shut down computer …
  ```

* 找到 3 张 PCI ID 表，全部是"系统设备/南桥"分组（`bioscode3`），不是网卡型号白名单：

  ```
  @0x3CAF: 100C:3202 100C:3205 100C:3205 1095:0640 8086:7113 8086:719B 8086:2413 8086:2443
  @0x3CE8: 8086:1229 8086:7113 8086:719B 8086:2418 8086:2415 8086:2416 8086:244E 8086:2448 …
  ```

  其中 `8086:1229`（Intel 82557/82558 10-100 网卡）是 A30 板载/MiniPCI 以太网控制器；
  `8086:24xx`、`8086:7113` 是 ICH2/PIIX4 南桥设备（`0x3CF8` 起那批用于南桥初始化）。
* 41 处 PCI 配置空间访问点（`mov dx,0CF8h` / `mov eax,0????8086h`）都可以在
  `whitelist_findings.json` 里看到反汇编上下文。

**结论**：A30（2001 年）这一代没有 1802 白名单。1802 报错是 2003 年 T40/X31/R40
一代才引入的机制。因此"给 A30 破解 1802"这件事本身不成立；如果目标是让非原厂
MiniPCI 卡工作，需要排查的是 Option ROM 加载、启动设备表与 IRQ 资源分配，而不是白名单。
`find_1802.py` 的检测逻辑是通用的：换成带白名单的机型（T4x 等）即可直接定位
`cmp` 立即数与 ID 表条目。

---

## 6. 校验和体系

| 目标 | 算法 | 本工具 |
| --- | --- | --- |
| PCI Option ROM | 整块字节和 mod 256 = 0（末字节为校验字节） | `fix-oprom` / `fix-in-image` ✅ |
| ACPI 表 | 表内字节和 mod 256 = 0（第 9 字节为校验字节） | `fix-acpi` / `fix-in-image` ✅（两张 TP-SSDT 当前 sum8 = 0） |
| 整片 ROM（`EXTD` @ `0x691C0`、`CKSM` @ `0x691D4`） | 覆盖范围未知 | ❌ 只报告锚点 |

关于整片 ROM：实测 32 位全片累加（`0xFD3B9A37`）、`zlib.crc32`、前缀累加、排除
`0x2000–0x16504` 自由区，都不等于 `EXTD`/`CKSM` 里存的值，说明校验范围排除了
ESCD/DMI/NVRAM 等运行时可变区。**不猜测算法**——改过 ROM 后请用官方刷写程序
（自带校验）或 `phnxcksm`（x86 工具）处理，并按 §7 的阶梯验证。

---

## 7. 验证阶梯（诚实的部分）

1. **结构自检**（可自动，CI 已做）：35 个模块全部解压到声明长度、表校验和为 0、
   偏移映射正确。
2. **改动点局部审查**：`patch_tools.py locate` 确认改的是预期模块；对压缩模块永远
   不要在压缩流上改字节。
3. **仿真**：⚠️ 86Box / QEMU **都没有 ThinkPad A30 这个机型**（86Box 机型表以桌面板
   为主，且不支持 PhoenixBIOS+IBM ACPI 的整套 DSDT/EC 行为），所以不能用仿真来
   "验证整机能否 POST"。可以做的替代验证：
   * 用 `iasl`（`apt install acpica-tools`）反编译抽出的 `ACPI_SSDT_TP-SSDT*.aml`，
     改完再 `iasl` 编译回来，确认 AML 语法合法、表校验和为 0；
   * 用 `ndisasm`/capstone 复查被改动的代码段上下文是否仍是合法指令流；
   * 若只改 VBIOS，可在支持 ATI Mach64/Rage 的仿真器里单独挂载该 Option ROM 观察
     是否被正确识别（不代表真机 OK）。
4. **硬件**：先做**完整原始备份**（外置 PLCC/FWH 编程器读一遍，或用官方更新程序
   先刷回同一版本确认可刷），并准备好 A30 的 BIOS 危机恢复（boot-block + 软驱）介质。
   刷写失败的第一道保险永远是"能刷回去"，而不是仿真。

---

## 8. 未完成 / 待办

* **LH5 压缩器**：要修改 `bioscode*`、`setup0`、`strings0` 等压缩模块，最终需要
  `-lh5-` 编码器 + 模块回填（重写 `packed_len`、必要时迁移到自由空间 `0x2000` 起的
  83 KB 区），本仓库尚未实现（目前只能解压，不能重新压缩）。
* **FL1 重新打包**：官方更新程序只接受 `BCPVPD` 容器，需要在镜像改完后重新做
  LZSS 压缩 + 头部重算；当前只实现了解包方向。
* **`EXTD`/`CKSM` 校验算法**：见 §6，未破解。

---

## 9. CI

`.github/workflows/bios-analysis.yml` 会：校验两个固件 SHA256 → 解 FL1 → 分析 ROM 与
FL1 → 定位 1802 → 结构/校验和总览 → 模块解压自检 → 把 summary 写进 Actions 页面 →
上传 `a30-bios-unpacked` artifact（`output/` 已在 `.gitignore` 中，不入库）。
原方案里的 `git clone https://github.com`（截断 URL）与 `phcomp/phnxdeco` 编译步骤已移除，
因为纯 Python 已能完成同样的解包。
