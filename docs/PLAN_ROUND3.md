# Round 3 计划：要增 / 要改 / 要删的具体项目

> 本文是**待确认清单**，不是已完成的工作。每一条都标了目标偏移、改法、风险级、
> 依赖与验证手段；风险分级沿用 `docs/FLASHING.md`（R0 只读 / R1 原地改 /
> R2 结构改 / R3 重压缩 / R4 危险，明确不做）。
> 当前基线：`e681f60`（LH5 编码器 + 原位重压缩 + FL1 重打包已就绪）。

---

## 0. 现状速览（不改动，作为对照）

| 已有补丁 | 目标 | 方式 | 风险 |
| --- | --- | --- | --- |
| `00-identity` | — | 空补丁，构建必须与官方 SHA256 逐字节一致 | R0 |
| `10-vbios-oem-string` | `0x4ECF7`（oprom0 内 `lxibm.ven`） | 等长替换 + Option ROM 校验和重算 | R1 |
| `20-acpi-kou-constant` | `0x71FFC`（TP-SSDT2 的 `KOU1/KOU2` 返回值） | 1 字节 + ACPI 校验和重算 | R1（语义待 iasl 确认） |
| `30-strings0-banner` | strings0 `0x1587` | 等长替换 + 重压缩 + **原位**写回 | R1/R3 |
| `90-demo-module-relocate` | display0 | 纯搬移演示 | R2 |

---

## 1. 计划**新增**：固件补丁

### 1.1 `40-microcode` —— 更新 CPU 微码（价值最高）

已确认的事实：**`update0.ROM`（未压缩，`0x750A9` 起，10,256 B）就是 Intel 微码容器**，
里面能直接看到 Intel 微码更新头（`ver=1 / revision / BCD date / processor signature`）：

| 偏移 | revision | date（BCD） | processor signature | 含义 |
| --- | --- | --- | --- | --- |
| `0x0000` | `0x0B` | 2000-04-05 | `0x00000686` | Coppermine |
| `0x1002` 附近 | ? | ? | `0x000006B1` | Tualatin (PIII-M) |
| `0x1803` 附近 | ? | ? | `0x000006B4` | Tualatin |
| `0x2004` | `0x02` | 2002-11-01 | `0x000006B4` | Tualatin（最新的一条） |

**要做的事**
1. 新增 `scripts/microcode_tool.py`：把 `update0.ROM` 解析成条目表
   （`list` / `verify`（Intel 32 位和校验 = 0）/ `extract` / `replace` / `append`），
   把上面"条目边界还在猜"变成确定结论；
2. 从可信来源取更新的 PIII-M 微码（`0x6B1` / `0x6B4`，Intel 官方 microcode 包里对应
   `cpu006B1_plat..` / `cpu006B4_plat..`），**按 SHA256 固定**；
3. 用新微码替换同 signature 的旧条目（保持槽位大小不变 → 仍是 R1 纯数据替换）；
4. manifest 记录：旧/新 revision、date、signature、来源 URL、SHA256、许可说明。

**风险** R1。**验证**：`microcode_tool verify` 校验和 = 0 + 条目表与原文一致 +
`--all` 构建链校验通过。**收益**：CPU 勘误修复、稳定性（2001 年的板子跑更新的 PIII-M 是常见升级）。

### 1.2 `50-boot-logo` —— 换开机画面（最直观）

已确认的事实：`logo9/logo10/logo11` 都是**标准 8bpp BMP**（`42 4D` = "BM"，
`BITMAPINFOHEADER`，调色板从 `0x36` 起 256 项，像素从 `0x436` 起）：

| 模块 | 尺寸 | 展开长度 | 结构校验 |
| --- | --- | --- | --- |
| `logo9.ROM` | 268 × 180 | 49,318 B | `0x436 + 268×180 = 49,318` **完全吻合** |
| `logo10.ROM` | 272 × 36 | 10,870 B | `0x436 + 272×36 = 10,870` 吻合 |
| `logo11.ROM` | 244 × 27 | 7,666 B | 吻合 |

其余 `logo0..logo8` 是 Phoenix Graphics（`50 47` = "PG"）小图标（6×6 … 32×44），
属于 SETUP 界面图标，**不动**。

**要做的事**
1. 新增 `scripts/bmp_tool.py`（纯 Python，不依赖 PIL）：校验/生成 8bpp BMP、
   把 PNG/原始像素转成目标尺寸的兼容 BMP、检查调色板与行对齐；
2. 新补丁 `50-boot-logo`：替换 `logo9`（主画面）+ 可选 `logo10`/`logo11`（文字横幅）；
3. 尺寸与位深必须与原图一致；压缩后若塞不进原槽位就自动走搬移（已实现）。

**风险** R1（同尺寸同 bpp 只改像素）→ 实际会触发 R2/R3（重压缩或搬移）。
**验证**：BMP 结构校验 + 重压缩闭环 + 链校验；只能上真机看效果。
**待定**：换成什么图（见 §5 的决策点）。

### 1.3 `60-cpu-speed-strings` —— CPU 频率串表（需先做引用分析）

`strings0` 的 `0x160C–0x1683` 是 9 条 CPU 频率串：
`733/1000MHz … 800/1266MHz`。A30 的 CPU 可换（PIII-M 到 1.2 GHz 很常见），
但表项是"按 FSB × 倍频"列出来的枚举。

**要做的事**：先定位引用这张表的代码/表项（`setup0`/`template0`/`bioscode*` 中的
偏移数组），确认是"等长枚举"还是"由 CPUID 查表"。
- 若是**查表枚举**且表项定长 → 可等长替换个别串（如把 `800/1266MHz` 改成
  `866/1333MHz`），R1；
- 若表结构复杂 → 降级为"仅在文档里记录，不改"。

**风险** R2/需研究。**收益** 中等（只影响显示，不影响频率）。

### 1.4 `70-post-prompts` —— POST 提示文本（可选，价值低）

`strings0` 里可等长替换的可见文案，例如：

| 偏移 | 原文 |
| --- | --- |
| `0x0AFF` | `Press <F1> to Setup` |
| `0x0B29` | `Press <F1> to resume,  <F2> to Setup,  <F3> for previous screen` |
| `0x123A` | `Press <F11> to invoke the IBM Product Recovery program` |
| `0x1271` | `Press <F12> to choose temporary boot device` |

**要做的事**：只做等长文案替换（例如加 `(mod)` 标记，或修正语法），
**不改**任何默认值/行为。**风险** R1。**打架风险**：和 §1.2 的 banner 补丁改同一个模块，
需要保证两处编辑不冲突（同模块多次编辑已在 `build.py` 里按 `find_hex` 串行处理）。

### 1.5 明确**不做**的固件改动（R4）

| 项目 | 为什么不做 |
| --- | --- |
| 改 boot block / 复位向量 / `/BBL` 刷写 | 软刷救不回，只能上编程器 |
| 改 `BBID` / `1EET73WW` 标识 | PHLASH16 会拒绝（`BBID is different`），且危机盘认不出 |
| ATI VBIOS 时序 / 显存配置 | 无实机验证手段，风险 > 收益 |
| CPU 电压 / 倍频 | 属于 EC + 硬件，BIOS 层改不了 |
| EC 固件（`$0182000.FL2` / `1EHT20WW`） | 走 `ECTLUPTP.EXE` 另一条刷写链路，且失败后果不同；另立项目 |
| 48-bit LBA / EDD 3.0 | 2001 年的 IDE 代码里没有这套结构，不是打补丁能"加"的能力 |

---

## 2. 计划**新增**：工具与基础设施

| 新增文件 | 作用 | 为什么需要 |
| --- | --- | --- |
| `scripts/microcode_tool.py` | 解析/校验/替换 `update0` 里的 Intel 微码条目 | 把"条目边界还在猜"变成确定结论；校验和可自检 |
| `scripts/bmp_tool.py` | 8bpp BMP 校验与生成（含调色板、行对齐、尺寸换算） | 换开机画面必须保证 BMP 结构合法，否则 BIOS 画不出来 |
| `patches/README.md` | 每个补丁的目标/偏移/期望字节/风险级/验证方法一张表 | 让补丁目录变成可审阅的清单（现在是散落的 JSON） |
| `docs/PATCHES.md` | 同上，但带原理解释与回滚说明 | 面向"我要不要刷"的读者 |
| `blobs/`（可选，见 §5） | 外置二进制（微码 bin、源图） | 保持 `patches/*.json` 纯文本、可 diff |
| `build.py --no-optional` | 跳过需要外部 blob 的补丁 | 没网/没 blob 时仍能构建发布集 |
| CI 新增两步 | `microcode_tool verify`、`bmp_tool check`（无 blob 时 skip 不失败） | 让"外部依赖缺失"不等于 CI 挂 |

---

## 3. 计划**修改**：现有内容

| 文件 | 改什么 | 原因 |
| --- | --- | --- |
| `patches/20-acpi-kou-constant.json` | 用 `iasl` 反编译/回编译验证 `KOU1/KOU2` 语义；验证不过就标 `demo`、不进发布集 | 现在的 `0x64→0x5F` 只是"演示减法"，语义没确认 |
| `patches/30-strings0-banner.json` | 文案从"Unofficial community build (Arena)"改为更中性的版本标识（见 §5） | 现在是占位串 |
| `scripts/build.py` | 增加"发布集"概念：`--release` = 只构建人工批准的补丁；`--all` 保留给实验 | 避免 `--all` 把 demo 混进可刷镜像 |
| `scripts/module_tool.py` | `replace` 增加 `--verify-roundtrip`（改完立刻重压+回读比对） | 压缩模块改错时更早暴露 |
| `docs/BIOS_MOD_GUIDE.md` §6 | 补上"PHLASH16 的 `/CS` 是零和校验、且在编程之前"的证据链 | 现在只写了结论 |
| `docs/FLASHING.md` §2 | 同上，并把"扩展校验可调字段"的假设与反汇编下一步写清楚 | 读者要能判断风险 |
| `README.md` | 加一行"发布镜像包含哪些补丁" | 现在要靠 manifest 才能知道 |

---

## 4. 计划**删除**

| 文件/条目 | 处理 | 理由 |
| --- | --- | --- |
| `patches/90-demo-module-relocate.json` | **删除**，能力保留在 `module_tool.py replace` | 它是早期验证搬迁链路的脚手架；`--all` 会把 display0 白搬一次，污染发布镜像 |
| 文档里"LH5 编码器未实现"的残留表述 | 清理 | 已完成（§见 GUIDE §8） |
| `docs/ANALYSIS_AND_ROADMAP.md` 里已过时的路线图段落 | 标注"以本文件与 `BIOS_MOD_GUIDE.md` 为准" | 避免两份路线图打架 |

---

## 5. 需要你拍板的三个点

1. **外置二进制是否入库？**
   - (a) `blobs/` 入库（微码 ~2–12 KB + 一张 logo BMP，仓库仍很小，构建完全离线可复现）；
   - (b) 不入库，用 `scripts/fetch_blobs.py` 按 SHA256 拉取（仓库干净，但构建依赖网络、
     且 Intel 微码有版权/再分发顾虑）。
   我的建议：**微码不入库**（版权 + 只做校验和固定），**logo 源图入库**（自己的图，无版权问题）。

2. **开机画面换成什么？**
   - (a) 保持 IBM 原图，只做"通道 + 示例图"（最保守）；
   - (b) 换成纯色/极简自绘（去掉 2001 年的 IBM 商标与型号字样）；
   - (c) 你给图。
   我的建议：**先 (b)**，把三类尺寸（268×180 / 272×36 / 244×27）各做一版极简图，
   真机确认能显示后再考虑换成你的图。

3. **发布集包含哪些补丁？**
   我的建议：`identity` + `vbios-oem-string` + `strings0-banner`（+ 之后验证过的微码、logo）；
   `acpi-kou-constant` 在 `iasl` 确认前只当 demo，不进发布集。

---

## 6. 执行顺序与验收

| 阶段 | 内容 | 交付物 | 验收 |
| --- | --- | --- | --- |
| **P1** | 工具 + 文档（无固件风险） | `microcode_tool.py`、`bmp_tool.py`、`patches/README.md`、`docs/PATCHES.md`、`build.py --release`、CI 两步 | identity 仍逐字节等于官方；CI 全绿；工具对官方镜像 `verify` 通过 |
| **P2** | 数据类补丁 | `40-microcode`、`50-boot-logo` | `--all` 链 35/35、FL1 回读一致、微码条目校验和 = 0、BMP 结构校验通过 |
| **P3** | 表结构类（需研究） | `60-cpu-speed-strings`（可能降级为"不改"）、`70-post-prompts` | 同上 + 引用表分析报告 |
| **P4** | 真机验证前置 | 危机盘实测记录（`docs/FLASHING.md` 增"实测记录"小节） | 官方 FL1 能刷回、能启动 |

每个阶段都会重复同一条底线：**`identity` 构建必须与官方 ROM 逐字节相同**，
`--all` 后模块链 35/35、Option ROM / ACPI / 标准校验和全 0、FL1 容器回读一致。
