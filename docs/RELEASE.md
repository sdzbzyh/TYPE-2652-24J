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
