# modern-1.0

预设 `modern`：「完整现代化」镜像：把所有已实现且结构可验证的改造一次装上

生成时间（UTC）：2026-12-29T03:01:20+00:00
基线：`IBM-1EET73WW(1.19).rom`（SHA256 `70f33fac79b4c436d1df8bb9a841ea577f18f497667d013aa94b6ed80c564903`）

## 装了什么

- `vbios-oem-string`
- `strings0-banner`
- `boot-logo`
- `acpi-kou-constant`
- `inject-test-oprom`

## 产物

| 文件 | 大小 | SHA256 |
| --- | --- | --- |
| `1EET73WW-modern.FL1` | 436187 B | `46c63058097d90e7f5c8a3dc6466ffb30908bf0d43702173815db4e45a2b0157` |
| `1EET73WW-modern.rom` | 524288 B | `cb24a3a0b2cb44c1a2d57500a673099673ce5c15a9ad16cdc528d118917a33c1` |
| `modern.manifest.json` | 9500 B | `b6bda37ca52f2b71cdd0886db3bee1a092cc027c73b8d99bdc22fc335adcebfc` |

## 与官方镜像的差异

共 **9 段 / 17603 B**（占 524288 B 的 3.36%）：

```
0x02000..0x0281A     2075 B
0x16505..0x16505        1 B
0x4ECF7..0x4ECFF        9 B
0x60004..0x60004        1 B
0x691C4..0x691C7        4 B
0x70958..0x71AF2     4507 B
0x71FD3..0x71FD3        1 B
0x71FFC..0x71FFC        1 B
0x778E7..0x7A3E2    11004 B
```

- `[0x0,0x2000)` 引导块区与官方**逐字节相同**；`1EET73WW` 版本串原样；
- 标准校验 `sum8[0,0x2000)==0`、扩展校验 `sum32[0x2000,0x7B000)==0`；
- 模块链可完整遍历（`module_tool verify`）。

## 怎么刷（务必先读 `docs/VERIFICATION.md`）

1. 先用官方 `$0182000.FL1` 做一张**能启动**的危机盘；
2. `PHLASH16 /mode=3 /p /s /cs /exit $0182000.FL1`（把本目录的 `.FL1` 改名替换）；
3. 失败/异常：危机盘 + 官方 `$0182000.FL1` 回滚。

## 可复现性

`.rom` 与 `.FL1` 是**确定性**的：同样的输入 + 同样的预设 → 同样的 SHA256。
`*.manifest.json` 里含 `generated_utc` 时间戳，因此它的哈希每次构建都会变（内容除该字段外一致）。

## 边界

- **未在真实 A30 上验证过**。所有结论都只是「结构上正确」。
- 详情、逐补丁原理与已知风险见 `docs/RELEASE.md`、`docs/PATCHES.md`。
