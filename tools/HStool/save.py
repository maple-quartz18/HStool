"""Read-only SAVE/PARC reader; no editing, repair, or value export.

Format reference: geonuz/save-ultimate-crimson-desert @ 3836771db37e10e32c30a8c084727aa9d5cdf84f:
SaveContainer.cs / ParcLayout.cs (MPL-2.0, inherited Copyright 2026
RicePaddySoftware), ParcReader.cs (MIT, Copyright 2026 geonuz).
Independently structured implementation of the observed format.
"""
from __future__ import annotations

import hmac
import json
import struct
import sys
from dataclasses import dataclass
from pathlib import Path

MAX_BYTES = 128 * 1024 * 1024
MAX_DEPTH = 64


class SaveError(ValueError):
    """Safe diagnostic without target strings or gameplay values."""


class Cursor:
    def __init__(self, data: bytes, start: int = 0, end: int | None = None):
        self.data, self.pos = data, start
        self.end = len(data) if end is None else end

    def take(self, size: int) -> bytes:
        if size < 0 or self.pos < 0 or size > self.end - self.pos:
            raise SaveError(f'PARC truncated at offset {self.pos}')
        start = self.pos
        self.pos += size
        return self.data[start:self.pos]

    def number(self, size: int) -> int:
        return int.from_bytes(self.take(size), 'little')

    def text(self) -> str:
        try:
            return self.take(self.number(4)).decode('utf-8').rstrip('\0')
        except UnicodeError:
            raise SaveError('PARC invalid schema UTF-8') from None

    def expect(self, value: bytes) -> None:
        at = self.pos
        if self.take(len(value)) != value:
            raise SaveError(f'PARC invalid marker at offset {at}')


@dataclass(frozen=True)
class Field:
    name: str
    type_name: str
    kind: int
    size: int
    auxiliary: int


@dataclass(frozen=True)
class SchemaType:
    name: str
    fields: tuple[Field, ...]


def _chacha(data: bytes, key: bytes, nonce: bytes) -> bytes:
    """Account for backends that refuse low-32-bit counter overflow."""
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms
    counter = int.from_bytes(nonce[:8], 'little')
    parts = []
    offset = 0
    while offset < len(data):
        length = min(len(data) - offset, ((1 << 32) - (counter & 0xffffffff)) * 64)
        iv = counter.to_bytes(8, 'little') + nonce[8:]
        operation = Cipher(algorithms.ChaCha20(key, iv), mode=None).decryptor()
        parts.append(operation.update(data[offset:offset + length]) + operation.finalize())
        offset += length
        counter = (counter + (length + 63) // 64) & ((1 << 64) - 1)
    return b''.join(parts)


def _save_key() -> bytes:
    seed = bytes.fromhex('C41B8E730DF259A637CC04E9B12F9668DA107A853E61F9224DB80AD75C13EF90')
    material = b'^Pearl--#Abyss__@!!PRIVATE_HMAC_SECRET_CHECK'
    return bytes(seed[i] ^ material[i] for i in range(31)) + b'\0'


def decode_container(file: bytes) -> bytes:
    """Authenticate before decompressing; never returns unauthenticated data."""
    if len(file) < 144 or len(file) > MAX_BYTES or file[:4] != b'SAVE':
        raise SaveError('container: invalid SAVE size or magic')
    if struct.unpack_from('<H', file, 4)[0] != 2:
        raise SaveError('container: unsupported version (only SAVE v2 supported)')
    if struct.unpack_from('<H', file, 6)[0] != 128:
        raise SaveError('container: unsupported header size')
    expanded, packed = struct.unpack_from('<II', file, 18)
    if not 0 < expanded <= MAX_BYTES or not 0 < packed <= MAX_BYTES:
        raise SaveError('container: payload length exceeds limit or is zero')
    if len(file) != 128 + packed:
        raise SaveError('container: length mismatch or unknown trailing bytes')
    import lz4.block

    key = _save_key()
    # Original ChaCha20: 64-bit LE counter with carry, then 64-bit nonce.
    # This is not the IETF AEAD nonce layout and not PAZ filename key derivation.
    compressed = _chacha(file[128:], key, file[26:42])
    if not hmac.compare_digest(hmac.digest(key, compressed, 'sha256'), file[42:74]):
        raise SaveError('integrity: HMAC-SHA256 mismatch')
    try:
        raw = lz4.block.decompress(compressed, uncompressed_size=expanded)
    except (ValueError, lz4.block.LZ4BlockError):
        raise SaveError('compression: invalid LZ4 payload') from None
    if len(raw) != expanded:
        raise SaveError('compression: expanded length mismatch')
    return raw


class Parc:
    """Walk records retaining schema/counts, never decoded gameplay values."""
    def __init__(self, raw: bytes, *, visitor=None):
        if len(raw) > MAX_BYTES:
            raise SaveError('PARC exceeds size limit')
        self.raw = raw
        self.objects = self.fields_seen = self.lists = 0
        self.pointers: set[int] = set()
        self.visitor = visitor
        self._record_path = []
        self._field_path = []
        c = Cursor(raw)
        c.take(18)  # opaque preamble; not claimed to be a validated signature
        count = c.number(2)
        if not count:
            raise SaveError('PARC empty schema')
        types = []
        for _ in range(count):
            name = c.text()
            fields = []
            for _ in range(c.number(2)):
                field = Field(c.text(), c.text(), c.number(2), c.number(2), c.number(4))
                if field.kind > 7:
                    raise SaveError('PARC unsupported field kind')
                fields.append(field)
            types.append(SchemaType(name, tuple(fields)))
        self.types = tuple(types)
        self.schema_end = c.pos
        c.expect(b'\0' * 4)
        blocks, total = c.number(4), c.number(4)
        if total != len(raw) or blocks > (c.end - c.pos) // 20:
            raise SaveError('PARC invalid table length')
        end = c.pos + blocks * 20
        self.blocks = []
        for _ in range(blocks):
            type_id = c.number(4)
            c.take(8)
            offset, size = c.number(4), c.number(4)
            if type_id >= len(types) or offset != end or not 0 < size <= len(raw) - offset:
                raise SaveError('PARC invalid block bounds or type')
            self.blocks.append((type_id, offset, size))
            end = offset + size
        if end != len(raw):
            raise SaveError('PARC table does not cover payload')

    def mask(self, c: Cursor, type_id: int | None = None) -> tuple[int, int]:
        size = c.number(2)
        mask = int.from_bytes(c.take(size), 'little')
        if type_id is None:
            type_id = c.number(2)
        if type_id >= len(self.types) or size != (len(self.types[type_id].fields) + 7) // 8:
            raise SaveError('PARC invalid record type or mask size')
        return type_id, mask

    def object(self, c: Cursor, indexed: bool, depth: int) -> None:
        if depth >= MAX_DEPTH:
            raise SaveError('PARC nesting limit exceeded')
        start = c.pos
        type_id, mask = self.mask(c)
        c.expect(b'\0')
        identity = c.take(8)
        if not indexed and identity != b'\xff' * 8:
            raise SaveError('PARC invalid object identity marker')
        pointer = c.pos
        if c.number(4) != c.pos:
            raise SaveError('PARC invalid object payload pointer')
        payload = c.pos
        self.pointers.add(pointer)
        c.expect(b'\0' * 4)
        if self.visitor is not None:
            self._record_path.append((self.types[type_id].name, start))
        self.walk(c, type_id, mask, depth)
        if self.visitor is not None:
            self._record_path.pop()
        size = c.pos - payload
        if c.number(4) != size:
            raise SaveError('PARC invalid object payload size')
        self.objects += 1

    def walk(self, c: Cursor, type_id: int, mask: int, depth: int) -> None:
        for index, field in enumerate(self.types[type_id].fields):
            self.fields_seen += 1
            start = c.pos
            if self.visitor is not None:
                self._field_path.append(field.name)
            if not mask & (1 << index):
                if field.kind in (3, 6, 7):
                    c.expect(b'\1')
                if self.visitor is not None:
                    self.visitor(field, False, start, c.pos,
                                 tuple(self._record_path), tuple(self._field_path))
                    self._field_path.pop()
                continue
            kind = field.kind
            if kind in (0, 2):
                if not field.size:
                    raise SaveError('PARC zero-width scalar')
                c.take(field.size)
            elif kind in (1, 3):
                if kind == 3:
                    c.expect(b'\0')
                c.take(c.number(4) * field.size)
            elif kind in (4, 5):
                if kind == 5:
                    c.expect(b'\1')
                self.object(c, False, depth + 1)
            elif kind in (6, 7):
                self.lists += 1
                c.expect(b'\0')
                count = c.number(4)
                if kind == 7:
                    c.expect(b'\0')
                    c.take(4)  # next id, not a pointer
                    c.expect(b'\0' * 8)
                else:
                    c.expect(b'\0' * 13)
                if count > (c.end - c.pos) // 18:
                    raise SaveError('PARC list count exceeds remaining bytes')
                for _ in range(count):
                    self.object(c, kind == 7, depth + 1)
            if self.visitor is not None:
                self.visitor(field, True, start, c.pos,
                             tuple(self._record_path), tuple(self._field_path))
                self._field_path.pop()

    def validate(self) -> dict[str, int]:
        self.objects = self.fields_seen = self.lists = 0
        self.pointers.clear()
        self._record_path.clear()
        self._field_path.clear()
        for type_id, offset, size in self.blocks:
            c = Cursor(self.raw, offset, offset + size)
            _, mask = self.mask(c, type_id)
            c.expect(b'\0' * 4)
            if self.visitor is not None:
                self._record_path.append((self.types[type_id].name, offset))
            self.walk(c, type_id, mask, 0)
            if self.visitor is not None:
                self._record_path.pop()
            if c.pos != c.end:
                raise SaveError('PARC unaccounted block bytes')
        at = self.schema_end
        while True:
            at = self.raw.find(b'\xff' * 8, at)
            if at < 0:
                break
            pointer = at + 8
            if pointer + 4 <= len(self.raw):
                value = struct.unpack_from('<I', self.raw, pointer)[0]
                if value == pointer + 4 and pointer not in self.pointers:
                    raise SaveError('PARC unaccounted object pointer')
            at += 1
        return dict(types=len(self.types), blocks=len(self.blocks), objects=self.objects,
                    fields=self.fields_seen, lists=self.lists)


def inspect_file(path: str | Path) -> dict:
    with open(path, 'rb') as source:
        file = source.read(MAX_BYTES + 1)
    raw = decode_container(file)
    stats = Parc(raw).validate()
    return dict(status='ok', container_version=2, file_bytes=len(file),
                expanded_bytes=len(raw), hmac='verified', records='verified', **stats)


def run(args) -> int:
    try:
        summary = inspect_file(args.file)
    except (SaveError, OSError, ImportError) as error:
        message = str(error) if isinstance(error, SaveError) else (
            'dependency unavailable (requires cryptography and lz4)' if isinstance(error, ImportError)
            else 'unable to read input file')
        print(json.dumps(dict(status='error', error=message)), file=sys.stderr)
        return 1
    if args.save_cmd == 'check':
        print('PASS: SAVE v2 HMAC/LZ4/PARC structure (not a game-load guarantee)')
    else:
        print(json.dumps(summary, sort_keys=True, indent=2))
    return 0
