#!/usr/bin/env python3
"""原地替换探针：在不改 .pamt / .papgt 的前提下改 .paz 里的内容。

用途：判定"游戏是否校验每条 .paz 的内容校验和"，从而决定 mod 走文件层还是必须走运行时。

原理：``.pamt`` 的 PAZ 表里存的是**整个 .paz 文件的 pa_checksum**（已实测），所以要改内容
必然让该字段失效。若修改后条目的 ``comp_size`` 与 ``orig_size`` 都不变，则 ``.pamt`` 的 body
不变、它的 header CRC 也不变，``.papgt`` 里登记的 pamt CRC 因此仍然成立——唯一被打破的就是
那条 paz 的校验和，正好用来测游戏是否认账。

保持长度不变的两条路：
  * 未压缩 + ChaCha20：流密码，明文多长密文就多长，直接等长替换；
  * LZ4 压缩：重压缩后必须**恰好**回到原 ``comp_size``，否则中止（不猜、不凑）。

用法：
    python3 tools/HStool/inplace_probe.py patch   <pamt> <entry> --replace OLD NEW
    python3 tools/HStool/inplace_probe.py status  <pamt> <entry>
    python3 tools/HStool/inplace_probe.py restore <pamt> <entry>

``--replace`` 的 OLD 与 NEW 必须等长，否则拒绝执行（会把偏移全部搞乱）。
备份写在 <repo>/build/cd-experiment/，restore 从那里取回并校验。
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import struct
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)

from tools.HStool.crypto import chacha20, pa_checksum  # noqa: E402
from tools.HStool.pamt import parse_pamt  # noqa: E402

BACKUP_DIR = os.path.join(REPO, "build", "cd-experiment")


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _paz_checksum_in_pamt(pamt_path: str, paz_index: int) -> int:
    """pamt 的 PAZ 表里登记的第 paz_index 条内容校验和。"""
    with open(pamt_path, "rb") as f:
        data = f.read(12)
        _crc, count, _unk = struct.unpack("<III", data)
        for i in range(count):
            blob = f.read(12)
            pid, content_crc, _size = struct.unpack("<III", blob)
            if pid == paz_index:
                return content_crc
    raise ValueError(f"pamt 的 PAZ 表里没有 id={paz_index}")


def _find_entry(pamt_path: str, wanted: str):
    for e in parse_pamt(pamt_path).entries:
        if e.path.lower() == wanted.lower():
            return e
    raise SystemExit(f"没有条目：{wanted}")


def _backup_path(paz_file: str) -> str:
    os.makedirs(BACKUP_DIR, exist_ok=True)
    rel = os.path.abspath(paz_file).replace(os.sep, "_").lstrip("_")
    return os.path.join(BACKUP_DIR, rel + ".orig")


def _lz4_literal_spans(blob: bytes) -> list[tuple[int, int, int]]:
    """走一遍 LZ4 block 的序列结构，返回每个字面量段的 (输入偏移, 输出偏移, 长度)。

    段结构：token(高 4 位=字面量长度，15 时后续 255 累加) + 字面量字节 +
    (非末段) 2 字节 match offset + token 低 4 位=匹配长度(15 时累加，+4)。
    """
    spans: list[tuple[int, int, int]] = []
    i = out = 0
    n = len(blob)
    while i < n:
        token = blob[i]
        i += 1
        lit = token >> 4
        if lit == 15:
            while True:
                if i >= n:
                    raise ValueError("LZ4 字面量长度越界")
                b = blob[i]; i += 1
                lit += b
                if b != 255:
                    break
        if lit:
            spans.append((i, out, lit))
            i += lit
            out += lit
        if i >= n:
            break  # 末段只有字面量
        if i + 2 > n:
            raise ValueError("LZ4 match offset 越界")
        i += 2
        match = token & 0x0F
        if match == 15:
            while True:
                if i >= n:
                    raise ValueError("LZ4 匹配长度越界")
                b = blob[i]; i += 1
                match += b
                if b != 255:
                    break
        out += match + 4
    return spans


def _patch_lz4(compressed: bytes, plain: bytes, old: bytes, new: bytes) -> tuple[bytes, bytes]:
    """在 LZ4 流里就地改掉 old→new（等长），返回 (新压缩流, 新明文)。不重压缩。

    两个约束让这个操作不一定可行，因此逐字节尝试并用"重新解压比对"做最终裁决：

      * 目标字节必须位于字面量段（被编码成匹配段的字节在流里没有独立副本）；
      * 该字节不能同时是后续匹配段的复制源（改它会让别处的解压结果一起变）。
    """
    import lz4.block

    if len(old) != len(new):
        raise SystemExit("等长替换失败")
    base = plain.find(old)
    if base < 0:
        raise SystemExit(f"明文里找不到 {old!r}")
    edited = plain[:base] + new + plain[base + len(old):]
    spans = _lz4_literal_spans(compressed)

    tried = 0
    for delta in range(len(old)):
        if old[delta] == new[delta]:
            continue
        pos = base + delta
        for in_off, out_off, length in spans:
            if out_off <= pos < out_off + length:
                patched = bytearray(compressed)
                patched[in_off + (pos - out_off)] = new[delta]
                tried += 1
                if lz4.block.decompress(bytes(patched), uncompressed_size=len(plain)) == edited:
                    return bytes(patched), edited
                break
    raise SystemExit(f"{old!r} 的字节都不适合就地改（试了 {tried} 处："
                     f"要么被编码成匹配段，要么是别处的复制源）。换锚点或换条目。")


def _decode(entry, raw: bytes) -> bytes:
    """按条目 flags 解密 + 解压，得到明文。"""
    import lz4.block

    data = raw
    if entry.encryption_type == 3:
        data = chacha20(data, os.path.basename(entry.path))
    elif entry.encryption_type != 0:
        raise SystemExit(f"加密类型 {entry.encryption_type} 未实现")
    if entry.compressed:
        if entry.compression_type != 2:
            raise SystemExit(f"压缩类型 {entry.compression_type} 未实现")
        data = lz4.block.decompress(data, uncompressed_size=entry.orig_size)
    return data


def _decode_stream(entry, raw: bytes) -> bytes:
    """只解密、不解压，得到原始压缩流（LZ4 就地改写用）。"""
    if entry.encryption_type == 3:
        return chacha20(raw, os.path.basename(entry.path))
    if entry.encryption_type != 0:
        raise SystemExit(f"加密类型 {entry.encryption_type} 未实现")
    return raw


def _reencrypt(entry, stream: bytes) -> bytes:
    return chacha20(stream, os.path.basename(entry.path)) if entry.encryption_type == 3 else stream


def cmd_patch(args) -> int:
    old, new = args.replace
    if len(old) != len(new):
        raise SystemExit(f"--replace 必须等长：{old!r}({len(old)}) vs {new!r}({len(new)})")
    entry = _find_entry(args.pamt, args.entry)
    if entry.encryption_type not in (0, 3):
        raise SystemExit(f"加密类型 {entry.encryption_type} 未实现")

    paz = entry.paz_file
    backup = _backup_path(paz)
    if not os.path.exists(backup):
        shutil.copy2(paz, backup)
        print(f"[备份] {backup}")
        print(f"[备份] sha256={_sha256(backup)}")
    else:
        print(f"[备份] 已存在，沿用 {backup}")
    before_paz_crc = _paz_checksum_in_pamt(args.pamt, entry.paz_index)

    with open(paz, "rb") as f:
        f.seek(entry.offset)
        raw = f.read(entry.comp_size)
    stream = _decode_stream(entry, raw)
    if entry.compressed:
        if entry.compression_type != 2:
            raise SystemExit(f"压缩类型 {entry.compression_type} 未实现")
        plain = _decode(entry, raw)
        new_stream, edited = _patch_lz4(stream, plain, old.encode(), new.encode())
        print(f"[LZ4 ] 就地改写字面量字节，压缩流 {len(stream)}B 不变")
    else:
        plain = stream
        if old.encode() not in plain:
            raise SystemExit(f"明文里找不到 {old!r}")
        edited = plain.replace(old.encode(), new.encode(), 1)
        new_stream = edited
    assert len(edited) == len(plain), "等长替换失败"
    encoded = _reencrypt(entry, new_stream)
    if len(encoded) != entry.comp_size:
        raise SystemExit(f"编码后 {len(encoded)}B != comp_size {entry.comp_size}")

    with open(paz, "r+b") as f:
        f.seek(entry.offset)
        f.write(encoded)
    print(f"[写入] {paz} @0x{entry.offset:X} {len(encoded)}B（长度未变）")
    print(f"[pamt] 头部 CRC 仍为 0x{parse_pamt(args.pamt, resolve_paths=False).header_crc:08X}（未改动）")
    print(f"[paz ] 登记 CRC 0x{before_paz_crc:08X} → 实际 0x{pa_checksum(open(paz,'rb').read()):08X}"
          f"  ← 故意不一致，这是实验变量")
    return cmd_status(args)


CHECKSUM_FULL_LIMIT = 64 << 20  # 超过这个大小就不做整文件校验（纯 Python 太慢）


def cmd_status(args) -> int:
    entry = _find_entry(args.pamt, args.entry)
    paz = entry.paz_file
    size = os.path.getsize(paz)
    registered = _paz_checksum_in_pamt(args.pamt, entry.paz_index)
    print(f"paz 文件 : {paz} ({size:,}B)")
    print(f"登记 CRC : 0x{registered:08X}")
    if size <= CHECKSUM_FULL_LIMIT:
        with open(paz, "rb") as f:
            data = f.read()
        actual = pa_checksum(data)
        print(f"实际 CRC : 0x{actual:08X}  {'一致' if registered == actual else '不一致（已被改动）'}")
    else:
        print(f"实际 CRC : 跳过（{size / 2**20:.0f}MB 超出整文件校验上限 "
              f"{CHECKSUM_FULL_LIMIT // 2**20}MB；改动已按等长写入，必然不一致）")
    with open(paz, "rb") as f:
        f.seek(entry.offset)
        raw = f.read(entry.comp_size)
    text = _decode(entry, raw)
    head = text[:80].replace(b"\r", b" ").replace(b"\n", b" ")
    print(f"条目明文 : {head!r} …")
    return 0


def cmd_restore(args) -> int:
    entry = _find_entry(args.pamt, args.entry)
    backup = _backup_path(entry.paz_file)
    if not os.path.exists(backup):
        raise SystemExit(f"没有备份：{backup}")
    shutil.copy2(backup, entry.paz_file)
    print(f"[还原] {entry.paz_file} ← {backup}")
    ok = pa_checksum(open(entry.paz_file, "rb").read()) == _paz_checksum_in_pamt(
        args.pamt, entry.paz_index)
    print(f"[校验] paz 内容 CRC 与 pamt 登记值{'一致 ✓' if ok else '仍不一致 ✗'}")
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Crimson Desert 原地替换探针")
    subs = parser.add_subparsers(dest="cmd", required=True)
    for name, fn in (("patch", cmd_patch), ("status", cmd_status), ("restore", cmd_restore)):
        p = subs.add_parser(name)
        p.add_argument("pamt")
        p.add_argument("entry")
        if name == "patch":
            p.add_argument("--replace", nargs=2, metavar=("OLD", "NEW"), required=True)
        p.set_defaults(fn=fn)
    args = parser.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
