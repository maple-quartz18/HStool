"""Standard normal/faded artifact quantities, using owned synthetic saves only."""
import contextlib
import io
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from test_hstool_save import container, fixture, text, u16, u32
from tools.HStool import save, save_artifacts as artifacts, save_roundtrip
from tools.HStool.__main__ import main


def inventory(stacks=None, *, quantity_type='TStackCount', duplicate_field=False,
              empty_bag=False, item_version=1):
    # bag, key, item number, quantity: both supported keys plus unrelated items.
    if stacks is None:
        stacks = [(2, 75001, 10, 7), (2, 75002, 11, 9), (2, 1000822, 12, 1),
                  (1, 75001, 13, 21), (1, 75002, 14, 22)]
    fields = [('_saveVersion', 'uint32', 0, 4), ('_itemKey', 'ItemKey', 0, 4),
              ('_itemNo', 'ItemNo', 2, 8), ('_stackCount', quantity_type, 2, 8)]
    if duplicate_field:
        fields.append(fields[-1])
    types = [('InventorySaveData', [('_inventorylist', 'bags', 6, 0)]),
             ('InventoryElementSaveData', [('_inventoryKey', 'InventoryKey', 0, 2),
                                           ('_itemList', 'items', 6, 0)]),
             ('ItemSaveData', fields), ('OtherSaveData', [('unrelated', 'uint64', 0, 8)])]
    schema = bytearray(bytes(18) + u16(len(types)))
    for name, definitions in types:
        schema += text(name) + u16(len(definitions))
        for name, type_name, kind, size in definitions:
            schema += text(name) + text(type_name) + u16(kind) + u16(size) + u32(0)
    start = len(schema) + 12 + 40
    block = bytearray(u16(1) + b'\1' + bytes(4))

    def obj(type_id, write_fields, mask=None):
        mask = (1 << len(types[type_id][1])) - 1 if mask is None else mask
        block.extend(u16(1) + bytes([mask]) + u16(type_id) + b'\0' + b'\xff' * 8)
        payload = start + len(block) + 4
        block.extend(u32(payload) + bytes(4))
        write_fields()
        block.extend(u32(start + len(block) - payload))

    def listing(values, write):
        block.extend(b'\0' + u32(len(values)) + bytes(13))
        for value in values:
            write(value)

    def item(row):
        def write():
            block.extend(u32(item_version) + u32(row[1]) + struct.pack('<QQ', row[2], row[3]))
            if duplicate_field:
                block.extend(struct.pack('<Q', row[3]))
        obj(2, write)

    def bag(key):
        def write():
            block.extend(u16(key))
            if key == 99:
                block.extend(b'\1')
            else:
                listing([row for row in stacks if row[0] == key], item)
        obj(1, write, mask=1 if key == 99 else None)

    listing(list(dict.fromkeys(row[0] for row in stacks)) + ([99] if empty_bag else []), bag)
    other = u16(1) + b'\1' + bytes(4) + struct.pack('<Q', 123456789)
    total = start + len(block) + len(other)
    raw = bytes(schema + u32(0) + u32(2) + u32(total)
                + u32(0) * 3 + u32(start) + u32(len(block))
                + u32(3) + bytes(8) + u32(start + len(block)) + u32(len(other)) + block + other)
    save.Parc(raw).validate()
    return raw


class ArtifactQuantityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.copies = self.root / 'copies'
        self.copies.mkdir()
        self.raw = inventory()
        self.source = container(self.raw)
        self.lobby = container(fixture()[0])
        (self.copies / 'save.save').write_bytes(self.source)
        (self.copies / 'lobby.save').write_bytes(self.lobby)
        (self.copies / 'extra').mkdir()
        (self.copies / 'extra/private.bin').write_bytes(b'PRIVATE_EXTRA')
        (self.copies / 'empty').mkdir()

    def test_kind_map_and_legacy_defaults(self):
        self.assertEqual(artifacts.ARTIFACT_KINDS, {'normal': 75001, 'faded': 75002})
        self.assertEqual(artifacts.artifact_stack(self.raw)[1], 7)
        edited, _ = artifacts._edit_payload(self.raw, 100)
        self.assertEqual(artifacts.artifact_stack(edited)[1], 100)
        self.assertEqual(artifacts.artifact_stack(edited, item_key=75002)[1], 9)

    def test_each_kind_changes_only_its_eight_bytes(self):
        for key, old, other, other_count in [(75001, 7, 75002, 9), (75002, 9, 75001, 7)]:
            offset, count = artifacts.artifact_stack(self.raw, item_key=key)
            self.assertEqual(count, old)
            for target in (1, old, old + 111, artifacts.MAX_QUANTITY):
                edited, new_offset = artifacts._edit_payload(self.raw, target, item_key=key)
                self.assertEqual(offset, new_offset)
                self.assertEqual(edited[:offset], self.raw[:offset])
                self.assertEqual(edited[offset + 8:], self.raw[offset + 8:])
                self.assertEqual(len(edited), len(self.raw))
                self.assertEqual(artifacts.artifact_stack(edited, item_key=key)[1], target)
                self.assertEqual(artifacts.artifact_stack(edited, item_key=other)[1], other_count)

    def test_each_kind_encoded_roundtrip_and_header(self):
        for key in artifacts.ARTIFACT_NAMES:
            encoded, expected = artifacts._encode_artifacts(self.source, 100, item_key=key)
            self.assertEqual(save.decode_container(encoded), expected)
            self.assertEqual(artifacts.artifact_stack(expected, item_key=key)[1], 100)
            self.assertEqual(encoded[:18], self.source[:18])
            self.assertEqual(encoded[74:128], self.source[74:128])

    def test_both_kinds_full_backup_and_lobby_unchanged(self):
        for key in artifacts.ARTIFACT_NAMES:
            out = self.root / str(key)
            result = artifacts.edit_copy(self.copies, out, 100, item_key=key)
            self.assertEqual(result['item_key'], key)
            self.assertEqual(result['item'], artifacts.ARTIFACT_NAMES[key])
            self.assertFalse(result['game_load_tested'])
            self.assertEqual((out / 'backup/save.save').read_bytes(), self.source)
            for variant in ('backup', 'edited'):
                base = out / variant
                self.assertEqual((base / 'lobby.save').read_bytes(), self.lobby)
                self.assertEqual((base / 'extra/private.bin').read_bytes(), b'PRIVATE_EXTRA')
                self.assertTrue((base / 'empty').is_dir())
                self.assertEqual((base / 'save.save').stat().st_mode & 0o777, 0o600)
                self.assertEqual(base.stat().st_mode & 0o777, 0o700)
            self.assertEqual(artifacts.artifact_stack(save.decode_container(
                (out / 'edited/save.save').read_bytes()), item_key=key)[1], 100)
        self.assertEqual((self.copies / 'save.save').read_bytes(), self.source)
        self.assertEqual((self.copies / 'lobby.save').read_bytes(), self.lobby)

    def test_missing_selected_kind_never_edits_other_or_inserts(self):
        for key, other in ((75001, 75002), (75002, 75001)):
            raw = inventory([(2, other, 10, 5), (1, key, 11, 6)])
            with self.assertRaises(save.SaveError):
                artifacts._edit_payload(raw, 100, item_key=key)
            (self.copies / 'save.save').write_bytes(container(raw))
            out = self.root / str(key)
            with self.assertRaises(save.SaveError):
                artifacts.edit_copy(self.copies, out, 100, item_key=key)
            self.assertFalse(out.exists())

    def test_ambiguous_empty_and_duplicate_identity_refused(self):
        for key in artifacts.ARTIFACT_NAMES:
            variants = [[(2, key, 1, 5), (2, key, 2, 6)], [(2, key, 1, 0)],
                        [(2, key, 0, 5)], [(2, key, (1 << 64) - 1, 5)],
                        [(2, key, 1, 5), (1, 12345, 1, 8)]]
            for rows in variants:
                with self.subTest(key=key, rows=rows), self.assertRaises(save.SaveError):
                    artifacts.artifact_stack(inventory(rows), item_key=key)

    def test_sealed_and_unknown_ids_fail_before_file_operations(self):
        for key in (75000, 1000822, 1000339, 0, '75002', True):
            with patch.object(artifacts, '_snapshot') as snapshot:
                with self.assertRaises(save.SaveError):
                    artifacts.edit_copy(self.copies, self.root / 'out', 10, item_key=key)
                snapshot.assert_not_called()

    def test_quantity_and_schema_boundaries(self):
        for key in artifacts.ARTIFACT_NAMES:
            for quantity in (0, -1, artifacts.MAX_QUANTITY + 1, True, 1.1, '2'):
                with self.assertRaises(save.SaveError):
                    artifacts._edit_payload(self.raw, quantity, item_key=key)
            for raw in (inventory(quantity_type='UnknownCount'), inventory(duplicate_field=True),
                        inventory(item_version=2), fixture()[0]):
                with self.assertRaises(save.SaveError):
                    artifacts._edit_payload(raw, 100, item_key=key)
            self.assertEqual(artifacts.artifact_stack(inventory(empty_bag=True), item_key=key)[1],
                             7 if key == 75001 else 9)

    def test_path_guards_both_kinds(self):
        for key in artifacts.ARTIFACT_NAMES:
            out = self.root / f'out-{key}'
            with patch.object(save_roundtrip, '_live_root', return_value=self.copies):
                with self.assertRaises(save.SaveError):
                    artifacts.edit_copy(self.copies, out, 100, item_key=key)
            with patch.object(save_roundtrip, '_live_root', return_value=out):
                with self.assertRaises(save.SaveError):
                    artifacts.edit_copy(self.copies, out, 100, item_key=key)
            for target in (self.copies, self.copies / 'nested'):
                with self.assertRaises(save.SaveError):
                    artifacts.edit_copy(self.copies, target, 100, item_key=key)
            out.mkdir()
            (out / 'keep').write_bytes(b'keep')
            with self.assertRaises(save.SaveError):
                artifacts.edit_copy(self.copies, out, 100, item_key=key)
            self.assertEqual((out / 'keep').read_bytes(), b'keep')

    def test_linked_extra_files_refused(self):
        link = self.copies / 'extra/link'
        for kind in ('symlink', 'hardlink'):
            if kind == 'symlink':
                link.symlink_to(self.copies / 'save.save')
            else:
                os.link(self.copies / 'save.save', link)
            for key in artifacts.ARTIFACT_NAMES:
                with self.assertRaises(save.SaveError):
                    artifacts.edit_copy(self.copies, self.root / f'out-{key}', 100, item_key=key)
            link.unlink()

    def test_invalid_lobby_and_input_change_no_output(self):
        out = self.root / 'out'
        (self.copies / 'lobby.save').write_bytes(b'corrupt')
        with self.assertRaises(save.SaveError):
            artifacts.edit_copy(self.copies, out, 10, item_key=75002)
        self.assertFalse(out.exists())
        (self.copies / 'lobby.save').write_bytes(self.lobby)
        snapshot = artifacts._snapshot
        calls = 0

        def changed(root):
            nonlocal calls
            calls += 1
            directories, files = snapshot(root)
            if calls > 1:
                files[Path('new-file')] = b'change'
            return directories, files

        with patch.object(artifacts, '_snapshot', side_effect=changed), self.assertRaises(save.SaveError):
            artifacts.edit_copy(self.copies, out, 10, item_key=75002)
        self.assertFalse(out.exists())

    def test_write_failures_clean_only_owned_output(self):
        original_read = artifacts._read_copy
        for variant in ('backup', 'edited'):
            out = self.root / variant

            def faulty(path):
                return b'bad readback' if path == out / variant / 'save.save' else original_read(path)

            with patch.object(artifacts, '_read_copy', side_effect=faulty), self.assertRaises(save.SaveError):
                artifacts.edit_copy(self.copies, out, 10, item_key=75002)
            self.assertFalse(out.exists())
        self.assertEqual((self.copies / 'save.save').read_bytes(), self.source)

    def test_cli_kind_and_legacy_commands_privacy(self):
        for kind, key in ((None, 75001), ('normal', 75001), ('faded', 75002)):
            out = self.root / str(kind)
            argv = ['save', 'set-artifacts', str(self.copies), '--quantity', '100', '--out', str(out)]
            if kind is not None:
                argv += ['--kind', kind]
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                self.assertEqual(main(argv), 0)
            report = json.loads(stdout.getvalue())
            self.assertEqual(report['item_key'], key)
            for secret in (str(self.root), 'PRIVATE_EXTRA', 'private.bin', 'quantity'):
                self.assertNotIn(secret, stdout.getvalue())
            edited = save.decode_container((out / 'edited/save.save').read_bytes())
            self.assertEqual(artifacts.artifact_stack(edited, item_key=key)[1], 100)

    def test_cli_rejects_sealed_and_missing_quantity(self):
        for flags in (['--kind', 'sealed', '--quantity', '10'], ['--kind', 'faded']):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                main(['save', 'set-artifacts', str(self.copies), '--out', str(self.root / 'out'), *flags])
        self.assertFalse((self.root / 'out').exists())

    def test_help_aliases_document_both_kinds_without_file_operations(self):
        for prefix in ([], ['save'], ['save', 'set-artifacts']):
            outputs = []
            for flag in ('-h', '--help', '-help'):
                stdout = io.StringIO()
                with patch.object(artifacts, 'edit_copy') as edit:
                    with contextlib.redirect_stdout(stdout), self.assertRaises(SystemExit) as result:
                        main([*prefix, flag])
                    self.assertEqual(result.exception.code, 0)
                    edit.assert_not_called()
                outputs.append(stdout.getvalue())
            self.assertEqual(outputs[0], outputs[1])
            self.assertEqual(outputs[0], outputs[2])
            if prefix:
                for expected in ('75001', '75002', 'normal', 'faded', '副本'):
                    self.assertIn(expected, outputs[0])


if __name__ == '__main__':
    unittest.main()
