# 发布镜像说明（release set）

> 这份文档只讲"发布集里到底有什么、怎么复现、刷之前要知道什么"。
> 刷写步骤与风险分级见 `docs/FLASHING.md`，逐补丁原理见 `docs/PATCHES.md`。

---

## 1. 怎么生成

```bash
python3 scripts/build.py --release        # → dist/1EET73WW-release.rom + .FL1 + manifest
python3 tests/test_pipeline.py            # 24 项结构自检（约 4 秒）
```

发布集 = `patches/*.json` 里标了 `"release": true` 的补丁。当前是 3 个：

| 补丁 | 效果 |
| --- | --- |
| `identity` | 空补丁，只用来验证构建链路没跑偏 |
| `vbios-oem-string` | ATI VBIOS 里的 `lxibm.ven` → `type2652j`（12 B 等长 + Option ROM 校验和） |
| `strings0-banner` | POST 文案 `FOR EVALUATION ONLY. NOT FOR RESALE.` → `Unofficial community build (Arena)`（36 B 等长，模块重压缩后原位写回） |

**故意不进发布集**：`acpi-kou-constant`（语义未确认）、`boot-logo`（未上机看过效果）。
想试它们就 `--enable acpi-kou-constant` / `--enable boot-logo`。

### 当前产物（可复现，任何人重跑应当得到同样的哈希）

```
dist/1EET73WW-release.rom   524288 B   SHA256 0d70fde17d9225af44ee3029aea9a428e80928de1106b9d3d855be105d7d8ae1
dist/1EET73WW-release.FL1   439392 B   SHA256 159dcbe3ff0bf337a71c549a25b39a3ba42703472f679d0fa8446e484f2da974
```

（`.FL1` 里含 `generated_utc` 之外的所有字段都是确定性的；`.FL1` 只依赖输入文件与补丁，
不含时间戳，所以哈希同样可复现 —— 已连续两次构建核对。）

---

## 2. 这个镜像和官方镜像的差异（逐字节）

`scripts/diff_report.py` 输出的全部差异就是下面这些，没有别的：

| 偏移 | 长度 | 落在 | 原因 |
| --- | --- | --- | --- |
| `0x4ECF7..0x4ECFF` | 9 B | `oprom0.ROM`（ATI VBIOS） | 12 B 字符串替换里实际不同的 9 个字节 |
| `0x60004` | 1 B | `oprom0.ROM` 末尾 | Option ROM 校验字节，重算后从 `0x58` 变 `0xF0` |
| `0x691C4..0x691C7` | 4 B | `romexec0.ROM` 的 `EXTD` 结构 | 扩展校验"余额字段"：把 `[0x2000,0x7B000)` 的 32 位累加补回 0（见下） |
| `0x778E7..0x7A3E2` | 11,004 B | `strings0.ROM` | 明文改 36 B 后重新压缩，整块压缩流变化（槽位长度不变，原位写回） |

关于 `0x691C4`：两个官方样本都满足 `sum32LE[0x2000,0x7B000) == 0`，且该字段的值
恰好等于"区间其余部分之和的相反数" —— 说明它的定义就是让区间和到 0 的余额。
补丁改了区间内容，就必须把它补回来，否则会留下一个"官方镜像都不满足"的状态。
（PHLASH16 是否检查这一项，离线无法证明；manifest 里标 `verified: false`。）

**`[0x0,0x2000)` 引导块区一个字节都没动**，所以标准校验和（`0x1FFF`）保持 `0x28` 不变。
`1EET73WW` 的版本串、`BBID`、boot block 全部原样 —— 这一点很重要：
PHLASH16 的 `/cs`、危机盘、`PROD.DAT` 认的都是这些。

`.FL1` 的打包方式也做了同样的"最小差异"处理：保留原厂 FL1 解压镜像的
`[0,0x2000)`（那是 FL1 自己的引导块头部变体）和末尾 2,438 B 附加表（`ZQDS`/`ZFLPF`），
只把 `0x2000` 以上换成构建镜像。所以把我们的 `.FL1` 和官方 `.FL1` 都解压、
逐字节比较，差异同样**恰好**是上表那 3 段。

---

## 3. 上机后应该看到什么

* POST 阶段多了一行/改了一行文案：原本 `FOR EVALUATION ONLY. NOT FOR RESALE.` 的位置
  显示 `Unofficial community build (Arena)`。**位置、字体、颜色都不变**（等长、同槽位）。
* `ATICIM`/某些 ATI 工具里 VBIOS 的 OEM 标识会显示成 `type2652j`。
* 其余一切（开机画面、Setup 界面、风扇、电池、ACPI、EC）**看不出任何变化** ——
  因为这些字节没被动过。

## 4. 上机后可能出问题的地方（诚实清单）

| 症状 | 可能原因 | 处理 |
| --- | --- | --- |
| `/cs` 拒绝刷写 | 校验没过 | 不加 `/cs` 重试，或先用官方 FL1 确认刷写链路本身没问题 |
| 文案位置显示乱码 | 该位置字体/宽度与原来不同（等长不等于等宽字形） | 用官方 FL1 回滚，改用更短的 ASCII 串 |
| 刷完不亮 | 极罕见（引导块未动，理论上可救） | 危机盘恢复官方 FL1 |
| 一切正常但感觉没变 | 很可能真的就只有那一行字变了 | —— |

## 5. 回滚

见 `docs/FLASHING.md` §"回滚"：危机软盘 + 官方 `$0182000.FL1`（仓库根部就有，
SHA256 `0d432098…a24f0c`），`PHLASH16 /mode=3 /p /s /exit $0182000.FL1`。
**先做一张能启动的危机盘并确认它能进 DOS**，再刷任何自制镜像。

## 6. 为什么发布集这么"小"

因为能**证明安全**的东西本来就不多：

* 微码已经是社区库最新版（见 `docs/PATCHES.md` §6），没有可升的；
* 开机画面、ACPI 常量、CPU 倍频表这些要么没验证手段、要么语义不明，
  做成可选项而不是塞进发布集；
* boot block / `BBID` / EC 固件属于"刷坏就救不回来"，明确不做。

宁可发布一个"只改了两处、每处都能逐字节解释"的镜像。

---

## 7. 「完整现代化」镜像（`--preset modern`）

这是**一版把所有已实现、且结构可验证的改造一次装上**的镜像 —— 就是"现在能给你的
最完整的现代化固件"。它不等于"功能全齐"：USB 启动需要第三方 ROM（见 §8），
Setup 隐藏项需要逆向（见 `docs/MODERN_BOOT.md`）。

```bash
python3 scripts/build.py --preset modern --tag modern
# → dist/1EET73WW-modern.rom + .FL1 + manifest
```

### 里面装了什么

| 补丁 | 上机后应该看到 |
| --- | --- |
| `vbios-oem-string` | ATI VBIOS 的 OEM 标识变成 `type2652j`（某些 ATI 工具/驱动信息里可见） |
| `strings0-banner` | POST 阶段原本 `FOR EVALUATION ONLY. NOT FOR RESALE.` 那行变成 `Unofficial community build (Arena)` |
| `boot-logo` | 开机画面从 IBM ThinkPad 三色条纹换成深蓝渐变 + 几何 A（268×180，同尺寸同 bpp） |
| `acpi-kou-constant` | SSDT 里 `KOU1/KOU2` 的返回值 `0x64 → 0x5F`（语义未确认，仅作链路演示） |
| `inject-test-oprom` | POST 时屏幕多一行 **`A30 INJECT OK`**（如果固件会执行注入的模块；见 §8） |

### 成品已入库：`releases/modern-1.0/`

```bash
python3 scripts/package_release.py --preset modern --name modern-1.0   # 重新打包
```

```
releases/modern-1.0/
├── 1EET73WW-modern.rom        512 KB 完整镜像
├── 1EET73WW-modern.FL1        436 KB BCPVPD 容器（给 PHLASH16）
├── modern.manifest.json       逐补丁 before/after 记录
├── SHA256SUMS
└── README.md                  这一版是什么、怎么刷、风险
```

`.rom` / `.FL1` 是确定性的（重建得到相同 SHA256，自检里有断言）；
manifest 含时间戳所以哈希每次不同。

### 产物哈希（可复现）

```
1EET73WW-modern.rom   524288 B  cb24a3a0b2cb44c1a2d57500a673099673ce5c15a9ad16cdc528d118917a33c1
1EET73WW-modern.FL1   436187 B  46c63058097d90e7f5c8a3dc6466ffb30908bf0d43702173815db4e45a2b0157
```

### 与官方镜像的全部差异（9 段，共 17,603 B）

```
0x2000..0x281A     oprom3（注入的 2 KB 测试 ROM）
0x16505            原链首 bioscode3 的 previous 字节
0x4ECF7..0x4ECFF   oprom0（ATI VBIOS）里的 OEM 串
0x60004            oprom0 末尾的 Option ROM 校验字节
0x691C4..0x691C7   romexec0 里的 EXTD 扩展校验余额字段
0x70958..0x71AF2   logo9（新开机画面，重压缩后原位写回）
0x71FD3 / 0x71FFC  acpi2 里 SSDT 常量与其表校验和
0x778E7..0x7A3E2   strings0（改文案后重压缩）
```

**`[0x0,0x2000)` 引导块区与官方逐字节相同**，`1EET73WW` 版本串原样，
标准校验 `sum8==0`、扩展校验 `sum32==0`、模块链 36/36（2 条链）。
自检里这些都有断言：`python3 tests/test_pipeline.py` 的 `[7]` 段。

### 刷之前请务必

1. 先按 `docs/VERIFICATION.md` 第 0 步做一张**能启动**的危机盘；
2. 用 `--release` 镜像先验证"自制容器能被 PHLASH16 接受"；
3. 再刷这版 modern。它一次性引入 5 个变量 —— **出问题时不容易定位是哪一项**。
   想分步定位就按 §6 逐个 `--enable`。

---

## 8. 把 USB 启动放进固件（`--preset modern-usb`）

固件本身**没有** USB-HDD/USB-CD 启动能力（只有 USB FDD，见 `docs/MODERN_BOOT.md` §1）。
要在固件层面补上，只能注入第三方选项 ROM。本仓库**不替你分发**这些 ROM
（Plop 是闭源免费软件、xTIDE 是 GPLv2、iPXE 是 GPLv2+），但已经把"注入位"做好了：

```bash
mkdir -p local
cp <你的 rom> local/user-oprom.bin        # 必须是标准 55 AA 选项 ROM，≤ 64 KB
python3 scripts/build.py --preset modern-usb --tag modern-usb
```

`patches/70-inject-user-rom.json` 会把它作为新模块 `oprom3` 放进 `0x2000` 的空闲区、
挂进模块链，并自动补回两处整片校验和。`local/` 已在 `.gitignore` 里。

**前提**：注入的 ROM 必须被固件执行 —— 这正是 `inject-test-oprom` 那行
`A30 INJECT OK` 要验证的事。所以顺序是：先刷 `modern`，看到那行字，再换成你的 ROM。

候选 ROM（自行获取）：

| ROM | 作用 | 许可 | 备注 |
| --- | --- | --- | --- |
| Plop Boot Manager（`plpbt.bin`） | 固件级 USB 1.1/2.0 启动 + 启动菜单 | 闭源免费 | 直接解决"U 盘启动" |
| xTIDE Universal BIOS（`ide_at*.bin`） | LBA48/大硬盘/UDMA 的 INT 13h 扩展 | GPLv2 | 需要 NASM 自行编译（本沙箱无 nasm，未内置） |
| iPXE（裁剪版 `.rom`） | HTTP/HTTPS/iSCSI/NFS 启动 | GPLv2+ | 体积大，可能塞不进 82 KB 空闲区 |
