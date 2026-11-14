"""meta/0.papgt — pack group 树（游戏挂载哪些包目录、按什么顺序）。

两种布局，用头部判定：

**legacy（12 字节头，带校验）**
    u32 unknown0
    u32 body_crc            == pa_checksum(data[12:])
    u8  count
    u16 unknown1
    u8  pad
    count × 12B             [u32 flags][u32 name_offset][u32 pamt_crc]
    u32 table_size
    name table              NUL 结尾组名

**compact（2026-10 之后的构建，头部 4 字节，尾部 64 字节）**
    u8  unknown0[2]
    u8  count               count 放在第 3 个字节
    u8  version == 2
    count × 12B             同上
    u32 table_size
    name table
    64B trailer             不透明认证标签

本机（2026-11 构建，735 字节）是 compact：count 在 byte[2]=39、version byte[3]=2，
`4 + 39*12 + 4 + 195 + 64 == 735` 逐字节闭合，且 39 条记录里 34 条 pamt_crc 与
对应 `NNNN/0.pamt` 的 header_crc 完全一致。

**关键约束（CDMW 在 2.04.02 上实测）**：compact 布局由游戏认证——多一个目录、
尾部沿用原字节，游戏报 "PAPGT 파일 로드 실패" 并一个组都不挂载。所以**不能再靠
往 papgt 里加目录来装 mod**，那正是 2026-10-03 那版 C# 工具（写 0254 组 + 回填）
现在失效的原因。本模块因此只读：`serialize` 仅用于证明解析正确（与原文逐字节相同），
写回 papgt 需要先解决认证，目前无解。
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

from .crypto import pa_checksum

RECORD = struct.Struct("<III")
LEGACY_HEADER = 12
COMPACT_HEADER = 4
COMPACT_TRAILER = 64
COMPACT_VERSION = 2
LEGACY_HEADER_CRC_AT = 4
LEGACY_COUNT_AT = 8
COMPACT_COUNT_AT = 2
COMPACT_VERSION_AT = 3
LANGUAGE_ALL = 0x007FFF00

# flags 的高 16 位是语言位；低位另有含义（本机见到 0x8000 与 0x0001，未定名）
LANGUAGE_BITS = {
    0x00010000: "ko", 0x00020000: "zh-Hans", 0x00040000: "zh-Hant", 0x00080000: "ja",
    0x00100000: "en", 0x00200000: "de", 0x00400000: "fr", 0x00800000: "es",
    0x00000100: "ru", 0x00000200: "pt-BR", 0x00000400: "es-419", 0x00000800: "it",
    0x00001000: "pl", 0x00002000: "tr", 0x00004000: "ar",
}


def describe_flags(flags: int) -> str:
    if flags == LANGUAGE_ALL:
        return "all"
    tags = [tag for bit, tag in LANGUAGE_BITS.items() if flags & bit]
    known = 0
    for bit in LANGUAGE_BITS:
        if flags & bit:
            known |= bit
    rest = flags & ~known
    if rest:
        tags.append(f"0x{rest:08X}")
    return "+".join(tags) if tags else "none"


class PapgtError(ValueError):
    """文件不是可解析的 pack group 表。"""


@dataclass(slots=True)
class Group:
    name: str
    flags: int
    name_offset: int
    pamt_crc: int

    @property
    def languages(self) -> str:
        return describe_flags(self.flags)


@dataclass(slots=True)
class PapgtFile:
    path: str
    file_size: int
    layout: str               # "compact" | "legacy"
    count_byte_offset: int
    header: bytes
    groups: list[Group]
    table_size: int
    trailer: bytes = field(default=b"")
    header_crc: int | None = None

    @property
    def authenticated(self) -> bool:
        """compact 布局由游戏认证；改动内容会导致整表拒绝加载。"""
        return self.layout == "compact"

    @property
    def writable(self) -> bool:
        return self.layout == "legacy"

    def serialize(self) -> bytes:
        """按解析结果重拼字节（names 按原偏移写入）。与原文相同才算布局理解正确。"""
        head = bytearray(self.header)
        body_table = bytearray(self.table_size)
        for g in self.groups:
            raw = g.name.encode("ascii") + b"\x00"
            if g.name_offset + len(raw) > self.table_size:
                raise PapgtError(f"组名 {g.name} 越出名字块")
            body_table[g.name_offset:g.name_offset + len(raw)] = raw
        records = b"".join(RECORD.pack(g.flags, g.name_offset, g.pamt_crc) for g in self.groups)
        return bytes(head) + records + struct.pack("<I", self.table_size) + bytes(body_table) + self.trailer

    def group(self, name: str) -> Group | None:
        for g in self.groups:
            if g.name == name:
                return g
        return None


def _read_name(table: bytes, offset: int) -> str:
    if offset >= len(table):
        raise PapgtError(f"名字偏移 {offset} 越过 {len(table)} 字节的名字块")
    end = table.find(b"\x00", offset)
    if end < 0:
        raise PapgtError(f"名字 {offset} 处未以 NUL 结尾")
    return table[offset:end].decode("ascii")


def _read_groups(data: bytes, header: int, count: int) -> tuple[list[Group], int, bytes]:
    size_at = header + count * RECORD.size
    if size_at + 4 > len(data):
        raise PapgtError(f"count={count} 时连名字块长度字段都放不下")
    table_size = struct.unpack_from("<I", data, size_at)[0]
    table_at = size_at + 4
    table_end = table_at + table_size
    if table_end > len(data):
        raise PapgtError("名字块被截断")
    table = data[table_at:table_end]
    groups = []
    for i in range(count):
        flags, name_offset, crc = RECORD.unpack_from(data, header + i * RECORD.size)
        groups.append(Group(name=_read_name(table, name_offset), flags=flags,
                            name_offset=name_offset, pamt_crc=crc))
    names = [g.name for g in groups]
    if len(set(n.casefold() for n in names)) != len(names):
        raise PapgtError("组名重复")
    return groups, table_size, data[table_end:]


def _parse_legacy(data: bytes, path: str) -> PapgtFile | None:
    if len(data) < LEGACY_HEADER + 4:
        return None
    stored_crc = struct.unpack_from("<I", data, LEGACY_HEADER_CRC_AT)[0]
    if pa_checksum(data[LEGACY_HEADER:]) != stored_crc:
        return None
    count = data[LEGACY_COUNT_AT]
    groups, table_size, trailer = _read_groups(data, LEGACY_HEADER, count)
    if trailer:
        raise PapgtError(f"legacy 布局尾部多余 {len(trailer)} 字节")
    return PapgtFile(path=path, file_size=len(data), layout="legacy",
                     count_byte_offset=LEGACY_COUNT_AT, header=data[:LEGACY_HEADER],
                     groups=groups, table_size=table_size, header_crc=stored_crc)


def _parse_compact(data: bytes, path: str) -> PapgtFile:
    if len(data) < COMPACT_HEADER + 4 + COMPACT_TRAILER:
        raise PapgtError(f"{path}: 太短，放不下 compact 布局")
    if data[COMPACT_VERSION_AT] != COMPACT_VERSION:
        raise PapgtError(f"{path}: 版本字节 {data[COMPACT_VERSION_AT]} != {COMPACT_VERSION}")
    count = data[COMPACT_COUNT_AT]
    groups, table_size, trailer = _read_groups(data, COMPACT_HEADER, count)
    if len(trailer) != COMPACT_TRAILER:
        raise PapgtError(f"{path}: 尾部 {len(trailer)} 字节，compact 布局应为 {COMPACT_TRAILER}")
    return PapgtFile(path=path, file_size=len(data), layout="compact",
                     count_byte_offset=COMPACT_COUNT_AT, header=data[:COMPACT_HEADER],
                     groups=groups, table_size=table_size, trailer=trailer)


def parse_papgt(path: str) -> PapgtFile:
    with open(path, "rb") as f:
        data = f.read()
    legacy = _parse_legacy(data, path)
    if legacy is not None:
        return legacy
    return _parse_compact(data, path)
