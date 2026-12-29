# 刷写与回滚手册（ThinkPad A30 / 1EET73WW）

> 本文只讨论**软刷**路径：IBM 官方 Windows 更新程序 + 官方危机恢复软盘。
> 没有外置编程器，所以所有结论都以“**能不能刷回去**”为前提。

刷写的东西是 512 KB 的 BIOS 镜像（`dist/*.rom` 或 `dist/*.FL1`）。
A30 的 BIOS 在 boot block 之上，boot block 本身负责危机恢复，
因此**只要 boot block 没被破坏、软驱/危机盘可用，就有退路**。

---

## 0. 先认清一件事：这个“更新程序”到底在做什么

`1euj16us.exe` 不是刷写器，它是个自解压壳（内部是 MSZIP 压缩的 CAB）。解包后：

| 文件 | 大小 | 作用 |
| --- | --- | --- |
| `1EUJ16US.IMG` | 1,474,560 B | **1.44 MB 可启动软盘镜像 —— 官方危机恢复盘** |
| `BIOSUPTP.EXE` | 40,960 B | Windows 界面：解包、写 `wininit.ini`、下次开机跑 DOS 流程 |
| `EFLASHAS.SYS` | 8,476 B | 内核态 I/O 驱动（给 Windows 下的刷写用） |
| `DOSBOOT.COM/SYS/VXD`、`DOBOOT.EXE` | — | 从 Windows 重启进 DOS 的引导组件 |
| `ECTLUPTP.EXE`、`HDFWUPTP.EXE` | — | 嵌入式控制器 / 硬盘固件更新（与本项目无关） |

**真正的刷写发生在这张软盘镜像里**（FAT12）：

| 文件 | 大小 | 作用 |
| --- | --- | --- |
| `PHLASH16.EXE` | 102,227 B | **Phoenix Phlash16 v1.4 build 60 —— 真正的刷写引擎** |
| `$0182000.FL1` | 439,400 B | 官方 BIOS 镜像（与本仓库根部同名文件 SHA256 完全一致） |
| `QKFLASH.EXE` | 17,064 B | 封装：跑 `tpchks` → `phlash16 /mode=3 /p /s /cs /exit` |
| `FLASH2.EXE` | 17,828 B | 另一个封装（先 `tpchks`，再 phlash16） |
| `TPCHKS.EXE` | 4,260 B | 机型/供电兼容性检查（不读镜像文件，只查本机） |
| `UPDTFLSH.EXE`、`USERINT.EXE`、`UTILINFO.EXE` | — | 界面、信息、包装层 |
| `IBMBIO.COM`、`IBMDOS.COM`、`COMMAND.COM` | — | IBM PC-DOS 7 |
| `PROD.DAT` | 45 B | 版本标记：`1.19` + `$0182000.FL1` |
| `CONFIG.SYS` / `README.TXT` | — | `stacks=9,128` / `buffers=48`；README 是 LCCM/RDM 错误码表 |

复现方式：

```bash
python3 scripts/updater_extract.py 1euj16us.exe output/updater
ls output/updater/floppy/        # 软盘内容（output/ 已在 .gitignore）
```

`output/` 不入库，但**任何人都能从仓库里的 `1euj16us.exe` 一行命令重建**，
所以危机盘不会丢。

### `.FL1` 容器里到底装了什么（实测）

```
BCPVPD 头（0x52 B）
  └── Phoenix LZSS 压缩数据
        └── 镜像 = [0x00000, 0x20000?) … 实际是：
             0x00000–0x1FFF   FL1 自己的引导块头部变体（与官方 .rom 的该区 5,817 B 不同）
             0x02000–0x7FFFF   BIOS 主体（与官方 .rom 完全相同）
             0x80000–0x809B5   2,438 B 附加数据表（"BC..","ZQDS","ZFLPF"，原样复制）
```

也就是说：**官方 `.FL1` 解压出的镜像 = 8 KB 头部变体 + 512 KB BIOS − 8 KB + 2,438 B 表**，
总长 526,726 B。

`build.py` 打包 `.FL1` 时因此**只替换 `0x2000` 以上那 512 KB−8 KB**，
保留原厂 FL1 的 `[0,0x2000)` 与末尾附加表。好处是可以**逐字节证明**我们没多改东西：
把生成的 `.FL1` 解压后与官方 `.FL1` 解压结果比较，差异段应当**恰好**是补丁本身：

```
=== 0x4ECF7..0x4ECFF (9 B)   oprom0.ROM   VBIOS 里的 lxibm.ven → type2652j
=== 0x60004..0x60004 (1 B)   oprom0.ROM   Option ROM 校验字节（重算）
=== 0x778E7..0x7A3E2 (11004 B) strings0.ROM 重新压缩后的整块数据
```

复核命令（`scripts/diff_report.py` 会把每段差异标注到所属模块）：

```bash
python3 scripts/bcpvpd.py dist/1EET73WW-release.FL1 /tmp/new.bin
python3 scripts/bcpvpd.py '$0182000.FL1' /tmp/oem.bin
python3 scripts/diff_report.py /tmp/oem.bin /tmp/new.bin
```

---

## 1. Phlash16 的开关（从二进制字符串里读出来的事实）

```
USAGE: PHLASH16 [options] [@rspfile] [romfile]
  /C           Clear CMOS checksum after programming.
  /CS          Verify BIOS.WPH image checksum.
  /I           Verify image size matches flash part size.
  /V           Verify each block after programming it.
  /BBL         Program boot block.
  /A:n         32 bit address where to put the File Image.
```

官方封装 `QKFLASH.EXE` 用的正是 `/mode=3 /p /s /cs /exit`，即**带镜像校验**。

相关提示串（同样来自 PHLASH16 本体）：

```
Verifying BIOS ROM image checksum
Standard checksum starts at %lx.
Extended checksum starts at %lx.
BIOS ROM file may be corrupt (checksum not zero)
BIOS ROM file may be corrupt (Extended checksum not zero)
System BIOS BBID is different with image file BBID!
Could not find BCP SYS block in %s image
```

要点：
* 校验发生在**编程之前**（先 `Verifying…`，再 `Start flashing`）。
  校验不过 → 直接退出，**一个字节都不会写**，这是“安全失败”。
* `/BBL` 才会碰 boot block，官方流程**不带** `/BBL`：boot block 不会被改写。
  这也是危机恢复能生效的前提。
* `BBID` 检查意味着镜像的机型标识（`1EET73WW`）必须保留——本仓库的补丁
  都不动这个字符串。

---

## 2. 我们已经实证的校验和

`IBMPHLASH` 认为镜像的**前 8 KB 字节和 mod 256 必须为 0**（“标准校验”），
校验字节在 **`0x1FFF`**。两个独立样本都满足：

| 样本 | 前 8 KB 字节和 | `0x1FFF` 的值 |
| --- | --- | --- |
| 官方 `IBM-1EET73WW(1.19).rom` | `0x00` | `0x28` |
| `$0182000.FL1` 解压出的镜像 | `0x00` | `0x02` |

两个镜像在前 8 KB 里有 5,817 字节不同，却都和到 0 —— 这就是“校验字节在末尾、
负责把整段补零”的直接证据。`build.py` 每次构建都会检查；若补丁改到了前 8 KB，
会自动把 `0x1FFF` 调回（`fix_standard_checksum`）。

**扩展校验**：PHLASH16 会打印 `Extended checksum starts at %lx`，实测官方镜像
`[0x2000, 0x7B000)` 的 32 位小端累加恰好为 0。`0x7B000` 之后是 7,835 字节的
`0x00` 填充区，所以“结束边界”在数值上不可区分（任何 `0x7B000..0x7CE9A` 之间的
4 字节对齐边界都得到 0）。哪个字段是“可调字段”我们**没有**验证：`EXTD`
（`0x691C0` 签名 + `0x691C4` 数值 `0xD4D17DD8`）和 `CKSM`（`0x691CC`，
两个 32 位值 `0x24641660` / `0x2E7F2B60`）都在这个区间内，且官方 ROM 与 FL1
解压镜像里**完全相同**，说明它们不是“按镜像内容算出来的活校验和”。

因此 `build.py` 的处理方式（round 5 更新，比 round 4 强得多的证据）：

`romexec0.ROM` 里有个 Phoenix 结构（`0x691C0` 起）：

```
40: "EXTD" + u32 值(0x691C4) + u32 0
     "CKSM" + u32(0x24641660) + u32(0x2E7F2B60)
```

对**两个官方样本**（官方 `.rom`、`.FL1` 解压镜像）都成立：

```
sum32LE[0x2000,0x7B000)            == 0
EXTD 值(0x691C4)                   == -(该区间其余部分的 32 位累加)
```

也就是说这个字段的**定义**就是"让整个区间和到 0 的那点差额"。
所以补丁改动区间内容后，把差额补回 `0x691C4` 正好恢复这条不变式 ——
`build.py` 现在**默认就补**（`--no-fix-extended` 可关掉，用于对照实验）。
`0x691C4` 位于**未压缩**的 `romexec0.ROM`，原位可改（代码里有压缩模块守卫）。

仍未验证的是"PHLASH16 到底有没有检查它" —— 这一点无法离线证明，
manifest 里 `confidence` 写的是 *strong inference*、`verified: false`。
不补则等于主动留下一个"两个官方样本都不满足"的状态。

## 3. 风险分级

| 级别 | 改动类型 | 破坏面 | 回滚手段 | 本仓库状态 |
| --- | --- | --- | --- | --- |
| **R0 只读** | 解包、分析、报告 | 无 | 不需要 | ✅ 随时可用 |
| **R1 原地改（未压缩区）** | VBIOS OEM 串、`X0`/`X1`、`C0`、`G0`、`SSDT` 常量 | 单个模块的内容；Option ROM / ACPI 校验和自动修复 | 官方危机盘 / 官方 FL1 | ✅ 可构建（`vbios-oem-string`、`acpi-kou-constant`） |
| **R2 结构改（模块搬迁）** | 模块搬到 `0x2000–0x16503` 自由区、改 `previous` 链、改模块表 | 模块表 + 两个模块；需要重算 FL1 容器 | 同上 | ✅ 可构建（`demo-module-relocate`），已验证链覆盖 35/35 |
| **R3 重压缩** | 压缩模块内容改动后重新 `-lh5-` 压缩 | 需要 LH5 编码器 | 同上 | ❌ 未实现（见 §6） |
| **R4 危险** | 改 boot block、改复位向量、改 `BBID`、去掉 `1EET73WW` | 可能变砖，需要编程器 | 无（软刷救不回） | 🚫 明确不做 |

本仓库产出的镜像全部落在 **R1–R2**，manifest 里 `"flashable": false`
是因为“没有 A30 实机验证 + 扩展校验字段仍是假设”，不是因为没有回滚路径。

---

## 4. 刷写步骤（保守路线）

### 4.1 先准备退路（**必须**，别跳）

```bash
# 1) 重建官方工具与危机盘
python3 scripts/updater_extract.py 1euj16us.exe output/updater

# 2) 把危机盘写到物理介质
#    - 软盘：raw 写入 1.44 MB
#      Linux:  sudo dd if=output/updater/1EUJ16US.IMG of=/dev/fd0 bs=18k
#      Windows: 用 rawrite / WinImage 写到 A:
#    - 或 U 盘：同样 raw 写入（A30 的 USB 启动支持因 BIOS 版本而异，
#      软驱是最稳的；A30 自带软驱）
```

危机盘启动后的行为：IBM PC-DOS 引导 → `QKFLASH` → 校验机型/供电 →
`phlash16` 刷回 `$0182000.FL1`（1.19 官方镜像）。这就是**出厂级回滚**。

> 危机恢复的前提是 boot block 完好。因为官方流程不带 `/BBL`，boot block
> 不会被我们的镜像动到；不要用任何带 `/BBL` 的命令行刷自制镜像。

### 4.2 刷官方镜像先走一遍（校准心理预期）

在**同一台机器**上先跑一次官方 `1euj16us.exe`（或危机盘），确认：
供电正常（接 AC + 满电电池）、刷写过程能走完、重启后 POST 正常。
这一步既验证介质，也验证“能刷回去”。

### 4.3 刷自制镜像

自制 `.FL1` 与官方 `$0182000.FL1` 同名同格式，替换危机盘/软盘上的文件即可：

```
软盘根目录： $0182000.FL1   ← 换成 dist/*.FL1，其余文件保持官方原样
             QKFLASH.EXE / PHLASH16.EXE / TPCHKS.EXE / PROD.DAT ...
```

`PROD.DAT` 里记录版本串（`1.19` + 文件名）；本仓库**不**改它，
所以刷写器看到的仍是“1.19 同版本”。若 PHLASH16 因“same version”拒绝
（提示 `File contains same version of BIOS ROM image`），用下面两种办法之一：

1. 直接调 `PHLASH16`，绕过 `QKFLASH`：
   ```
   PHLASH16 /mode=3 /p /s /cs /exit $0182000.FL1
   ```
2. 若 `/CS` 报 `BIOS ROM file may be corrupt (checksum not zero)`，
   说明扩展校验的假设不成立 —— **这属于安全中止**，去掉 `/cs` 再刷：
   ```
   PHLASH16 /mode=3 /p /s /exit $0182000.FL1
   ```
   去掉 `/CS` 后不再做镜像校验，所以**必须**先让 `build.py` 的自检全绿：
   模块链 35/35、每个 Option ROM `sum8=0`、每张 ACPI 表 `sum8=0`、
   标准校验 `sum8=0`。

### 4.4 失败怎么办

| 现象 | 含义 | 处理 |
| --- | --- | --- |
| `/CS` 拒绝 | 镜像校验未过，未写入 | 去掉 `/cs` 重刷，或回到官方 FL1 |
| 刷到一半断电 | boot block 未动，可能无法 POST | 用危机盘启动，重刷官方 FL1 |
| 刷完不亮 | 镜像内容有问题 | 危机盘恢复官方 FL1 |
| 危机盘也不启动 | boot block 损坏 | **需要编程器**（本项目明确不做 R4） |

---

## 5. 每次刷写前的自检清单

```bash
python3 scripts/build.py --enable <patches> --all        # 生成 dist/ 与 manifest
python3 scripts/module_tool.py verify dist/1EET73WW-*.rom # 链覆盖 35/35、全部解压 OK
python3 scripts/bcpvpd.py dist/1EET73WW-*.FL1 /tmp/x.bin  # 容器能回读
python3 scripts/diff_report.py /tmp/oem.bin /tmp/x.bin   # 差异段恰好是补丁
python3 scripts/patch_tools.py inspect dist/1EET73WW-*.rom # 结构巡检
```

manifest 里必须同时满足：

* `verification.ok == true`、`chains == 35`、`problems == []`
* `checksums.option_roms[*].sum8 == 0`
* `checksums.acpi_tables[*].sum8 == 0`
* `checksums.standard.ok == true`
* `checksums.extended.ok`（若为 `false`，见 §2/§4.3 的决定：去掉 `/cs` 或 `--fix-extended`）

---

## 6. 还没做的事（诚实清单）

* ~~LH5 编码器~~ **已完成**：`scripts/lh5.py` 现在同时有解码器与编码器，
  27 个压缩模块全部闭环通过（重压缩后总体积 100.1%）。改压缩模块时
  `module_tool.py replace` 会先尝试"原位重压缩"，放不下才搬到自由区。
  注意 `strings0` 这类**字符串表是按模块内偏移引用**的：只能做**等长**替换
  （`"require_same_length": true`），否则所有引用会错位。
* **扩展校验字段的真实身份**：见 §2。要彻底解决，最直接的办法是从
  `PHLASH16.EXE` 里定位引用 `"Standard checksum starts at %lx."` 的那段代码
  （文件未加壳，96 KB 的 16 位代码，用 capstone 可反汇编），或拿到第二个
  BIOS 版本做差分。
* **实机验证**：A30 不在 86Box/QEMU 的机型表里，无法仿真验证 POST；
  只能靠“结构自检 + 可回滚”的路线推进。
