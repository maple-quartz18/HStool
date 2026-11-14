"""Strict read-only name-before-key staticinfo record directory reader.

Format cross-reference: SaveUltimate ClientTables.cs @ 3836771d (MIT).
No field semantics are inferred from an integer merely matching another key.
"""
from dataclasses import dataclass
import struct

LIMIT = 128 * 1024 * 1024


class Reader:
    def __init__(self, data: bytes, start: int = 0):
        self.data, self.pos, self.end = data, start, len(data)

    def take(self, count: int) -> bytes:
        if count < 0 or self.pos < 0 or count > self.end - self.pos:
            raise ValueError(f'staticinfo: truncated field at record offset {self.pos}')
        result = self.data[self.pos:self.pos + count]
        self.pos += count
        return result

    def number(self, size: int) -> int:
        return int.from_bytes(self.take(size), 'little')

    def text(self) -> str:
        return self.take(self.number(4)).decode('utf-8', errors='strict')

    def expect(self, value: bytes) -> None:
        start = self.pos
        if self.take(len(value)) != value:
            raise ValueError(f'staticinfo: unsupported marker at record offset {start}')


@dataclass(frozen=True)
class Record:
    key: int
    name: str
    offset: int
    data: bytes
    prefix: int


def records(header: bytes, body: bytes, *, multiline_names: bool = False) -> dict[int, Record]:
    if len(header) < 2 or len(header) > LIMIT or len(body) > LIMIT:
        raise ValueError('staticinfo: invalid table size')
    count, width = struct.unpack_from('<H', header)[0], 2
    if len(header) >= 4 and (len(header) - 4) % 8 == 0:
        n = struct.unpack_from('<I', header)[0]
        if n == (len(header) - 4) // 8:
            count, width = n, 4
    if not 0 < count <= 65535 or len(header) != width + count * 8:
        raise ValueError('staticinfo: unsupported index layout')
    entries = [struct.unpack_from('<II', header, width + i * 8) for i in range(count)]
    if entries[0][1] != 0:
        raise ValueError('staticinfo: first record must start at zero')
    result = {}
    for i, (key, offset) in enumerate(entries):
        end = entries[i + 1][1] if i + 1 < count else len(body)
        if key == 0 or key in result or not 0 <= offset < end <= len(body):
            raise ValueError('staticinfo: invalid record directory')
        data = body[offset:end]
        if len(data) < 9:
            raise ValueError('staticinfo: truncated identity')
        size = struct.unpack_from('<I', data)[0]
        if not 0 < size <= 512 or size + 9 > len(data):
            raise ValueError('staticinfo: invalid identity name length')
        name = data[4:4 + size].decode('utf-8', errors='strict')
        if any((ord(c) < 32 and not (multiline_names and c in '\r\n\t')) or ord(c) == 127 for c in name):
            raise ValueError('staticinfo: invalid identity name')
        if struct.unpack_from('<I', data, 4 + size)[0] != key or data[8 + size] != 0:
            raise ValueError('staticinfo: identity does not match index')
        result[key] = Record(key, name, offset, data, size + 9)
    return result
