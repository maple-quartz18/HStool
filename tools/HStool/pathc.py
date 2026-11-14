"""meta/0.pathc — 纹理注册表。

游戏不按档案记录直接打开 ``.dds``：它用 ``pa_checksum("/" + path)`` 在这里查 DDS 头和
每级 mip 的块大小。**不在表里的纹理画占位图**，这是重建本文件的原因。

布局（以本机 7,579,601 字节的实存文件逐字节闭合）：

    u64 reserved
    u32 header_size, header_count, entry_count, collision_count, filenames_length
    header_count × header_size            共享的 DDS 头（去重后的纹理形状）
    entry_count × u32                     checksum，严格升序且唯一
    entry_count × {u16 header_index, u8 collision_start, u8 collision_end, 16B block infos}
    collision_count × {u32 name_offset, u16 header_index, u16 unknown, 16B block infos}
    filenames_length 字节                 NUL 结尾的冲突名

``header_index == 0xFFFF`` 表示"见冲突表"。
"""

from __future__ import annotations

import struct
from bisect import bisect_left
from dataclasses import dataclass

HEAD = struct.Struct("<QIIIII")
ENTRY = struct.Struct("<HBB16s")
COLLISION = struct.Struct("<IHH16s")
HEADER_SIZE_FIELD = 28  # u64 + 5 × u32
NO_HEADER = 0xFFFF


@dataclass(slots=True)
class PathcEntry:
    checksum: int
    header_index: int
    collision_start: int
    collision_end: int
    block_infos: bytes


@dataclass(slots=True)
class PathcTable:
    path: str
    file_size: int
    header_size: int
    headers: list[bytes]
    entries: list[PathcEntry]
    checksums: list[int]
    collisions: list[tuple[int, int, int, bytes]]
    names: list[str]
    consumed: int

    def layout_closed(self) -> bool:
        return self.consumed == self.file_size

    def strictly_ascending(self) -> bool:
        keys = self.checksums
        return all(b > a for a, b in zip(keys, keys[1:]))

    def find(self, checksum: int) -> PathcEntry | None:
        keys = self.checksums
        pos = bisect_left(keys, checksum)
        if pos < len(keys) and keys[pos] == checksum:
            return self.entries[pos]
        return None


def parse_pathc(path: str) -> PathcTable:
    with open(path, "rb") as f:
        data = f.read()
    reserved, header_size, header_count, entry_count, collision_count, names_len = \
        HEAD.unpack_from(data, 0)
    if reserved != 0:
        raise ValueError(f"{path}: reserved 字段非 0（0x{reserved:X}），布局可能已变")
    off = HEADER_SIZE_FIELD

    flat = data[off:off + header_count * header_size]
    if len(flat) != header_count * header_size:
        raise ValueError(f"{path}: DDS 头区被截断")
    headers = [flat[i * header_size:(i + 1) * header_size] for i in range(header_count)]
    off += header_count * header_size

    raw_checksums = data[off:off + entry_count * 4]
    if len(raw_checksums) != entry_count * 4:
        raise ValueError(f"{path}: checksum 表被截断")
    checksums = list(struct.unpack(f"<{entry_count}I", raw_checksums))
    off += entry_count * 4

    raw_entries = data[off:off + entry_count * ENTRY.size]
    if len(raw_entries) != entry_count * ENTRY.size:
        raise ValueError(f"{path}: 条目区被截断")
    off += entry_count * ENTRY.size

    raw_collisions = data[off:off + collision_count * COLLISION.size]
    if len(raw_collisions) != collision_count * COLLISION.size:
        raise ValueError(f"{path}: 冲突表被截断")
    collisions = list(COLLISION.iter_unpack(raw_collisions))
    off += collision_count * COLLISION.size

    names_blob = data[off:off + names_len]
    if len(names_blob) != names_len:
        raise ValueError(f"{path}: 文件名区被截断")
    off += names_len
    names = [s.decode("utf-8", errors="replace") for s in names_blob.split(b"\x00") if s]

    entries = [
        PathcEntry(checksum=ck, header_index=hi, collision_start=cs,
                   collision_end=ce, block_infos=bi)
        for ck, (hi, cs, ce, bi) in zip(checksums, ENTRY.iter_unpack(raw_entries))
    ]
    return PathcTable(path=path, file_size=len(data), header_size=header_size,
                      headers=headers, entries=entries, checksums=checksums,
                      collisions=collisions, names=names, consumed=off)


def dds_shape(header: bytes) -> tuple[int, int, str, int] | None:
    """从 DDS 头取 (宽, 高, fourcc, mip 数)；不是合法 DDS 头时返回 None。"""
    if len(header) < 128 or header[:4] != b"DDS ":
        return None
    height, width = struct.unpack_from("<II", header, 12)
    mips = struct.unpack_from("<I", header, 28)[0]
    fourcc = header[84:88].decode("ascii", errors="replace").strip("\x00") or "RAW"
    return width, height, fourcc, mips
