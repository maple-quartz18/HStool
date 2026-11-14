"""PAMT v2 索引读取（DLC 之后的布局）。

布局（全部小端）：

    [header_crc u32][paz_count u32][unknown u32]          头 12 字节，body 从 12 起
    paz_count × 12B                                        [paz_id u32][size u32][sep u32]
    [dir_block_len u32][dir_block]                         目录名名字块（VFS）
    [name_block_len u32][name_block]                       文件名名字块（VFS）
    [folder_count u32] + folder_count × 16B                [hash][name_off][file_start][file_n]
    [file_count u32] + file_count × 16B                    <IIIIHH>
    可选：[ext_len u32][\0.ext\0...]                        扩展名表，存在即 compact VFS

file 记录末两字段：``paz_index u16``（直接对应 ``<N>.paz`` 文件名）、``flags u16``
（``compression = flags & 0xF``、``encryption = (flags >> 4) & 0xF``）。

``header_crc == pa_checksum(body)``，body 从偏移 12 开始——doctor 用它做全库自检。
"""

from __future__ import annotations

import os
import struct
from dataclasses import dataclass, field

from .crypto import pa_checksum
from .vfs import VfsBlock

FILE_RECORD = struct.Struct("<IIIIHH")  # 16 字节


@dataclass(slots=True)
class Entry:
    """PAZ 里的一条文件记录。"""

    path: str
    paz_file: str
    offset: int
    comp_size: int
    orig_size: int
    paz_index: int
    flags: int
    name_offset: int = 0

    @property
    def compressed(self) -> bool:
        return self.comp_size != self.orig_size

    @property
    def compression_type(self) -> int:
        """0=none 1=partial 2=LZ4 3=zlib 4=quicklz"""
        return self.flags & 0x0F

    @property
    def encryption_type(self) -> int:
        """0=none 1=ICE 2=AES 3=ChaCha20"""
        return (self.flags >> 4) & 0x0F

    @property
    def encrypted(self) -> bool:
        return self.encryption_type != 0


@dataclass(slots=True)
class PamtIndex:
    """解析结果 + 结构自检所需的全部字段。"""

    path: str
    file_size: int
    header_crc: int
    paz_count: int
    unknown: int
    paz_ids: list[int]
    dir_block_len: int
    name_block_len: int
    folder_count: int
    file_count: int
    extensions: tuple[str, ...] | None
    consumed: int
    entries: list[Entry] = field(default_factory=list)

    @property
    def compact(self) -> bool:
        return self.extensions is not None

    @property
    def body(self) -> bytes:
        """CRC 覆盖范围：从文件偏移 12 到扩展名表末尾。"""
        with open(self.path, "rb") as f:
            f.seek(12)
            return f.read(self.consumed - 12)

    def crc_ok(self) -> bool:
        return pa_checksum(self.body) == self.header_crc


def _u32(data: bytes, off: int) -> int:
    return struct.unpack_from("<I", data, off)[0]


def _read_extensions(data: bytes, off: int) -> tuple[tuple[str, ...] | None, int]:
    """读可选的扩展名表；返回 (extensions, 表后的偏移)。不存在则返回 (None, off)。"""
    if off >= len(data):
        return None, off
    size = _u32(data, off)
    end = off + 4 + size
    if size == 0 or end > len(data):
        return None, off
    table = data[off + 4:end]
    if not table.startswith(b"\x00"):
        return None, off
    parts = table.split(b"\x00")
    if parts and parts[-1] == b"":
        parts.pop()
    try:
        extensions = tuple(p.decode("ascii") for p in parts)
    except UnicodeDecodeError:
        return None, off
    if any(not e.startswith(".") or "/" in e or "\\" in e for e in extensions[1:]):
        return None, off
    return extensions, end


def parse_pamt(
    pamt_path: str | os.PathLike,
    *,
    paz_dir: str | os.PathLike | None = None,
    resolve_paths: bool = True,
) -> PamtIndex:
    """解析一个 .pamt。

    ``resolve_paths=False`` 时跳过路径拼接（doctor 用，百万级条目下快得多），
    此时 ``Entry.path`` 为空串、``Entry.paz_file`` 仍是正确的 paz 路径。
    """
    pamt_path = os.fspath(pamt_path)
    with open(pamt_path, "rb") as f:
        data = f.read()
    if len(data) < 16:
        raise ValueError(f"{pamt_path} 太小，不是有效的 .pamt")

    header_crc, paz_count, unknown = struct.unpack_from("<III", data, 0)
    off = 12

    paz_end = off + paz_count * 12
    if paz_end > len(data):
        raise ValueError(f"{pamt_path} 的 PAZ 表被截断")
    paz_ids = [_u32(data, off + i * 12) for i in range(paz_count)]
    off = paz_end

    dir_block_len = _u32(data, off)
    off += 4
    dir_block = data[off:off + dir_block_len]
    if len(dir_block) != dir_block_len:
        raise ValueError(f"{pamt_path} 的目录块被截断")
    off += dir_block_len

    name_block_len = _u32(data, off)
    off += 4
    name_block = data[off:off + name_block_len]
    if len(name_block) != name_block_len:
        raise ValueError(f"{pamt_path} 的文件名块被截断")
    off += name_block_len

    folder_count = _u32(data, off)
    off += 4
    folder_table = data[off:off + folder_count * 16]
    if len(folder_table) != folder_count * 16:
        raise ValueError(f"{pamt_path} 的 folder 表被截断")
    off += folder_count * 16

    file_count = _u32(data, off)
    off += 4
    table_end = off + file_count * FILE_RECORD.size
    if table_end > len(data):
        raise ValueError(f"{pamt_path} 的 file 表被截断")
    file_table = data[off:table_end]
    off = table_end

    extensions, consumed = _read_extensions(data, off)

    if paz_dir is None:
        paz_dir = os.path.dirname(os.path.abspath(pamt_path))
    paz_paths = {pid: os.path.join(os.fspath(paz_dir), f"{pid}.paz") for pid in paz_ids}

    names = VfsBlock(name_block, compact=extensions is not None) if resolve_paths else None
    dirs = VfsBlock(dir_block, compact=extensions is not None) if resolve_paths else None

    folders: list[tuple[int, int, str]] = []
    if resolve_paths:
        folders = sorted(
            (start, start + count, dirs.path(name_off).replace("\\", "/").strip("/"))
            for _hash, name_off, start, count in struct.iter_unpack("<IIII", folder_table)
            if count > 0
        )

    entries: list[Entry] = []
    folder_cursor = 0
    for idx, (name_off, paz_off, comp, orig, paz_idx, flags) in enumerate(
            FILE_RECORD.iter_unpack(file_table)):
        if paz_idx not in paz_paths:
            raise ValueError(f"{pamt_path}: 第 {idx} 条记录的 PAZ 序号 {paz_idx} 非法")
        if resolve_paths:
            rel = names.path(name_off).replace("\\", "/").strip("/")
            if extensions is not None:
                ext_index = flags >> 8
                if ext_index >= len(extensions):
                    raise ValueError(f"{pamt_path}: 第 {idx} 条的扩展名索引 {ext_index} 越界")
                rel += extensions[ext_index]
            while folder_cursor < len(folders) and idx >= folders[folder_cursor][1]:
                folder_cursor += 1
            directory = ""
            if folder_cursor < len(folders):
                start, end, candidate = folders[folder_cursor]
                if start <= idx < end:
                    directory = candidate
            path = f"{directory}/{rel}" if directory else rel
        else:
            path = ""
        entries.append(Entry(path=path, paz_file=paz_paths[paz_idx], offset=paz_off,
                             comp_size=comp, orig_size=orig, paz_index=paz_idx,
                             flags=flags, name_offset=name_off))

    return PamtIndex(
        path=pamt_path, file_size=len(data), header_crc=header_crc, paz_count=paz_count,
        unknown=unknown, paz_ids=paz_ids, dir_block_len=dir_block_len,
        name_block_len=name_block_len, folder_count=folder_count, file_count=file_count,
        extensions=extensions, consumed=consumed, entries=entries,
    )


def discover_pamt_files(package_root: str | os.PathLike) -> list[str]:
    """列出 <package_root>/NNNN/*.pamt，按目录名排序。"""
    root = os.fspath(package_root)
    found: list[str] = []
    for name in sorted(os.listdir(root)):
        sub = os.path.join(root, name)
        if not os.path.isdir(sub):
            continue
        for candidate in sorted(os.listdir(sub)):
            if candidate.lower().endswith(".pamt"):
                found.append(os.path.join(sub, candidate))
    return found
