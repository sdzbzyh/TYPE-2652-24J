# 上机验证阶梯（软刷限定）

> 前提：**只允许软刷**（`1euj16us.exe` / 危机软盘 + PHLASH16）。没有编程器，
> 所以每一步都必须"能靠软盘回去"。本文按**失败也能救**的顺序排列，
> 每一步都写了"看到什么算通过、看到什么立刻停"。

在开始之前，请先确认 `python3 tests/test_pipeline.py` 全绿 —— 那是软件层能证明的全部。

---

## 第 0 步：造一张危机盘，并证明它**能启动**（这一步不做完，后面别做）

```bash
python3 scripts/updater_extract.py 1euj16us.exe output/updater
ls output/updater/floppy/          # 官方 FAT12 软盘镜像内容
```

把 `output/updater/floppy/1EUJ16US.IMG` 写到 1.44 MB 软盘（或 U 盘 + 软盘仿真）：

```bash
# Linux
dd if=output/updater/floppy/1EUJ16US.IMG of=/dev/fd0 bs=18k
```

* **通过标准**：能引导到 PC-DOS、看到 `A:\>`，且 `PHLASH16.EXE`、`$0182000.FL1`、
  `PROD.DAT` 都在（`dir` 能看到）。
* **不通过**：软驱/软盘有问题 —— 换盘重来，不要抱着"到时候再试"的心态刷写。

这一步是整条链唯一真正重要的保险。仓库里 `1euj16us.exe` 与官方 `$0182000.FL1`
都在，所以这张盘**任何时候都能重造**。

---

## 第 1 步：用官方 FL1 空刷一次（验证刷写链路本身）

目的：把"我的机器/软驱/PHLASH16 能不能正常刷"和"我的镜像对不对"这两件事分开。

```
A:\> PHLASH16 /mode=3 /p /s /cs /exit $0182000.FL1
```

* **通过**：刷完自动重启，`1EET73WW (1.19)` 版本号不变，机器正常。
* **不通过**：问题在链路（软盘、电池电量、CMOS 设置、`/cs` 兼容性），
  **先解决它，不要碰自制镜像**。

> 电量：PHLASH16 会检查电池。接电源、电池在位且电量 > 50% 再刷。

---

## 第 2 步：刷 `identity` 镜像（应当"什么变化都没有"）

```bash
python3 scripts/build.py --no-fl1                                   # → dist/1EET73WW-identity.rom
# 该文件 SHA256 必须与官方 IBM-1EET73WW(1.19).rom 完全相同：
sha256sum dist/1EET73WW-identity.rom 'IBM-1EET73WW(1.19).rom'
```

既然逐字节相同，这一步本质上和第 1 步重复；它的价值是**证明"我们自己打包的 .FL1
也能被刷写器接受"**（打包器是我们写的，官方 `.FL1` 不是）。所以要刷的是：

```bash
python3 scripts/build.py --release --tag release     # 生成 dist/1EET73WW-release.FL1
```

但**先刷 identity 的 FL1**（`--release` 之前的版本，即不带任何补丁的那个），
确认"自制容器能被 PHLASH16 吃下去且回读一致"，再去动真格的内容。

* **通过**：刷完一切如常，重启后 `1EET73WW (1.19)` 仍在。
* **不通过**：说明容器打包有问题（尽管回读校验通过）—— 此时机器仍可救（引导块未动），
  用第 0 步的软盘刷回官方 FL1。

---

## 第 3 步：刷发布镜像

```bash
python3 scripts/build.py --release
cp dist/1EET73WW-release.FL1 /media/floppy/\$0182000.FL1    # 覆盖官方文件（先备份！）
```

```
A:\> PHLASH16 /mode=3 /p /s /cs /exit $0182000.FL1
```

* **通过**：POST 时原本 `FOR EVALUATION ONLY. NOT FOR RESALE.` 的位置显示
  `Unofficial community build (Arena)`；版本号仍是 `1EET73WW (1.19)`；
  进 Setup、进系统、风扇/电池/ACPI 一切正常。
* **部分通过**（文案没变但没坏）：说明该字符串在 POST 流程里没被用到，
  记录现象即可，不算失败。
* **不通过**（不亮 / 花屏 / 卡在 POST）：立刻断电，用第 0 步软盘 +
  官方 `$0182000.FL1` 恢复（`/BBL` 不要加）。

---

## 第 4 步（可选，逐项加）：实验补丁

一次只加一个，每次刷完都跑一遍"关机 → 冷启动 → 进 Setup → 进系统"：

| 补丁 | 命令 | 上机看什么 |
| --- | --- | --- |
| 开机画面 | `--enable boot-logo` | POST 的 IBM ThinkPad 画面是否变成深蓝 + 几何 A；若花屏/黑屏说明 BMP 不被接受，回滚 |
| ACPI 常量 | `--enable acpi-kou-constant` | `dmesg \| grep -i acpi` 有无新错误；风扇行为是否异常 |

`boot-logo` 的图**结构合法**（`bmp_tool check` 通过、长度与 `0x436+w*h` 精确一致），
但"BIOS 是否按 8bpp 索引 + 调色板正确绘制"只能上机看。

---

## 记录表（建议复制到 issue 里填）

| 步骤 | 日期 | 结果 | 备注（现象 / 屏幕照片 / 版本号） |
| --- | --- | --- | --- |
| 0 危机盘可启动 | | | |
| 1 官方 FL1 空刷 | | | |
| 2 自制容器（identity） | | | |
| 3 发布镜像 | | | |
| 4a boot-logo | | | |
| 4b acpi-kou-constant | | | |

**在这些格子被填上之前，仓库里所有镜像都只是"结构上正确"，不是"验证过能用"。**
