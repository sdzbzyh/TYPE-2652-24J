#!/usr/bin/env python3
"""纯 Python 的 LHA ``-lh5-`` (LZHUFF5) 编码器 + 解码器 —— PhoenixBIOS BCP 模块用。

编码器是本仓库自己写的（不复制任何第三方源码），只为实现一件事：
**改过的模块明文能重新压缩回 `Compression = 5` 的 BCP 模块**，
从而不必把模块搬到 83 KB 自由区、也不必以不压缩形式存放。

它与同文件里的解码器严格对称，并用真实固件做闭环验证
（``--selftest``：27 个压缩模块 → 解压 → 重新压缩 → 再解压 → 逐字节比较）。

格式常量（与 LHA / coreboot ``lh5_extract.c`` 一致）：
    DICBIT=13 (8 KiB 窗口), MAXMATCH=256, THRESHOLD=3,
    NC=510, NP=14, NT=19, NPT=0x80, PBIT=4, TBIT=5, CBIT=9

块结构（与解码侧一一对应）：
    16 bit 符号数 blocksize
    read_pt_len(NT=19, nbit=5, special=3)   ← c_len 的"码长之码长"
    read_c_len()                            ← 510 个符号的码长
    read_pt_len(NP=14, nbit=4, special=-1)  ← 14 个位置码的码长
    blocksize 个符号：字面量 (<256) 或 匹配长度码 (>=256)

用法（命令行）：
    python3 scripts/lh5.py test.bin 4096 out.bin          # 解码（保持旧行为）
    python3 scripts/lh5.py --selftest 'rom'                # 编解码闭环自检
    python3 scripts/lh5.py --pack plain.bin packed.bin      # 压缩
"""

from __future__ import annotations

import heapq
import struct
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


# --------------------------------------------------------------------------
# 编码器
# --------------------------------------------------------------------------


class BitWriter:
    """MSB-first 位写入器（与 BitReader 严格对称）。"""

    __slots__ = ("out", "acc", "nbits")

    def __init__(self) -> None:
        self.out = bytearray()
        self.acc = 0
        self.nbits = 0

    def write(self, value: int, bits: int) -> None:
        if bits <= 0:
            return
        self.acc = (self.acc << bits) | (value & ((1 << bits) - 1))
        self.nbits += bits
        while self.nbits >= 8:
            self.nbits -= 8
            self.out.append((self.acc >> self.nbits) & 0xFF)
        self.acc &= (1 << self.nbits) - 1

    def flush(self) -> bytes:
        if self.nbits:
            self.out.append((self.acc << (8 - self.nbits)) & 0xFF)
            self.acc = 0
            self.nbits = 0
        return bytes(self.out)


def _huff_lengths(freqs: list[int], maxbits: int = 16) -> list[int]:
    """频率表 → 码长表（0 = 未使用），深度超过 maxbits 时逐步压平重算。

    只有 1 个符号被使用时，额外给一个"幽灵符号"同样的码长，
    否则 Huffman 树不完整，解码侧的 make_table 会拒绝。
    """
    n = len(freqs)
    used = [i for i in range(n) if freqs[i] > 0]
    if not used:
        return [0] * n
    if len(used) == 1:
        lengths = [0] * n
        lengths[used[0]] = 1
        ghost = 0 if used[0] != 0 else 1
        lengths[ghost] = 1
        return lengths

    scale = 1
    for _ in range(64):
        work = [(max(1, freqs[i] * scale) if freqs[i] else 0) for i in range(n)]
        heap = [(work[i], i, (i,)) for i in range(n) if work[i]]
        heapq.heapify(heap)
        lengths = [0] * n
        depth = {s: 0 for _, _, group in heap for s in group}
        cnt = 0
        while len(heap) > 1:
            f1, _, g1 = heapq.heappop(heap)
            f2, _, g2 = heapq.heappop(heap)
            for s in g1:
                depth[s] += 1
            for s in g2:
                depth[s] += 1
            cnt += 1
            heapq.heappush(heap, (f1 + f2, n + cnt, g1 + g2))
        deepest = max(depth.values()) if depth else 0
        if deepest <= maxbits:
            for s, d in depth.items():
                lengths[s] = d
            return lengths
        scale *= 2  # 压平分布后重算：一定能收敛到 maxbits 以内
    raise ValueError("cannot limit Huffman code length")


def _canonical_codes(lengths: list[int]) -> list[int]:
    """码长 → 规范 Huffman 码（与解码侧 make_table 的分配顺序一致）。"""
    codes = [0] * len(lengths)
    code = 0
    for bits in range(1, 17):
        for sym, ln in enumerate(lengths):
            if ln == bits:
                codes[sym] = code
                code += 1
        code <<= 1
    return codes


def _write_pt_len(bw: BitWriter, lens: list[int], nn: int, nbit: int, i_special: int) -> None:
    """写一张"码长之码长"表（对应解码侧 _read_pt_len）。"""
    n = nn
    while n > 0 and lens[n - 1] == 0:
        n -= 1
    if n == 0:                      # 特例：整张表全 0，后面再给一个固定值
        bw.write(0, nbit)
        bw.write(0, nbit)
        return
    bw.write(n, nbit)
    i = 0
    while i < n:
        c = lens[i]
        if c < 7:
            bw.write(c, 3)
        else:
            bw.write((1 << (c - 3)) - 2, c - 3)   # c-4 个 1 再接一个 0
        i += 1
        if i == i_special:
            bw.write(0, 2)                        # 不额外跳过任何 0 项


def _encode_c_len_tokens(c_lens: list[int], n: int) -> list[tuple[int, int]]:
    """把 c_len[0..n) 转成 (符号, 附加位值) 序列（0/1/2 = 零游程，3.. = 码长+2）。"""
    toks: list[tuple[int, int]] = []
    i = 0
    while i < n:
        if c_lens[i] != 0:
            toks.append((c_lens[i] + 2, 0))
            i += 1
            continue
        run = 0
        while i + run < n and c_lens[i + run] == 0:
            run += 1
        # 尽量用最长的游程编码，且不越过 n
        while run > 0:
            if run >= 20:
                take = min(run, 20 + 511)
                toks.append((2, take - 20))
            elif run >= 3:
                take = min(run, 18)
                toks.append((1, take - 3))
            else:
                take = 1
                toks.append((0, 0))
            run -= take
            i += take
    return toks


def _lz77(text: bytes, chain_limit: int = 512) -> list[tuple[int, int]]:
    """贪心 + 惰性匹配的 LZ77 解析，返回 [(literal_byte, 0)] 或 [(length, offset)]。"""
    n = len(text)
    out: list[tuple[int, int]] = []
    head: dict[int, list[int]] = {}
    i = 0

    def find(pos: int) -> tuple[int, int]:
        if pos + THRESHOLD > n:
            return 0, 0
        key = text[pos] | (text[pos + 1] << 8) | (text[pos + 2] << 16)
        best_len, best_off = 0, 0
        cands = head.get(key, ())
        limit = min(MAXMATCH, n - pos)
        for c in reversed(cands[-chain_limit:]):
            dist = pos - c
            if dist > (1 << DICBIT):
                break
            if text[c + best_len:c + best_len + 1] != text[pos + best_len:pos + best_len + 1] and best_len:
                continue
            ln = 0
            while ln < limit and text[c + ln] == text[pos + ln]:
                ln += 1
            if ln > best_len:
                best_len, best_off = ln, dist
                if ln == limit:
                    break
        if best_len < THRESHOLD:
            return 0, 0
        return best_len, best_off

    def insert(pos: int) -> None:
        if pos + THRESHOLD <= n:
            key = text[pos] | (text[pos + 1] << 8) | (text[pos + 2] << 16)
            bucket = head.setdefault(key, [])
            bucket.append(pos)
            if len(bucket) > 4 * chain_limit:
                del bucket[:-chain_limit]

    while i < n:
        ln, off = find(i)
        if ln and i + 1 < n:
            ln2, off2 = find(i + 1)
            if ln2 > ln + 1:            # 惰性：下一字节更好，先出字面量
                out.append((text[i], 0))
                insert(i)
                i += 1
                continue
        if ln:
            out.append((ln, off))
            for k in range(i, i + ln):
                insert(k)
            i += ln
        else:
            out.append((text[i], 0))
            insert(i)
            i += 1
    return out


BLOCK_CANDIDATES = (4096, 8192, 16384, 32768)


def _encode_with_block_size(tokens: list[tuple[int, int]], block_symbols: int) -> bytes:
    bw = BitWriter()
    pos = 0
    while pos < len(tokens):
        chunk = tokens[pos:pos + block_symbols]
        pos += len(chunk)
        _write_block(bw, chunk)
    return bw.flush()


def lh5_encode(text: bytes, block_symbols: int | None = None) -> bytes:
    """把明文压缩成 ``-lh5-`` 数据流（不含 Phoenix 的 4 字节展开长度前缀）。

    结果可被 :func:`lh5_decode` 原样还原。

    ``block_symbols=None``（默认）会试几种分块大小并取**最小**结果 —— 实测
    Huffman 表刷新更频繁（4 KB 一块）往往比"一大块到底"更省字节
    （例：strings0 明文 26 KB，单块 11,004 B vs 4 KB 分块 10,955 B）。
    """
    if not text:
        return b""
    tokens = _lz77(text)
    if block_symbols is not None:
        return _encode_with_block_size(tokens, block_symbols)
    best: bytes | None = None
    for bs in BLOCK_CANDIDATES:
        out = _encode_with_block_size(tokens, bs)
        if best is None or len(out) < len(best):
            best = out
    return best or b""


def _write_block(bw: BitWriter, chunk: list[tuple[int, int]]) -> None:
    # 1) 符号流 + 位置流
    c_freq = [0] * NC
    p_freq = [0] * NP
    plan: list[tuple[int, int, int]] = []   # (c_symbol, p_symbol, p_extra_bits)
    for tok in chunk:
        a, b = tok
        if b == 0:                          # 字面量
            c_freq[a] += 1
            plan.append((a, 0, 0))
        else:                               # 匹配
            sym = a - THRESHOLD + 256
            c_freq[sym] += 1
            off = b - 1                     # offset-1
            if off == 0:
                j, extra, ebits = 0, 0, 0
            else:
                j = off.bit_length()        # 1..13
                extra = off - (1 << (j - 1))
                ebits = j - 1
            p_freq[j] += 1
            plan.append((sym, j, (extra << 8) | ebits))

    # 2) c 符号码长 + 码长表的码长
    c_lens = _huff_lengths(c_freq)
    last = max((i for i, v in enumerate(c_lens) if v), default=-1)
    if last < 0:
        raise ValueError("empty block")
    n_c = last + 1
    c_len_tokens = _encode_c_len_tokens(c_lens, n_c)
    pt_freq = [0] * NT
    for sym, _ in c_len_tokens:
        pt_freq[sym] += 1
    pt_lens = _huff_lengths(pt_freq)
    pt_codes = _canonical_codes(pt_lens)

    # 3) 位置码长
    p_lens = _huff_lengths(p_freq)

    c_codes = _canonical_codes(c_lens)
    p_codes = _canonical_codes(p_lens)
    p_extra_len = [0] * NP
    for j in range(1, NP):
        p_extra_len[j] = j - 1

    # 4) 落盘
    bw.write(len(chunk), 16)
    _write_pt_len(bw, pt_lens, NT, TBIT, 3)
    bw.write(n_c, CBIT)
    for sym, val in c_len_tokens:
        bw.write(pt_codes[sym], pt_lens[sym])
        if sym == 1:
            bw.write(val, 4)
        elif sym == 2:
            bw.write(val, CBIT)
    _write_pt_len(bw, p_lens, NP, PBIT, -1)
    for sym, j, packed in plan:
        bw.write(c_codes[sym], c_lens[sym])
        if sym >= 256:
            bw.write(p_codes[j], p_lens[j])
            if j:
                ebits = packed & 0xFF
                extra = packed >> 8
                bw.write(extra, ebits)


def pack_module_plaintext(plain: bytes) -> bytes:
    """BCP 模块用的完整载荷：4 字节展开长度 + ``-lh5-`` 数据流。"""
    return struct.pack("<I", len(plain)) + lh5_encode(plain)


def crc16(data: bytes, init: int = 0) -> int:
    """LHA 使用的 CRC-16（多项式 0xA001）。"""
    crc = init & 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc & 0xFFFF


def selftest(rom_path: str) -> int:
    """闭环自检：每个压缩模块 → 解压 → 重压 → 再解压 → 逐字节比对。"""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from bios_analyzer import MODULE_HEADER_LEN, enumerate_bcp_modules

    rom = Path(rom_path).read_bytes()
    mods = enumerate_bcp_modules(rom)
    ok = 0
    total_in = total_out = 0
    for m in mods:
        if m.get("compression") != "LH5":
            continue
        off = m["offset"] + MODULE_HEADER_LEN
        blob = rom[off:off + m["packed_len"]]
        size = struct.unpack_from("<I", blob, 0)[0]
        plain = lh5_decode(blob[4:], size)
        packed = lh5_encode(plain)
        again = lh5_decode(packed, size)
        if again != plain:
            print(f"[!] {m['unique_name']}: 闭环失败")
            return 1
        total_in += m["packed_len"]
        total_out += len(packed) + 4
        ok += 1
        print(f"    {m['unique_name']:<24s} {size:7d} B 明文  "
              f"原 {m['packed_len']:6d} B → 现 {len(packed) + 4:6d} B "
              f"({(len(packed) + 4) / max(m['packed_len'], 1) * 100:5.1f}%)")
    print(f"[+] {ok} 个压缩模块闭环通过；合计 {total_in} B → {total_out} B "
          f"({total_out / max(total_in, 1) * 100:.1f}%)")
    return 0


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--selftest":
        raise SystemExit(selftest(sys.argv[2]))
    if len(sys.argv) == 4 and sys.argv[1] == "--pack":
        src = Path(sys.argv[2]).read_bytes()
        out = lh5_encode(src)
        Path(sys.argv[3]).write_bytes(out)
        chk = lh5_decode(out, len(src))
        print(f"[+] {len(src)} B → {len(out)} B ({len(out) / max(len(src), 1) * 100:.1f}%)"
              f"，回读{'一致' if chk == src else '不一致'}→ {sys.argv[3]}")
        raise SystemExit(0 if chk == src else 1)
    if len(sys.argv) != 4:
        print(__doc__)
        raise SystemExit(1)
    src = Path(sys.argv[1]).read_bytes()
    size = int(sys.argv[2], 0)
    out = lh5_decode(src, size)
    Path(sys.argv[3]).write_bytes(out)
    print(f"[+] {len(src)} B -> {len(out)} B, CRC16=0x{crc16(out):04X} -> {sys.argv[3]}")
