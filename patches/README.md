# patches/ —— 补丁定义（可审阅清单）

每个 `*.json` 就是一个补丁，`python3 scripts/build.py --enable <id>` 应用它。
构建产物在 `dist/`（`.gitignore` 里），manifest 会逐字段记录实际发生了什么。

```bash
python3 scripts/build.py --release      # 发布集（"release": true 的补丁）
python3 scripts/build.py --all          # 全部补丁（含实验项）
python3 scripts/build.py --enable boot-logo --fix-extended
```

## 现有补丁

| 文件 | id | 默认 | 发布集 | 类型 | 目标 | 具体改法 | 风险 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `00-identity.json` | `identity` | ✅ 开 | ✅ | `none` | — | 空补丁：验证"构建 == 官方镜像" | R0 |
| `10-vbios-oem-string.json` | `vbios-oem-string` | 关 | ✅ | `bytes` | ROM `0x4ECF7`（oprom0 内 `lxibm.ven`，全 ROM 唯一） | 12 B 等长替换 + Option ROM 校验和重算 | R1 |
| `20-acpi-kou-constant.json` | `acpi-kou-constant` | 关 | ❌ demo | `bytes` | ROM `0x71FFC`（TP-SSDT2 里 `KOU1/KOU2` 的返回值 `0x64`） | 1 字节 + ACPI 表校验和重算（**语义未用 iasl 确认**） | R1 |
| `30-strings0-banner.json` | `strings0-banner` | 关 | ✅ | `module` | `strings0.ROM` 明文 `0x1587`（36 B） | 等长替换 + **重压缩 + 原位写回** | R1/R3 |
| `50-boot-logo.json` | `boot-logo` | 关 | ❌ 待上机 | `module` | `logo9.ROM`（整块明文 49,318 B） | 换成 `blobs/logo9-268x180.bmp`（同尺寸同 bpp）+ 重压缩 | R1/R3 |

已删除：`90-demo-module-relocate.json`（早期验证"搬移 + 修链"的脚手架；
能力保留在 `module_tool.py replace`，不必让发布构建白搬一次 `display0`）。

## JSON 字段

```jsonc
{
  "id": "唯一标识",                  // 也是 --enable 的名字、manifest 里的键
  "description": "一句话说明",
  "enabled": false,                  // 不带 --enable/--all/--release 时是否生效
  "release": false,                  // 是否属于发布集（--release）
  "type": "bytes",                   // bytes | module | none

  // type == "bytes"：直接改 ROM 字节
  "patches": [
    {"offset": "0x4ECF7", "expect": "6c7869626d2e76656e", "replace": "74797065323635326a"}
  ],

  // type == "module"：改某个 BCP 模块的**明文**
  "module": "strings0.ROM",          // 也可以写 unique_name 或 "0x778D4"
  "compression": "lh5",              // lh5（默认）| none | keep
  "require_same_length": true,       // 字符串表这类"按模块内偏移引用"的必须等长
  "edits": [
    {"find_hex": "…", "replace_hex": "…"},              // 必须全 ROM 唯一匹配
    {"offset": "0x0", "expect": "…", "replace": "…"}    // 或给明文偏移 + 期望字节
  ],
  "replace_with_file": "blobs/x.bmp", // 或整块替换明文（与 edits 二选一）

  "blob": "local/x.bin",              // type == "inject"：要注入的选项 ROM
  "requires_blob": true,              // --all 时若 blob 不存在则自动跳过（显式 --enable 仍会报错）

  "fixups": ["auto"]                  // 自动修 Option ROM / ACPI 表校验和
}
```

## 底线（每次构建都检查）

1. `identity` 构建必须与官方 `IBM-1EET73WW(1.19).rom` **SHA256 逐字节相同**；
2. 模块链覆盖 35/35、所有模块解压到声明长度；
3. 每个 Option ROM / ACPI 表 `sum8 == 0`；
4. 标准校验和 `[0x0,0x2000)` 的 `sum8 == 0`；
5. 扩 FL1 容器能回读成同一镜像。

`fixups: ["auto"]` 只修**基线里已确认存在**的表（不在改过的镜像上重扫，
避免把压缩流里的假 `SSDT`/`55 AA` 当表改坏）。
