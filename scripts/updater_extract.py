#!/usr/bin/env python3
"""从 IBM 的 Windows 更新包 ``1euj16us.exe`` 里取出整套刷写工具（纯 Python）。

这个 exe 其实只是个自解压壳：内部是一个 Microsoft Cabinet（MSZIP 压缩），
解出来 10 个文件，其中关键的是：

    1EUJ16US.IMG      1.44 MB **可启动软盘镜像** —— 这就是官方危机恢复盘
    BIOSUPTP.EXE      Windows 界面程序，只负责解包 + 写 wininit.ini 让下次开机跑 DOS 流程
    EFLASHAS.SYS      内核态 I/O 驱动（给 WinPhlash 用）
    DOSBOOT.*         重启进 DOS 的引导组件

软盘镜像里（FAT12）才是真正的刷写流程：

    IBMBIO.COM / IBMDOS.COM / COMMAND.COM   IBM PC-DOS
    $0182000.FL1                            官方 BIOS 镜像（与本仓库根部同名文件逐字节一致）
    PHLASH16.EXE                            Phoenix Phlash16 v1.4 build 60 —— 真正的刷写引擎
    QKFLASH.EXE                             封装：tpchks → phlash16 /mode=3 /p /s /cs /exit
    FLASH2.EXE                              另一个封装（同样先跑 tpchks）
    TPCHKS.EXE                              系统兼容性检查（AC/电池/机型），4 KB，EXEPACK 压缩
    UPDTFLSH.EXE / USERINT.EXE / UTILINFO.EXE   界面与信息
    PROD.DAT / CONFIG.SYS / README.TXT      版本号与错误码表

因此：**不需要外置编程器也能恢复** —— 把 ``1EUJ16US.IMG`` 写到软盘/U 盘启动即可。

用法：
    python3 scripts/updater_extract.py 1euj16us.exe output/updater      # 全部解出
    python3 scripts/updater_extract.py 1euj16us.exe out --list          # 只列出内容
"""

from __future__ import annotations

import hashlib
import json
import struct
import sys
import zlib
from pathlib import Path

CAB_MAGIC = b"MSCF"


def find_cab(data: bytes) -> int:
    """定位真正的 CAB 头（前面还有一个假的 MSCF 签名，跳过）。"""
    pos = -1
    while True:
        pos = data.find(CAB_MAGIC, pos + 1)
        if pos == -1:
            raise ValueError("找不到 CAB 头")
        cb_cab, coff_files = struct.unpack_from("<II", data, pos + 8)[0], struct.unpack_from("<I", data, pos + 16)[0]
        n_folders, n_files = struct.unpack_from("<HH", data, pos + 26)
        if (1 <= n_folders <= 64 and 1 <= n_files <= 256
                and pos + coff_files < len(data) and 0 < cb_cab <= len(data) - pos):
            return pos


def extract_cab(data: bytes, pos: int) -> list[tuple[str, bytes]]:
    cb_cab = struct.unpack_from("<I", data, pos + 8)[0]
    coff_files = struct.unpack_from("<I", data, pos + 16)[0]
    n_folders, n_files = struct.unpack_from("<HH", data, pos + 26)
    flags = struct.unpack_from("<H", data, pos + 30)[0]
    assert not (flags & 0x0003), "不支持带保留字段的 CAB"

    folders = []
    off = pos + 36
    for _ in range(n_folders):
        coff_start, n_cfdata, comp = struct.unpack_from("<IHH", data, off)
        off += 8
        folders.append((coff_start, n_cfdata, comp))

    entries = []
    off = pos + coff_files
    for _ in range(n_files):
        cb_file, uoff, i_folder = struct.unpack_from("<IIH", data, off)
        off += 16
        end = data.index(b"\x00", off)
        name = data[off:end].decode("latin-1")
        off = end + 1
        entries.append((name, cb_file, uoff, i_folder))

    blobs: dict[int, bytes] = {}
    for idx, (coff_start, n_cfdata, comp) in enumerate(folders):
        assert comp in (0, 1), f"只支持 stored/MSZIP（folder {idx} comp={comp}）"
        p = pos + coff_start
        out = bytearray()
        for _ in range(n_cfdata):
            _csum, cb_data, cb_uncomp = struct.unpack_from("<IHH", data, p)
            p += 8
            chunk = data[p:p + cb_data]
            p += cb_data
            if comp == 1:
                if chunk[:2] != b"CK":
                    raise ValueError("MSZIP 块缺少 CK 标记")
                dic = bytes(out[-32768:]) if out else b""
                d = zlib.decompressobj(-15, zdict=dic) if dic else zlib.decompressobj(-15)
                chunk = d.decompress(chunk[2:]) + d.flush()
            if len(chunk) != cb_uncomp:
                raise ValueError(f"块长度不符 {len(chunk)} != {cb_uncomp}")
            out += chunk
        blobs[idx] = bytes(out)

    result = []
    for name, cb_file, uoff, i_folder in entries:
        result.append((name.strip("\\"), blobs[i_folder][uoff:uoff + cb_file]))
    return result


def fat12_files(img: bytes) -> list[tuple[str, bytes]]:
    bps, spc, resv, nfats, nroot, totsec, _media, spf = struct.unpack_from("<HBHBHHBH", img, 11)
    root_off = (resv + nfats * spf) * bps
    data_off = root_off + nroot * 32
    fat = img[resv * bps:resv * bps + spf * bps]

    def chain(cluster: int) -> list[int]:
        out = []
        while 2 <= cluster < 0xFF8 and len(out) < 4096:
            out.append(cluster)
            v = struct.unpack_from("<H", fat, cluster + cluster // 2)[0]
            cluster = (v >> 4) if cluster & 1 else (v & 0xFFF)
        return out

    files = []
    for i in range(nroot):
        e = img[root_off + i * 32:root_off + i * 32 + 32]
        if not e or e[0] in (0x00, 0xE5) or e[11] & 0x08:
            continue
        name = e[:8].decode("latin-1").rstrip()
        ext = e[8:11].decode("latin-1").rstrip()
        size = struct.unpack_from("<I", e, 28)[0]
        cluster = struct.unpack_from("<H", e, 26)[0]
        blob = bytearray()
        for c in chain(cluster):
            o = data_off + (c - 2) * bps * spc
            blob += img[o:o + bps * spc]
        files.append((f"{name}.{ext}" if ext else name, bytes(blob[:size])))
    return files


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 1
    exe = Path(argv[1])
    out_dir = Path(argv[2]) if len(argv) > 2 and not argv[2].startswith("--") else None
    list_only = "--list" in argv

    data = exe.read_bytes()
    entries = extract_cab(data, find_cab(data))
    manifest: dict = {"source": exe.name, "source_sha256": hashlib.sha256(data).hexdigest(), "members": []}
    floppy_dir = out_dir / "floppy" if out_dir else None
    if out_dir and not list_only:
        out_dir.mkdir(parents=True, exist_ok=True)

    for name, blob in entries:
        line = {"name": name, "size": len(blob), "sha256": hashlib.sha256(blob).hexdigest()}
        print(f"  {name:16s} {len(blob):9d}  {line['sha256'][:16]}…")
        if not list_only and out_dir:
            (out_dir / name).write_bytes(blob)
        if name.upper().endswith(".IMG"):
            try:
                inner = fat12_files(blob)
            except Exception as exc:  # noqa: BLE001
                print(f"    [!] FAT12 解析失败: {exc}")
                inner = []
            line["floppy"] = []
            for iname, iblob in inner:
                sub = {"name": iname, "size": len(iblob), "sha256": hashlib.sha256(iblob).hexdigest()}
                line["floppy"].append(sub)
                print(f"      {iname:14s} {len(iblob):8d}  {sub['sha256'][:16]}…")
                if floppy_dir:
                    floppy_dir.mkdir(parents=True, exist_ok=True)
                    (floppy_dir / iname).write_bytes(iblob)
        manifest["members"].append(line)

    if out_dir and not list_only:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        print(f"[+] 已解出 {len(entries)} 个文件 → {out_dir}")
        print(f"[+] 危机恢复盘镜像：{(out_dir / '1EUJ16US.IMG')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
