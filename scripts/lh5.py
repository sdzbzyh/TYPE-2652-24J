#!/usr/bin/env python3
"""纯 Python 的 LHA ``-lh5-`` (LZHUFF5) 解压器 —— PhoenixBIOS BCP 模块用。

ThinkPad A30 的 BIOSCODE / SETUP / ACPI 等 BCP 模块以 ``-lh5-`` 压缩存放
（模块头 ``Compression`` 字段 = 5），因此要在原始 ROM 里搜索 1802 白名单
字符串，必须先解压。

算法来自 Haruyasu Yoshizaki 的 LHA（1988 起为公共领域实现），
``lc``/``pt`` 长度表 + 8KB 滑动窗口 + 最大匹配 256 字节的标准 -lh5- 解码流程。
本文件是独立的 Python 3 重写，不包含任何第三方源码。

参考格式常量：
    DICBIT=13, MAXMATCH=256, THRESHOLD=3, NC=510, NP=14, NT=19,
    NPT=0x80, PBIT=4, TBIT=5, CBIT=9

用法（作为模块）：
    from lh5 import lh5_decode, crc16
    plain = lh5_decode(packed, expected_size)

用法（命令行自检）：
    python3 scripts/lh5.py <packed.bin> <expected_size> <out.bin>
"""

from __future__ import annotations

import sys
from pathlib import Path

DICBIT = 13
MAXMATCH = 256
THRESHOLD = 3
NC = 255 + MAXMATCH + 2 - THRESHOLD  # 510
NP = DICBIT + 1                       # 14
NT = 16 + 3                           # 19
NPT = 0x80
PBIT = 4
TBIT = 5
CBIT = 9


class BitReader:
    """LHA 的 MSB-first 位读取器（16 位 bitbuf + 8 位 subbitbuf）。"""

    __slots__ = ("data", "pos", "bitbuf", "subbitbuf", "bitcount")

    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0
        self.bitbuf = 0
        self.subbitbuf = 0
        self.bitcount = 0

    def fillbuf(self, n: int) -> None:
        while n > self.bitcount:
            n -= self.bitcount
            self.bitbuf = (
                (self.bitbuf << self.bitcount) + (self.subbitbuf >> (8 - self.bitcount))
            ) & 0xFFFF
            if self.pos < len(self.data):
                self.subbitbuf = self.data[self.pos]
                self.pos += 1
            else:
                self.subbitbuf = 0
            self.bitcount = 8
        self.bitcount -= n
        self.bitbuf = ((self.bitbuf << n) + (self.subbitbuf >> (8 - n))) & 0xFFFF
        self.subbitbuf = (self.subbitbuf << n) & 0xFF

    def getbits(self, n: int) -> int:
        x = self.bitbuf >> (16 - n)
        self.fillbuf(n)
        return x

    def peekbits(self, n: int) -> int:
        return self.bitbuf >> (16 - n)


class _State:
    def __init__(self) -> None:
        self.left = [0] * (2 * NC - 1)
        self.right = [0] * (2 * NC - 1)
        self.c_table = [0] * 4096
        self.pt_table = [0] * 256
        self.c_len = [0] * NC
        self.pt_len = [0] * NPT


def _make_table(st: _State, nchar: int, bitlen: list[int], tablebits: int, table: list[int]) -> None:
    """构建解码查找表 + Huffman 树（与 LHA make_table 等价）。"""
    count = [0] * 18
    weight = [0] * 18
    start = [0] * 18
    avail = nchar

    for i in range(1, 17):
        count[i] = 0
        weight[i] = 1 << (16 - i)

    for i in range(nchar):
        if bitlen[i] > 16:
            raise ValueError("bad table: bit length > 16")
        count[bitlen[i]] += 1

    total = 0
    for i in range(1, 17):
        start[i] = total
        total = (total + weight[i] * count[i]) & 0xFFFFFFFF
    if (total & 0xFFFF) != 0:
        raise ValueError("bad table: incomplete Huffman tree")

    m = 16 - tablebits
    for i in range(1, tablebits + 1):
        start[i] >>= m
        weight[i] >>= m

    j = start[tablebits + 1] >> m
    k = min(1 << tablebits, 4096)
    if j != 0:
        for i in range(j, k):
            table[i] = 0

    def _get(which: str, idx: int) -> int:
        if which == "table":
            return table[idx]
        return st.right[idx] if which == "right" else st.left[idx]

    def _set(which: str, idx: int, value: int) -> None:
        if which == "table":
            table[idx] = value
        elif which == "right":
            st.right[idx] = value
        else:
            st.left[idx] = value

    for j in range(nchar):
        k = bitlen[j]
        if k == 0:
            continue
        l = start[k] + weight[k]
        if k <= tablebits:
            l = min(l, 4096)
            for i in range(start[k], l):
                table[i] = j
        else:
            # 前缀落在查找表之外：在 left[]/right[] 里搭 Huffman 子树。
            # 注意 C 版这里 p 先指向 table 槽位，之后指向 right[]/left[] 元素，
            # 所以需要记录 (所在数组, 下标)，否则树会搭错。
            i = start[k]
            if (i >> m) > 4096:
                raise ValueError("bad table: index overflow")
            which, idx = "table", i >> m
            i = (i << tablebits) & 0xFFFF
            for _ in range(k - tablebits):
                cur = _get(which, idx)
                if cur == 0:
                    if avail >= 2 * NC - 1:
                        raise ValueError("bad table: tree overflow")
                    st.left[avail] = 0
                    st.right[avail] = 0
                    cur = avail
                    avail += 1
                    _set(which, idx, cur)
                bit = i & 0x8000
                i = (i << 1) & 0xFFFF
                which, idx = ("right" if bit else "left"), cur
            _set(which, idx, j)
        start[k] = l


def _read_pt_len(st: _State, br: BitReader, nn: int, nbit: int, i_special: int) -> None:
    n = br.getbits(nbit)
    if n == 0:
        c = br.getbits(nbit)
        for i in range(nn):
            st.pt_len[i] = 0
        for i in range(256):
            st.pt_table[i] = c
        return

    i = 0
    while i < min(n, NPT):
        c = br.peekbits(3)
        if c != 7:
            br.fillbuf(3)
        else:
            mask = 1 << (16 - 4)
            while br.bitbuf & mask:
                mask >>= 1
                c += 1
            br.fillbuf(c - 3)
        st.pt_len[i] = c
        i += 1
        if i == i_special:
            c = br.getbits(2)
            while c > 0 and i < NPT:
                c -= 1
                st.pt_len[i] = 0
                i += 1
    while i < nn:
        st.pt_len[i] = 0
        i += 1
    _make_table(st, nn, list(st.pt_len), 8, st.pt_table)


def _read_c_len(st: _State, br: BitReader) -> None:
    n = br.getbits(CBIT)
    if n == 0:
        c = br.getbits(CBIT)
        for i in range(NC):
            st.c_len[i] = 0
        for i in range(4096):
            st.c_table[i] = c
        return

    i = 0
    while i < min(n, NC):
        c = st.pt_table[br.peekbits(8)]
        if c >= NT:
            mask = 1 << (16 - 9)
            while c >= NT and mask:
                c = st.right[c] if (br.bitbuf & mask) else st.left[c]
                mask >>= 1
            if c >= NT:
                raise ValueError("bad c_len code")
        br.fillbuf(st.pt_len[c])
        if c <= 2:
            if c == 0:
                c = 1
            elif c == 1:
                c = br.getbits(4) + 3
            else:
                c = br.getbits(CBIT) + 20
            while c > 0:
                c -= 1
                st.c_len[i] = 0
                i += 1
        else:
            st.c_len[i] = c - 2
            i += 1
    while i < NC:
        st.c_len[i] = 0
        i += 1
    _make_table(st, NC, list(st.c_len), 12, st.c_table)


def _decode_c(st: _State, br: BitReader) -> int:
    j = st.c_table[br.peekbits(12)]
    if j < NC:
        br.fillbuf(st.c_len[j])
    else:
        br.fillbuf(12)
        mask = 1 << (16 - 1)
        while j >= NC and mask:
            j = st.right[j] if (br.bitbuf & mask) else st.left[j]
            mask >>= 1
        if j >= NC:
            raise ValueError("bad literal/length code")
        br.fillbuf(st.c_len[j] - 12)
    return j


def _decode_p(st: _State, br: BitReader) -> int:
    j = st.pt_table[br.peekbits(8)]
    if j < NP:
        br.fillbuf(st.pt_len[j])
    else:
        br.fillbuf(8)
        mask = 1 << (16 - 1)
        while j >= NP and mask:
            j = st.right[j] if (br.bitbuf & mask) else st.left[j]
            mask >>= 1
        if j >= NP:
            raise ValueError("bad position code")
        br.fillbuf(st.pt_len[j] - 8)
    if j != 0:
        j = (1 << (j - 1)) + br.getbits(j - 1)
    return j


def lh5_decode(packed: bytes, out_size: int) -> bytes:
    """解压 -lh5- 数据流，输出前 out_size 字节。

    ``packed`` 应已去掉 Phoenix 的 4 字节前置长度字段
    （BCP 模块里 data+0..3 就是展开长度，本函数不需要它）。
    """
    st = _State()
    br = BitReader(packed)
    br.fillbuf(16)
    out = bytearray()
    blocksize = 0
    n = 0
    max_iter = out_size * 32 + (1 << 20)  # 防御性上限，避免损坏数据死循环
    it = 0
    while n < out_size:
        it += 1
        if it > max_iter:
            raise ValueError("decompression did not converge (corrupt input?)")
        if blocksize == 0:
            blocksize = br.getbits(16)
            if blocksize == 0:
                break
            _read_pt_len(st, br, NT, TBIT, 3)
            _read_c_len(st, br)
            _read_pt_len(st, br, NP, PBIT, -1)
        blocksize -= 1
        c = _decode_c(st, br)
        if c < 256:
            out.append(c)
            n += 1
        else:
            length = c - 256 + THRESHOLD
            offset = 1 + _decode_p(st, br)
            if offset > n:
                raise ValueError(f"invalid back-reference offset {offset} at output {n}")
            start = n - offset
            for i in range(length):
                out.append(out[start + i])
            n += length
    return bytes(out[:out_size])


def crc16(data: bytes, init: int = 0) -> int:
    """LHA 使用的 CRC-16（多项式 0xA001）。"""
    crc = init & 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc & 0xFFFF


if __name__ == "__main__":
    if len(sys.argv) != 4:
        print("用法: python3 lh5.py <packed.bin> <expected_size> <out.bin>")
        raise SystemExit(1)
    src = Path(sys.argv[1]).read_bytes()
    size = int(sys.argv[2], 0)
    out = lh5_decode(src, size)
    Path(sys.argv[3]).write_bytes(out)
    print(f"[+] {len(src)} B -> {len(out)} B, CRC16=0x{crc16(out):04X} -> {sys.argv[3]}")
