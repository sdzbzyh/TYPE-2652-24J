# 现代启动能力评估：U 盘 / 网络 / 解锁设置项

三个问题的简短回答：

| 需求 | 固件原生支持 | 不刷固件能否做到 | 刷固件能做到什么 | 我的建议 |
| --- | --- | --- | --- | --- |
| **现代 U 盘启动** | ❌ 只有 `USB FDD`（软驱仿真），**没有** USB-HDD / USB-CD 启动 | ✅ **Plop Boot Manager** 从 CD/硬盘 MBR/PXE 引导，它自带 USB 驱动 | 理论上要在固件里**移植一套 USB 大容量存储栈 + 注册 BBS 启动设备** —— 这是"写驱动"，不是打补丁 | 用 Plop，别改固件 |
| **现代网络启动** | ✅ **已经内置**：Intel Boot Agent 4.0.22 / PXE 2.1 build 083（`8086:1031` PRO/100 VE） | ✅ 直接用；再用 iPXE 链式加载拿到 HTTP/iSCSI/NFS | 可换更新的 Boot Agent 选项 ROM（必须同厂商/设备 ID 且塞得进 18 KB 槽位） | 现在就能用，见 §2 |
| **解锁隐藏设置项** | 部分：字符串包里有 **1,115 条**字符串，可见性由 `setup0` 条目表决定 | 先用现有 Setup / F12 / Ctrl+S | 需要**逆向 `setup0` 的条目描述符格式**才能"打开"隐藏项 | 见 §3，收益可能很小 |

复现本文所有证据：

```bash
python3 scripts/boot_env_report.py 'IBM-1EET73WW(1.19).rom'
```

---

## 1. U 盘启动：固件不支持，但不需要刷固件

### 事实（可复现）
* USB 栈只有这些模块（`bioscode2.ROM` 里）：`USBKCLIB-1.27`、`USBKCSTD-1.36`、
  `USBKBSTD-1.33`（键盘类）、**`USBAXSTD-1.21`**、`USBKCMPE-1.1`（复合）；
* Setup 里的开关叫 **`USB BIOS Support`**（`strings0 @0x05B48`），帮助文本写的是
  `[Enabled] USB FDD boot … is supported` / `[Disabled] … frees 16KB of high memory`
  —— **只承诺软驱**；
* 启动设备清单（`strings0`）里只有：`Diskette A/B`、`Hard disk`、`CD-ROM Drive`、
  `Network`、`Bootable Add-in Cards`、`SuperDisk Boot`、`Big Floppy Drive`。
  **没有 USB HDD / USB 移动盘**这一类；
* 硬件上 A30 是 ICH3 的 **UHCI = USB 1.1**（全速 12 Mbit/s），没有 EHCI。

> 所以"插个 U 盘按 F12 就能启动"在 A30 上不可能，这不是设置问题。

### 能做到的办法（按推荐顺序）

1. **Plop Boot Manager（最省事）** —— 它自己实现 USB 1.1/2.0 主机控制器驱动，
   在任意 BIOS 上都能把 USB 设备"变成"可启动盘。
   * 做成 CD：把 `plpbt.iso` 刻盘 / 写 U 盘后当光盘启动 —— A30 有 CD-ROM，这是
     **零风险**方案（不碰固件、不碰硬盘）；
   * 装进硬盘引导记录：`plpbt.bin` 可用 `plpgenbtldr` 写进 MBR/分区引导；
     开机会先出 PLOP 菜单，选 USB；
   * 由网络链式加载：PXE 里 `chain tftp://<server>/plpbt.pxe`（少插一张盘）。
2. **USB 软驱模式**：`USB BIOS Support = Enabled` 时，USB 软驱（真软驱或"U 盘模拟
   软驱"）本来就支持——只够放 DOS 刷写/诊断工具，装不了系统。
3. **绕开 USB**：2.5" IDE 硬盘拆下来接别的机器装好再装回；或 IDE→CF/SD 转接卡
   （A30 的 IDE 是 ATA-5，CF 卡在这台机器上很常见）。

### 为什么"改固件加 USB 启动"不建议
要在固件里支持 USB-HDD，需要：USB 大容量存储类驱动（BOT/SCSI）+ INT 13h 扩展 +
BBS 设备注册 + 与现有 USB 栈共存。这等于往 82 KB 空闲区里塞一套驱动，还要在没有
实机验证手段的情况下调试——**失败代价是启动不了**。Plop 已经把这件事做完了。

---

## 2. 网络启动：这台机器本来就会

### 事实
`oprom1.ROM`（LH5，18,432 B）就是 Intel 选项 ROM：

```
Intel(R) Boot Agent Version 4.0.22
PXE 2.1 Build 083 (WfM 2.0)
RPL V2.73
PCIR@0x00040  8086:1031  class 020000 (Network controller)
```
`oprom2.ROM`（LH5，30,720 B）是配套的基础代码：`Intel Base-Code, PXE-2.1 (build 083)`。

`8086:1031` = ICH3 集成的 **PRO/100 VE**（A30 的板载网口就是这个）。

Setup 里对应的开关（`strings0` 里都在）：
`Internal Network Option ROM @0x04358`、`Network Boot @0x03A21`、`Network @0x030E5`。

Boot Agent 自己在启动时 **`Press Ctrl+S to enter the Setup Menu`**，菜单项：
`Network Boot Protocol (PXE/RPL)`、`Boot Order`（含 `Use BIOS Setup Boot Order`）、
`Show Setup Prompt`、`Setup Menu Wait Time`、`Legacy OS Wakeup Support`。

### 怎么用（不需要改固件）

1. **Setup → Config → Network → Internal Network Option ROM = Enabled**
   （如果被关掉了；A30 默认一般是开的）。
2. **Startup → Boot**：把 `Network` 放到 `Hard disk` 之前；或者临时按 **F12**
   在启动菜单里选 `IBA 4.0.22 Slot 0000`。
3. 服务器侧最省事的组合：`dnsmasq`（DHCP + TFTP）+ `netboot.xyz` 的 BIOS 版
   `undionly.kpxe`。这样开机就能选 Debian/Ubuntu/Alpine/FreeBSD/各种工具盘，
   **不用刻盘**。
4. PXE 2.1 只会 TFTP。想要 **HTTP / iSCSI / NFS / HTTPS** 引导，链式加载 iPXE：
   ```
   # dhcp-boot=undionly.kpxe
   # iPXE 脚本： chain http://server/boot.ipxe
   ```
5. Windows 部署：WDS / MDT 的 **legacy BIOS (x86) 客户端**仍然支持 PXE 2.1，
   A30 只能走 32 位启动镜像。

### 可能的坑
* 千兆交换机 + 老 PXE：一般没问题（PXE 走 10/100 也正常），但**有的新交换机开了
  STP/端口快速收敛**会让 DHCP 超时，把端口设成 edge/portfast。
* PXE 2.1 build 083 不支持 UEFI 相关 DHCP 选项（无所谓，A30 也没有 UEFI）。
* 板载网口只有 100 Mbit，装系统会慢；用 iPXE 的 HTTP 比 TFTP 快不少。

---

## 3. 解锁隐藏设置项：能做，但要先逆向 `setup0`

### 事实
* 所有 Setup 的文字都在 `strings0.ROM`（`STRPACK-BIOS`，明文 26,494 B，**1,115 条
  字符串**，字符串偏移表从 `0x24` 开始）；
* `setup0.ROM`（LH5，41,642 B）是**编译过的代码 + 条目表**，几乎没有 ASCII
  —— 也就是说"哪个条目显示在哪个页面、是否可见、取值范围"全在这块二进制里。

`strings0` 里已经存在（不代表 A30 的 Setup 都显示）的条目名，抽样：

| 类别 | 字符串（偏移） |
| --- | --- |
| 启动 | `Boot Mode`(0x05674, `[Diagnostics]`)、`Quick Boot`、`Boot device List F12 Option`(0x0234A)、`Boot Display Device`(0x04539)、`Default Primary Video Device`、`Bootable Add-in Cards`(0x032FA) |
| 网络 | `Internal Network Option ROM`(0x04358)、`Wake On LAN`(0x05BC8)、`Resume on Modem Ring` |
| USB | `USB BIOS Support`(0x05B48) |
| 电源 | `Intel(R) SpeedStep technology`(0x02B02)、`Power Mode for AC/Battery`、`CPU Power Management`、`PCI Bus Power Management`、`Hibernate by timer`、`Suspend/Hibernate while docked`、`Low Battery Alarm/Action` |
| 端口 | `COM Ports`(0x0196D)、`LPT Ports`(0x019ED)、串/并口的地址、DMA、IRQ 选择 |
| PCI | `INTA..INTH PCI IRQ`(0x046E2 起)、`PCI devices can use…` |
| 安全 | `Supervisor/Power-On/HDD1-4 Password`、`IBM Security Chip`、`Password Attempt Counter` |
| 信息 | `CPU Type/Speed`、`Cache Ram`、`System/Extended Memory`、`Embedded Controller Version`、`VideoBIOS Version`、`System board serial number` |

`CPU Speed` / `Low/High Frequency` / `SuperDisk Boot` / `Hard Disk2-4 Password` 这类
**明显是别的机型（T2x/R3x/A31）共用的字符串** —— 同一个 STRPACK 被多个机型共享，
所以"字符串存在"≠"这台机器有这一项"。

### 已经走到哪一步（本轮的侦察结果）

* `strings0.ROM` 头是 `STRPACK-BIOS`，`0x18` 起是元信息，`0x24` 之后是一串**递增的
  u16 值**（`0x0594, 0x05A3, 0x05CC, …`）。看起来像"字符串 ID → 偏移"表，
  但抽查表项落点会掉进两块字符串之间的二进制区，说明它**不是单一字符串表**
  （SETUP / HELP / POST 很可能各有一张，或者表项有 2 字节前缀）。
  尝试按"严格递增 u16"解析会立刻自相矛盾 —— 这条线索到这里为止。
* `setup0.ROM` 头是 `24 49 4e 49` = **`$INI`**（Phoenix 模块的 `$INI` 头），紧随其后是
  16/32 位混合代码；`$INI` 之后的 u16 序列同样不是干净的偏移表。
* 结论：**能定位到"信息在哪两个模块里"，但还没解出"条目表格式"**。

### 为什么现在做不了"一键解锁"
`setup0` 里的条目描述符格式（每项的长度、可见位、使能位、默认值、字符串 ID、
帮助 ID 的排布）**没有公开文档**，本仓库也还没逆向出来。可行但笨的办法：

1. 先真正解出 STRPACK 的 ID 映射（可能需要 `template0`/`setup0` 里对字符串 ID 的
   引用模式反推，而不是靠 `strings0` 自身头部）；再在 `setup0` 里找引用这些 ID 的
   条目表；从 `$INI` 头入手找 SETUP 的数据段入口；
2. 找到条目记录后，用同一 BIOS 家族**另一个机型**的 `setup0` 做交叉比对
   （A31 / R30 / T23 的 BIOS 在 GitHub 上有；本仓库能访问 GitHub，可以取来只做
   **差分**，不入库）；
3. 用"同一机型不同 BIOS 版本（例如 A30 的 1.18 vs 1.19）"验证哪些字节是可见位。

### 值不值得做
先说结论：**收益可能很小**。A30 的 Setup 已经暴露了最有用的一批东西：
启动顺序、`Boot Mode [Diagnostics]`、`USB BIOS Support`、`Internal Network Option ROM`、
SpeedStep 模式、各种电源/休眠、IRQ/DMA、端口地址、F12 菜单开关。
也就是说，你想要的大部分功能**现在就在 Setup 里**，只是藏在你没翻到的页面
（`Config` / `Startup` / `Security` 三页 + 子页）。

真正"能解锁"的候选（要靠逆向才能确认是否存在）：`Hard Disk1..4 Password` 里多出来的
3 项、`SuperDisk Boot`、`CPU Speed` 的固定档位、`PCI Bus Power Management` 的子项、
以及某些只在 dock 下出现的项。

---

## 4. 想让我接着做的话，优先级建议

1. **（零风险、马上能用）** 写一份"PXE + netboot.xyz/iPXE 服务端"的可复制配置，
   含 A30 侧的按键路径与 `Ctrl+S` 设置 —— 这直接兑现"现代网络启动"。
2. **（零风险）** 写一份 Plop 的三种用法（CD / 硬盘 MBR / PXE 链式）逐步说明。
3. **（中等工作量）** 逆向 `setup0` 条目表：先拿 A31/R30 的 `setup0` 做差分，
   目标是把"可见位"定位到具体字节，再评估要不要真去改。
4. **（不推荐）** 固件级 USB 启动：成本/风险比太差。
