"""Copy-only, fixed-width Abyss Artifact stack edit. Never deploys to live slots.

Item identity reference: SaveUltimate @ 3836771d resources/data/item_names.json:
75001 = Abyss_Artifact / Abyss Artifact; 75002 = Deactived_Abyss_Artifact /
Faded Abyss Artifact. Skills.cs also uses 75001, inventory bag 2.
Only those IDs and schema names are referenced, no game catalogs are distributed.
See SAVE_READONLY.md for provenance and safety boundaries.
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
from .save_roundtrip import _isolated, _read_copy

ARTIFACT_KEY = 75001
FADED_ARTIFACT_KEY = 75002
ARTIFACT_KINDS = {'normal': ARTIFACT_KEY, 'faded': FADED_ARTIFACT_KEY}
ARTIFACT_NAMES = {ARTIFACT_KEY: 'Abyss Artifact', FADED_ARTIFACT_KEY: 'Faded Abyss Artifact'}
MAX_QUANTITY = 999_999_999
MAX_SLOT_BYTES = 256 * 1024 * 1024
MAX_SLOT_FILES = 4096


def _check_item_key(item_key: int) -> None:
    if type(item_key) is not int or item_key not in ARTIFACT_NAMES:
        raise SaveError('artifacts: only normal (75001) and faded (75002) artifacts are supported')


def artifact_stack(raw: bytes, *, item_key: int = ARTIFACT_KEY) -> tuple[int, int]:
    """Find exactly one existing, owned bag-2 artifact stack via typed schema.

    No search for raw key bytes, no vendor/mercenary/skill-point edits, no inserts.
    Returns only its quantity offset and count to the caller (never CLI output).
    """
    _check_item_key(item_key)
    bags, items = {}, {}

    def visit(field, present, start, end, records, path):
        if not records or records[0][0] != 'InventorySaveData':
            return
        if ((len(records) == 1 and path == ('_inventorylist',))
                or (len(records) == 2 and records[1][0] == 'InventoryElementSaveData'
                    and path == ('_inventorylist', '_itemList'))):
            if field.kind not in (6, 7):
                raise SaveError('artifacts: unsupported inventory list layout')
            return
        if len(records) == 2 and records[1][0] == 'InventoryElementSaveData' and path == ('_inventorylist', '_inventoryKey'):
            target = bags.setdefault(records[1][1], {})
        elif (len(records) == 3 and records[1][0] == 'InventoryElementSaveData'
              and records[2][0] == 'ItemSaveData' and len(path) == 3
              and path[:2] == ('_inventorylist', '_itemList')):
            target = items.setdefault((records[1][1], records[2][1]), {})
        else:
            return
        if field.name in target:
            raise SaveError('artifacts: ambiguous record field')
        target[field.name] = (field, present, start, end)

    reader = Parc(raw, visitor=visit)
    inventory_blocks = [b for b in reader.blocks if reader.types[b[0]].name == 'InventorySaveData']
    if len(inventory_blocks) != 1:
        raise SaveError('artifacts: expected exactly one inventory block')
    reader.validate()

    def scalar(fields, name, type_name, size):
        entry = fields.get(name)
        if entry is None:
            raise SaveError('artifacts: required inventory field missing')
        field, present, start, end = entry
        if (not present or field.type_name != type_name or field.kind not in (0, 2)
                or field.size != size or end - start != size):
            raise SaveError('artifacts: unsupported inventory scalar layout')
        return int.from_bytes(raw[start:end], 'little'), start

    candidates = []
    numbers = []
    for (bag_record, _), fields in items.items():
        number_entry = fields.get('_itemNo')
        if number_entry is not None and number_entry[1]:
            number, _ = scalar(fields, '_itemNo', 'ItemNo', 8)
            numbers.append(number)
        # Reject missing bag metadata rather than assuming an owner/bag.
        bag, _ = scalar(bags.get(bag_record, {}), '_inventoryKey', 'InventoryKey', 2)
        if bag != 2:
            continue
        key_entry = fields.get('_itemKey')
        if key_entry is not None and not key_entry[1]:
            continue  # empty item slot, not an editable artifact
        key, _ = scalar(fields, '_itemKey', 'ItemKey', 4)
        if key != item_key:
            continue
        version, _ = scalar(fields, '_saveVersion', 'uint32', 4)
        number, _ = scalar(fields, '_itemNo', 'ItemNo', 8)
        quantity, offset = scalar(fields, '_stackCount', 'TStackCount', 8)
        if version != 1 or number in (0, (1 << 64) - 1) or quantity == 0:
            raise SaveError('artifacts: unsupported or empty artifact item record')
        candidates.append((offset, quantity, number))
    if len(candidates) != 1:
        raise SaveError('artifacts: require exactly one existing bag-2 artifact stack; no insertion or ambiguous edits')
    offset, quantity, number = candidates[0]
    if numbers.count(number) != 1:
        raise SaveError('artifacts: selected artifact item number is duplicated in inventory')
    return offset, quantity


def _edit_payload(raw: bytes, quantity: int, *, item_key: int = ARTIFACT_KEY) -> tuple[bytes, int]:
    _check_item_key(item_key)
    if type(quantity) is not int or not 1 <= quantity <= MAX_QUANTITY:
        raise SaveError('artifacts: quantity must be an integer from 1 to 999999999')
    offset, _ = artifact_stack(raw, item_key=item_key)
    result = raw[:offset] + struct.pack('<Q', quantity) + raw[offset + 8:]
    new_offset, new_quantity = artifact_stack(result, item_key=item_key)
    if (new_offset != offset or new_quantity != quantity or len(result) != len(raw)
            or result[:offset] != raw[:offset] or result[offset + 8:] != raw[offset + 8:]):
        raise SaveError('artifacts: edit escaped the single quantity field')
    return result, offset


def _encode_artifacts(source: bytes, quantity: int, *, item_key: int = ARTIFACT_KEY) -> tuple[bytes, bytes]:
    """No arbitrary payload API: only the validated fixed-width artifact edit."""
    import lz4.block
    _check_item_key(item_key)
    raw = decode_container(source)
    edited, _ = _edit_payload(raw, quantity, item_key=item_key)
    packed = lz4.block.compress(edited, mode='high_compression', compression=9, store_size=False)
    if len(packed) + 128 > MAX_BYTES:
        raise SaveError('artifacts: encoded size exceeds limit')
    header = bytearray(source[:128])
    struct.pack_into('<II', header, 18, len(edited), len(packed))
    header[26:42] = os.urandom(16)
    header[42:74] = hmac.digest(_save_key(), packed, 'sha256')
    encoded = bytes(header) + _chacha(packed, _save_key(), header[26:42])
    if decode_container(encoded) != edited:
        raise SaveError('artifacts: encoded payload mismatch')
    return encoded, edited


def _snapshot(root: Path) -> tuple[set[Path], dict[Path, bytes]]:
    """Snapshot the entire copied slot, including extras and empty directories."""
    directories, files = {Path('.')}, {}
    total = 0

    def walk(folder, depth=0):
        nonlocal total
        if depth > 32:
            raise SaveError('artifacts: slot directory nesting exceeds limit')
        with os.scandir(folder) as entries:
            for entry in entries:
                path = Path(entry.path)
                _isolated(path)
                relative = path.relative_to(root)
                if entry.is_dir(follow_symlinks=False):
                    directories.add(relative)
                    if len(directories) > MAX_SLOT_FILES:
                        raise SaveError('artifacts: too many slot directories')
                    walk(path, depth + 1)
                else:
                    info = entry.stat(follow_symlinks=False)
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                        raise SaveError('artifacts: only regular non-hardlinked slot copies are supported')
                    if len(files) >= MAX_SLOT_FILES or info.st_size > MAX_SLOT_BYTES - total:
                        raise SaveError('artifacts: slot copy size/count exceeds limit')
                    data = _read_copy(path)
                    total += len(data)
                    if total > MAX_SLOT_BYTES:
                        raise SaveError('artifacts: slot copy size exceeds limit')
                    files[relative] = data
    walk(root)
    if not all(Path(name) in files for name in ('save.save', 'lobby.save')):
        raise SaveError('artifacts: copied slot must contain save.save and lobby.save')
    return directories, files


def edit_copy(copies: str | Path, output: str | Path, quantity: int, *, item_key: int = ARTIFACT_KEY) -> dict:
    """Create output/backup (exact full slot) and output/edited (edited full slot)."""
    _check_item_key(item_key)
    copies, output = Path(copies).absolute(), Path(output).absolute()
    _isolated(copies)
    _isolated(output)
    copies, output = copies.resolve(), output.resolve()
    if not copies.is_dir():
        raise SaveError('artifacts: isolated copy directory missing')
    if copies == output or copies in output.parents or output in copies.parents:
        raise SaveError('artifacts: input and output directories must be separate')
    if output.exists():
        raise SaveError('artifacts: output must be a new directory; overwriting is forbidden')
    directories, files = _snapshot(copies)
    # Authenticate/validate lobby without changing its bytes or counter.
    Parc(decode_container(files[Path('lobby.save')])).validate()
    encoded, expected = _encode_artifacts(files[Path('save.save')], quantity, item_key=item_key)
    if _snapshot(copies) != (directories, files):
        raise SaveError('artifacts: source copies changed before write')
    created_files, created_dirs = [], []
    output.mkdir(mode=0o700)
    created_dirs.append(output)
    try:
        for variant in ('backup', 'edited'):
            root = output / variant
            root.mkdir(mode=0o700)
            created_dirs.append(root)
            for relative in sorted(directories - {Path('.')}, key=lambda p: (len(p.parts), str(p))):
                directory = root / relative
                directory.mkdir(mode=0o700)
                created_dirs.append(directory)
            for relative, original in files.items():
                data = encoded if variant == 'edited' and relative == Path('save.save') else original
                path = root / relative
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
                created_files.append(path)
                with os.fdopen(fd, 'wb') as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                if _read_copy(path) != data:
                    raise SaveError('artifacts: disk readback differs')
        if _snapshot(output / 'backup') != (directories, files):
            raise SaveError('artifacts: full slot backup verification failed')
        disk_raw = decode_container(_read_copy(output / 'edited/save.save'))
        if disk_raw != expected:
            raise SaveError('artifacts: edited payload disk readback differs')
        if artifact_stack(disk_raw, item_key=item_key)[1] != quantity:
            raise SaveError('artifacts: selected quantity disk readback differs')
        if _snapshot(copies) != (directories, files):
            raise SaveError('artifacts: source copies changed during write')
    except Exception:
        for path in reversed(created_files):
            path.unlink(missing_ok=True)
        for directory in reversed(created_dirs):
            directory.rmdir()
        raise
    return dict(status='ok', item=ARTIFACT_NAMES[item_key], item_key=item_key,
                edited_fields=1, field_width_bytes=8, full_slot_backup='verified',
                lobby_bytes_unchanged=True, unrelated_payload_bytes_unchanged=True,
                source_copies_unchanged=True, disk_readback='verified', game_load_tested=False)


def run(args) -> int:
    try:
        result = edit_copy(args.copies, args.out, args.quantity,
                           item_key=ARTIFACT_KINDS[getattr(args, 'kind', 'normal')])
    except (SaveError, OSError, ImportError) as error:
        message = str(error) if isinstance(error, SaveError) else (
            'artifacts: dependency unavailable' if isinstance(error, ImportError)
            else 'artifacts: file operation failed; no source overwrite')
        print(json.dumps(dict(status='error', error=message)), file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True, indent=2))
    return 0
