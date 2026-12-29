# 假设有编程器（还能换大容量芯片）：能做什么

> 这份文档回答一个问题：**当"刷坏 = 拿编程器重写"之后，哪些原来不敢做的事
> 变成了可做的事，其中哪些真的值得做。**
> 结论先给：真正值得做的只有 4 件，而且**第一件和第二件都不需要换芯片**。

---

## 0. 结论速览

| 想做的事 | 需要换芯片吗 | 需要改 boot block 吗 | 价值 | 风险（有编程器时） | 我的排序 |
| --- | --- | --- | --- | --- | --- |
| 注入 **Plop Boot Manager** → **固件级 U 盘启动** | ❌ 不用（现有空闲 119 KB） | ❌ | ★★★★★（直接解决"U 盘启动"） | 低（砖了重写） | **P1** |
| 注入 **xTIDE Universal BIOS** → LBA48/大硬盘/UDMA | ❌ | ❌ | ★★★☆（老 IDE 更好用） | 低 | P3 |
| 注入 **iPXE** → HTTP/iSCSI/NFS 网络启动 | ❌（要挤，可以替换 Intel Boot Agent 槽位） | ❌ | ★★★ | 低 | P3 |
| **A/B 双镜像**（永不砖） | ✅ 要 8 Mbit | ✅ 要改 decode/复位逻辑 | ★★★（安全收益，不是功能） | 中 | **P4** |
| 解锁 Setup 隐藏项 | ❌ | ❌ | ★★（收益可能很小） | 低 | P5 |
| 换 coreboot | — | — | ☆（**没有 830MP/ICH3 支持，等于从零写**） | 极高 | 不做 |

---

## 1. 风险模型变了什么

| | 只有软刷 | 有编程器 |
| --- | --- | --- |
| boot block 改坏 | **砖**，只能靠危机盘（而危机盘也依赖 boot block） | 拔芯片重写，10 分钟恢复 |
| 模块表/链改坏 | 可能不 POST | 同上 |
| 试验性代码（Plop/xTIDE） | 不敢试 | 随便试 |
| 换芯片 | 不可能 | 可做 A/B、可换更大容量 |

**仍然不变的禁区**（编程器救不了）：

* **EC 固件**（`$0182000.FL2` / `1EHT20WW`）：那是另一颗芯片，写坏的表现是
  "不充电/风扇狂转/不开机"，且这套工具链没有它的恢复手段；
* 硬件层改动（换电阻、改 strap、换 CPU 超出 830MP 支持范围）；
* 电池/电源相关的 CMOST 设置（`/C` 清 CMOS 之类，与固件无关但会丢配置）。

**上编程器之前的三件事**（别跳过）：

1. 读出原芯片 **3 份** dump，SHA256 必须三份一致 —— 这才是"真的救得回来"；
2. 记录芯片表面激光刻字 + 读出 ID（见 §2），否则买错新芯片；
3. 确认夹具/电压（PLCC32 可插拔 vs TSOP 焊接；3.3 V）。

---

## 2. 换大容量芯片：三个条件必须同时成立

现在的镜像是 **512 KB = 4 Mbit**（`TARGET_SIZE = 524288`）。想放到更大芯片上：

### 条件 A：封装与接口
A30 这一代（ICH3，2001）的固件芯片一般是 **PLCC32 的 FWH 或 LPC flash**：

| 接口 | 典型器件 | 引脚 | 备注 |
| --- | --- | --- | --- |
| FWH（Intel 私有） | Intel **82802AB**（4 Mbit）/ 82802AC（8 Mbit） | PLCC32 | ICH3 支持 |
| LPC | **SST 49LF004A**（4 Mbit）/ 49LF008A（8 Mbit） | PLCC32 | 引脚兼容，协议不同 |

读芯片 ID 就能判断（0x90 命令）：

| ID | 厂商 |
| --- | --- |
| `0x89` | Intel（82802 系列 FWH） |
| `0xBF` | SST（49LF 系列 LPC） |
| `0x1F` | Atmel/Adesto（AT49BV/LV） |
| `0x20` | ST / Micron（M29W/M29F） |
| `0xC2` | Macronix（MX29LV） |

> 编程器读不出 ID 的话，说明它不是标准的 0x90 命令集器件（少见），或者夹具没接触好。

### 条件 B：芯片组的 decode
芯片换成 8 Mbit **不会自动多出 512 KB 可用空间**：
ICH3 的 LPC 桥里有一组寄存器决定"哪些 128 KB 块被映射到 4G 顶部"（`BIOS_CNTL` /
FWH 相关 decode 使能位）。这些是 **boot block 在复位后最早几毫秒内** 写进去的。
所以：

* 只换芯片 → 固件看到的仍然是顶部 512 KB（新芯片的上半部分）；
* 要吃满 1 MB → **必须改 boot block** 里的这些 PCI 写操作（这就是"有编程器才敢做"
  的典型例子）。

### 条件 C：镜像容器要跟着改
* `NAPI`/`MSIZ` 头里声明的镜像大小；
* 35 个模块的 27 B 头部 + `previous` 链要按新尺寸重排（`previous` 是按
  `size-1` 取模的偏移，换尺寸会全部失效）；
* 两处整片校验边界：标准 `sum8[0,0x2000)==0`（`0x1FFF`）、扩展
  `sum32[0x2000,0x7B000)==0`（`EXTD@0x691C4`，见 `docs/FLASHING.md`）——**新尺寸下
  边界值要重新确认**，`0x7B000` 是从现有 512 KB 镜像实测出来的，不是普适常数。

### 所以：**要不要换芯片？现在没必要**
现有镜像的空闲空间（实测，脚本可复现）：

| 区间 | 大小 | 用途 |
| --- | --- | --- |
| `0x02000–0x16504` | **82.8 KB** | 连续空闲（模块链之前） |
| `0x32055–0x354FD` | 13.2 KB | 模块间隙 |
| `0x62720–0x640EA` | 6.4 KB | oprom0/romexec1 之间 |
| `0x7B000–0x7CE95` | 7.6 KB | 模块表之后的填充区 |
| `0x7DB70–0x80000` | 9.1 KB | 尾部 |
| **合计** | **≈119 KB** | 远超 Plop(40 KB)/xTIDE(16 KB) 的需要 |

**换芯片的唯一真正理由**是"双镜像 A/B"（安全），不是"放得下"。

---

## 3. 值得加的四样东西

### 3.1 Plop Boot Manager（固件级 U 盘启动）★★★
* 它自带 USB 1.1/2.0 主机控制器驱动，本质是一个**选项 ROM + boot manager**；
* 塞进固件后，开机 POST 完 → Plop 起来 → 选 USB 设备 → 启动。
  这**直接兑现**"现代 U 盘启动"，而且不依赖任何外部介质；
* 体积约 40 KB，现有空闲区放得下；
* 风险：它是否与你这份 Phoenix 的 `INT 13h/INT 19h` 兼容，只能试。

### 3.2 xTIDE Universal BIOS（LBA48 / 大硬盘 / UDMA）★★★☆
* 开源（GPLv2，可自行编译），体积 8–16 KB；
* 给老 IDE 加 **LBA48（>128 GB 硬盘）**、更快的 PIO/UDMA 传输、多盘支持；
* 与 ICH3 的 IDE 控制器配合是它的常规用法（它就是个 INT 13h 挂接驱动）；
* 编译需要 NASM，我们可以在仓库里给出源码版本号 + 编译参数，二进制入库前先核算校验和。

### 3.3 iPXE 选项 ROM（现代网络启动）★★★
* 现有 Intel Boot Agent 4.0.22 只做 PXE 2.1（TFTP）。iPXE 能给
  **HTTP/HTTPS/iSCSI/NFS/AoE**、脚本化启动、TLS；
* 两种做法：**替换** `oprom1.ROM`（18,432 B 的槽位，iPXE 可裁到 ~60 KB 塞不下）
  或者**新增一个模块**（空闲区够）；
* 它的 UNDI 需要底层网卡驱动：iPXE 自带 `8086:1031` 附近的 Intel 驱动（`e1000`/`undionly`）。

### 3.4 A/B 双镜像（换 8 Mbit 之后）★★★
* 1 MB 芯片里放两份 512 KB 镜像：A = 原厂/稳定，B = 实验；
* 选择方式：CMOS 位（例如用 `/C` 清不掉的 NVRAM 字节）、或某个按键（POST 早期读键盘
  控制器 0x60）、或最后一次启动失败计数；
* 收益：**从此再也不需要编程器**——刷坏 B 就从 A 启动再刷回；
* 代价：改 boot block（复位后最先执行的那几十字节）+ 改 decode + 重排模块表。
  这正是 §2 里"条件 B/C"的完整实践。

---

## 4. 关键未知：模块是怎么被加载的

要注入任何东西，必须先知道"固件怎么找到并执行一个模块"。目前已经确认的事实：

| 事实 | 证据 |
| --- | --- |
| 模块头 27 B，字段含 `previous`/`type`/`load_segment`/`load_offset`/`expanded`/`packed`/`next_frag` | `scripts/bios_analyzer.py` 解析 35/35 个模块 |
| `load_segment` 只有 `{0, 4, 5, 7, 0xE, 0xF}` 六种取值 | 上面 §2 表格（`module_tool list`） |
| `oprom0`（ATI VBIOS）是**未压缩**的 70,656 B，`load_segment = 0` | 说明 option ROM 在固件里以"模块"形式存放 |
| 运行时 `0xC0000–0xDFFFF` 是影子 RAM，内容来自固件模块的搬运 | 传统 Phoenix 行为（**待验证**） |

**未知**：谁遍历模块链、`load_segment` 到底是什么（页号？64 KB 窗口索引？目标段？）、
注入的 ROM 要不要注册到 BBS/option ROM 扫描表。

这一层**有编程器就能用实验回答**，见 §5。

---

## 5. 第一步实验：2 KB 测试选项 ROM（工具已就绪，等一次刷写）

```bash
python3 scripts/mk_test_oprom.py blobs/test-oprom-2k.bin
# → 55 AA 04 + 打印 "A30 INJECT OK" + retf(AX=0, CF=0)，sum8 == 0
```

它只做两件事：用 `INT 10h` 在屏幕打印 `A30 INJECT OK`，然后正常返回。
**屏幕上出现这行字 = 注入路径通了**；没出现 = 没被扫描（不是崩溃，因为代码没跑）。

**位置 b（新增模块条目）现在有现成实现**：

```bash
python3 scripts/inject_module.py 'IBM-1EET73WW(1.19).rom' blobs/test-oprom-2k.bin \
    -o dist/inject-test.rom --type R --chain
# 或走构建器：python3 scripts/build.py --enable inject-test-oprom --tag inject --no-fl1
```

它会把 2 KB ROM 放在 `0x2000`（链首），把原链首 `bioscode3.ROM` 的 `previous`
指向新模块，并自动补回 `sum8` / `sum32`。实测差异只有三段：
`0x2000..0x281A`（新模块）、`0x16505`（bioscode3 的 previous 字节）、`0x691C4`（EXTD）。

三种注入位置，按"敢试程度"排序：

| 位置 | 做法 | 能证明什么 |
| --- | --- | --- |
| a. 空闲区 `0x7B000–0x7CE95` 里塞入 | 只写字节，不动任何表 | 固件是否会顺带扫描尾部空白区（大概率不会，但最安全） |
| b. 新增一个模块条目 | 抄 `oprom` 类模块的 `type`/`load_segment`，改 `previous` 链 | 模块链遍历逻辑是否接受追加 |
| c. 顶替一个无用模块 | 例如某个 `logo*`（纯数据、不执行） | 是否"存在即加载"（注意：这可能让 SETUP 图标异常） |

**先做 a，再做 b**；每一步都保留上一版可用镜像，并记录"没注入时也正常"作为对照。

判读矩阵：

| 现象 | 结论 |
| --- | --- |
| 出现 `A30 INJECT OK`，且启动正常 | 路径通，可以继续塞 Plop |
| 不出现，但启动正常 | 没被扫描/加载（换 b 位置再试） |
| 不出现，且不 POST | 加载逻辑被破坏（回编程器，改放 a 位置） |

---

## 6. coreboot：已核实「不是现成路」

查 coreboot 主干的目录（`gh api` 实测）：

* `src/northbridge/intel/` = `broadwell common e7505 gm45 gm965 haswell i440bx i945
  ironlake pineview sandybridge x4x` —— **没有 i830MP**（A30 的北桥）；
* `src/southbridge/intel/` = `bd82x6x common i82371eb i82801dx i82801gx i82801hx
  i82801ix i82801jx i82870 ibexpeak lynxpoint wildcatpoint` —— **没有 ICH3（i82801ca）**；
* `src/mainboard/lenovo/` 最老的是 `t60`/`x60`（i945，2006）；A30 是 2001 年。

结论：移植 coreboot 要写北桥 RAM init（830MP 的 SDRAM 控制器没有任何公开寄存器文档）
+ ICH3 southbridge + H8 EC 支持 + ACPI/热管理。**不是"打补丁"能到的地方**，
属于"另立一个项目、以月计"。

---

## 7. 路线图

| 阶段 | 内容 | 需要的条件 | 验证方式 |
| --- | --- | --- | --- |
| **P0** | 读原片 3 份 dump + 记录芯片 ID/型号 | 编程器 | 三份 SHA256 一致 |
| **P1** | 注入 2 KB 测试 ROM（位置 a → b） | P0 | 屏幕出现 `A30 INJECT OK` |
| — | ✅ **工具已实现**：`scripts/inject_module.py` + `patches/60-inject-test-oprom.json`，生成的镜像 36 个模块、链 2 条可遍历、两处校验和 0 | 仓库内即可 | `python3 scripts/build.py --enable inject-test-oprom --tag inject` |
| **P2** | 注入 Plop（40 KB）→ 固件级 USB 启动 | P1 成功 | 能从 U 盘启动 |
| **P3** | 按需注入 xTIDE / iPXE | P1 成功 | 大硬盘可识别 / HTTP 启动 |
| **P4** | 换 8 Mbit + 改 decode + A/B 双镜像 | P0 + 会改 boot block | A 挂了能从 B 启动 |
| **P5** | Setup 隐藏项（需先逆向 `setup0`） | 单独的工作 | 见 `docs/MODERN_BOOT.md` §3 |

**为什么把 P1 放在最前面**：它是唯一一个"花一次刷写就能回答一个大问题"的实验 ——
在它之前，所有关于注入的讨论都只是假设。

---

## 8. 每次刷写的安全规则（即使有编程器）

1. 有原片 dump（3 份、SHA256 一致）才动手；
2. 默认只改 `0x2000` 以上；要改 boot block 时，先单独做一版"只改 boot block 但
   功能不变"的镜像并验证能启动；
3. 每次改完必须满足：标准校验 `sum8==0`、扩展校验 `sum32==0`、
   模块链 35/35（`python3 tests/test_pipeline.py`）；
4. 上机顺序：先确认能 POST，再确认注入内容出现，最后才谈功能；
5. 一份镜像最多同时引入一个新变量（新 ROM / 新 boot block / 新芯片，三者分开验证）。
