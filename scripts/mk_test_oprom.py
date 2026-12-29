#!/usr/bin/env python3
"""生成一个最小的 **测试用 PCI/BIOS 选项 ROM**（2 KB），用来验证
"自注入的 ROM 到底会不会被这台机器的固件执行"。

为什么需要它：把 Plop / xTIDE / iPXE 塞进 512 KB 固件之前，先得回答一个
二元问题——**固件会不会去扫描并执行 ROM 区里我们加的这段代码**。
这个 ROM 只做两件事：

1. 用 INT 10h 在屏幕上打印 `A30 INJECT OK`；
2. 正常返回（`AX=0`、`CF=0`，表示"初始化完成，可以继续启动"）。

结构（标准 PCI Option ROM / BIOS Expansion ROM）：

    0x00  55 AA       签名
    0x02  <n>         长度 / 512（2 KB → 4）
    0x03  <代码>      入口：固件以 far call 进入这里
    最后 1 字节       校验字节，使整块 sum8 == 0

用法：
    python3 scripts/mk_test_oprom.py blobs/test-oprom-2k.bin
    python3 scripts/mk_test_oprom.py out.bin --text "HELLO" --size 4096
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# 16 位实模式代码，org = 0（ROM 内偏移）。入口固定在最前 3 字节之后。
CODE = bytes([
    0x1E,                          # 03: push ds
    0x0E,                          # 04: push cs
    0x1F,                          # 05: pop  ds        ; DS = CS
    0xBE, 0x00, 0x00,              # 06: mov  si, msg   ; 补丁：立即数
    0xAC,                          # 09: lodsb
    0x0A, 0xC0,                    # 0A: or   al, al
    0x74, 0x09,                    # 0C: jz   0x17 (done)
    0xB4, 0x0E,                    # 0E: mov  ah, 0x0E  ; INT 10h 电传输出
    0xBB, 0x07, 0x00,              # 10: mov  bx, 0x0007
    0xCD, 0x10,                    # 13: int  0x10
    0xEB, 0xF2,                    # 15: jmp  0x09 (lodsb)
    0x1F,                          # 17: done: pop ds
    0x31, 0xC0,                    # 18: xor  ax, ax    ; AX=0, CF=0 → 初始化成功
    0xCB,                          # 1A: retf
])
MSG_AT = 3 + len(CODE)             # 0x1B


def build(text: str, size: int) -> bytes:
    if size % 512 or size < 512:
        raise SystemExit("[!] 大小必须是 512 的整数倍")
    tail = text.encode("ascii") + b"\x00"
    if MSG_AT + len(tail) > size - 1:
        raise SystemExit(f"[!] 文本太长（{size} B 的 ROM 放不下）")
    code = bytearray(CODE)
    code[4:6] = MSG_AT.to_bytes(2, "little")       # mov si, imm16（0xBE 在 [3]）
    rom = bytearray(size)
    rom[0:3] = bytes([0x55, 0xAA, size // 512])
    rom[3:3 + len(code)] = code
    rom[MSG_AT:MSG_AT + len(tail)] = tail
    rom[size - 1] = (-sum(rom)) & 0xFF            # 校验字节：整块 sum8 == 0
    return bytes(rom)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--text", default="A30 INJECT OK")
    ap.add_argument("--size", type=int, default=2048)
    a = ap.parse_args(argv[1:])
    rom = build(a.text, a.size)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_bytes(rom)
    s = sum(rom) & 0xFF
    print(f"[+] {a.out}  {len(rom)} B  签名 {rom[:2].hex(' ')}  长度字节 {rom[2]} "
          f"  文本 @0x{MSG_AT:03X} {a.text!r}  校验 sum8={s} {'OK' if s == 0 else 'FAIL'}")
    return 0 if s == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
