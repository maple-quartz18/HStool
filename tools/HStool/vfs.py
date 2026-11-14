"""PAMT 名字块（VFS 路径树）解析。

同一个块有两种编码，靠"文件后是否有扩展名表"区分（见 pamt.py）：

  legacy   [parent u32][len u8][name]，0xFFFFFFFF 表示根
  compact  [varint 父距离][len u8][name]，parent = self - distance，distance 0 表示根

compact 是 DLC 之后的构建才出现的；两者产出的路径语义相同。
"""

from __future__ import annotations

import struct

ROOT = 0xFFFFFFFF


class VfsBlock:
    """只读的名字块解析器，按条目起始偏移缓存已拼好的路径。"""

    __slots__ = ("block", "compact", "_cache")

    def __init__(self, block: bytes, compact: bool):
        self.block = bytes(block)
        self.compact = compact
        self._cache: dict[int, bytes] = {ROOT: b""}

    @property
    def mode(self) -> str:
        return "compact" if self.compact else "legacy"

    def name_bytes(self, offset: int) -> bytes:
        """取该偏移对应条目的完整路径（字节串）。"""
        cached = self._cache.get(offset)
        if cached is not None:
            return cached

        parts: list[tuple[int, bytes]] = []  # (条目起始偏移, 名字片段)
        cur = offset
        base = b""
        while True:
            hit = self._cache.get(cur)
            if hit is not None:
                base = hit
                break
            entity = cur
            if self.compact:
                pos = cur
                dist = shift = 0
                while True:
                    if pos >= len(self.block):
                        raise ValueError("compact VFS: 父距离被截断")
                    byte = self.block[pos]
                    pos += 1
                    dist |= (byte & 0x7F) << shift
                    if byte < 0x80:
                        break
                    shift += 7
                    if shift > 63:
                        raise ValueError("compact VFS: 父距离过大")
                if pos >= len(self.block):
                    raise ValueError("compact VFS: 名字长度被截断")
                length = self.block[pos]
                pos += 1
                if pos + length > len(self.block):
                    raise ValueError("compact VFS: 名字被截断")
                name = self.block[pos:pos + length]
                cur = entity - dist if dist else ROOT
            else:
                if entity == ROOT or entity + 5 > len(self.block):
                    base = b""
                    break
                parent = struct.unpack_from("<I", self.block, entity)[0]
                length = self.block[entity + 4]
                if entity + 5 + length > len(self.block):
                    raise ValueError("legacy VFS: 名字被截断")
                name = self.block[entity + 5:entity + 5 + length]
                cur = parent
            parts.append((entity, name))
            if len(parts) > 255:
                raise ValueError("VFS 路径深度超过 255")

        built = base
        for entity, name in reversed(parts):
            built = built + name
            self._cache[entity] = built
        return self._cache.get(offset, built)

    def path(self, offset: int) -> str:
        return self.name_bytes(offset).decode("utf-8", errors="replace")
