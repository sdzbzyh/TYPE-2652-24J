# presets/ —— 命名好的补丁组合

`python3 scripts/build.py --preset <name> --tag <tag>` 会按这里列出的 id 构建。

| 预设 | 内容 | 用途 |
| --- | --- | --- |
| `modern` | `vbios-oem-string` + `strings0-banner` + `boot-logo` + `acpi-kou-constant` + `inject-test-oprom` | 一版"全部已实现改造"的镜像，用来一次性上机验证 |
| `modern-usb` | `modern` 的 4 项 + `inject-user-rom`（用 `local/user-oprom.bin` 里的第三方 ROM 顶替测试 ROM） | 在固件里加 USB 启动 / LBA48（见 `docs/RELEASE.md` §8） |
| `release`（内置，不是文件） | 只含 `"release": true` 的补丁 | 保守发布集（`--release`） |

加新预设就是加一个 JSON：`{"id": ..., "patches": [...]}`。
