"""Unchanged-payload round trips of an isolated SAVE/lobby copy pair only.

Not an editor or deployer. No API accepts replacement payload bytes.
See SAVE_READONLY.md and save.py for format research provenance.
"""
from __future__ import annotations

import hmac
import json
import os
from pathlib import Path
import stat
import struct
import sys

from .save import MAX_BYTES, Parc, SaveError, _chacha, _save_key, decode_container

NAMES = ('save.save', 'lobby.save')


def _live_root() -> Path:
    return (Path.home() / 'Library/Application Support/Pearl Abyss/CD/save').resolve()


def _isolated(path: Path) -> None:
    resolved = path.resolve()
    live = _live_root()
    if resolved == live or live in resolved.parents:
        raise SaveError('roundtrip: live save directory is forbidden')
    if any(part.is_symlink() for part in (path, *path.parents)):
        raise SaveError('roundtrip: symlink paths are forbidden')


def _read_copy(path: Path) -> bytes:
    # O_NOFOLLOW also checks the final component at open time.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise SaveError('roundtrip: input must be a regular, non-hardlinked copy')
        data = source.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise SaveError('roundtrip: input exceeds limit')
    return data


def _reencode_unchanged(source: bytes) -> tuple[bytes, bytes]:
    """Only rebuild the authenticated source's own validated payload."""
    import lz4.block
    raw = decode_container(source)
    Parc(raw).validate()
    compressed = lz4.block.compress(raw, mode='high_compression', compression=9,
                                    store_size=False)
    if len(compressed) + 128 > MAX_BYTES:
        raise SaveError('roundtrip: encoded file exceeds limit')
    header = bytearray(source[:128])
    struct.pack_into('<II', header, 18, len(raw), len(compressed))
    header[26:42] = os.urandom(16)
    key = _save_key()
    header[42:74] = hmac.digest(key, compressed, 'sha256')
    encoded = bytes(header) + _chacha(compressed, key, header[26:42])
    if decode_container(encoded) != raw:
        raise SaveError('roundtrip: in-memory payload differs')
    return encoded, raw


def roundtrip_pair(copies: str | Path, output: str | Path) -> dict:
    """Require a copied pair and a fresh output directory; never replace files."""
    copies, output = Path(copies).absolute(), Path(output).absolute()
    _isolated(copies)
    _isolated(output)
    copies, output = copies.resolve(), output.resolve()
    if not copies.is_dir():
        raise SaveError('roundtrip: copy directory is missing')
    if output == copies or copies in output.parents or output in copies.parents:
        raise SaveError('roundtrip: input and output directories must be separate')
    if output.exists():
        raise SaveError('roundtrip: output directory must be new')
    sources = {}
    prepared = {}
    for name in NAMES:
        path = copies / name
        _isolated(path)
        sources[name] = _read_copy(path)
        prepared[name] = _reencode_unchanged(sources[name])
    # Prepare both members successfully before creating any output.
    for name in NAMES:
        if _read_copy(copies / name) != sources[name]:
            raise SaveError('roundtrip: source copy changed during validation')
    output.mkdir(mode=0o700)  # exclusive; parent must already exist
    try:
        for name in NAMES:
            encoded, raw = prepared[name]
            fd = os.open(output / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, 'wb') as destination:
                destination.write(encoded)
                destination.flush()
                os.fsync(destination.fileno())
            decoded = decode_container(_read_copy(output / name))
            if decoded != raw:
                raise SaveError('roundtrip: disk readback payload differs')
            Parc(decoded).validate()
        if any(_read_copy(copies / name) != sources[name] for name in NAMES):
            raise SaveError('roundtrip: source copy changed during write')
    except Exception:
        # Only remove files created in our exclusively-created directory.
        # No recursive deletion, and never remove a user's pre-existing output.
        for name in NAMES:
            (output / name).unlink(missing_ok=True)
        output.rmdir()
        raise
    return dict(status='ok', files=2, payload_bytes_equal=True,
                source_copies_unchanged=True, disk_readback='verified',
                records='verified', game_load_tested=False)


def run(args) -> int:
    try:
        result = roundtrip_pair(args.copies, args.out)
    except (SaveError, OSError, ImportError) as error:
        message = str(error) if isinstance(error, SaveError) else (
            'dependency unavailable' if isinstance(error, ImportError)
            else 'roundtrip: file operation failed (no source overwrite)')
        print(json.dumps(dict(status='error', error=message)), file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True, indent=2))
    return 0
