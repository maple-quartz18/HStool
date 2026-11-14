"""Round trips only use owned synthetic pairs in disposable directories."""
import contextlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_hstool_save import container, fixture
from tools.HStool import save, save_roundtrip
from tools.HStool.__main__ import main


class RoundtripTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.copies = self.root / 'copies'
        self.output = self.root / 'encoded'
        self.copies.mkdir()
        self.raw = fixture()[0]
        self.original = container(self.raw)
        for name in save_roundtrip.NAMES:
            (self.copies / name).write_bytes(self.original)

    def test_pair_payload_identity_header_and_permissions(self):
        result = save_roundtrip.roundtrip_pair(self.copies, self.output)
        self.assertTrue(result['payload_bytes_equal'])
        self.assertFalse(result['game_load_tested'])
        self.assertEqual(self.output.stat().st_mode & 0o777, 0o700)
        for name in save_roundtrip.NAMES:
            self.assertEqual((self.copies / name).read_bytes(), self.original)
            file = (self.output / name).read_bytes()
            self.assertNotEqual(file[26:42], self.original[26:42])
            self.assertEqual(file[:18], self.original[:18])
            self.assertEqual(file[74:128], self.original[74:128])
            self.assertEqual(save.decode_container(file), self.raw)
            self.assertEqual(save.Parc(save.decode_container(file)).validate()['objects'], 4)
            self.assertEqual((self.output / name).stat().st_mode & 0o777, 0o600)

    def test_live_input_and_output_rejected_before_open(self):
        with patch.object(save_roundtrip, '_live_root', return_value=self.copies):
            with self.assertRaisesRegex(save.SaveError, 'live'):
                save_roundtrip.roundtrip_pair(self.copies, self.output)
        with patch.object(save_roundtrip, '_live_root', return_value=self.output):
            with self.assertRaisesRegex(save.SaveError, 'live'):
                save_roundtrip.roundtrip_pair(self.copies, self.output)
        self.assertFalse(self.output.exists())

    def test_missing_pair_bad_lobby_and_bad_records_no_output(self):
        lobby = self.copies / 'lobby.save'
        for data in (b'bad container', container(self.raw[:-1])):
            lobby.write_bytes(data)
            with self.assertRaises(save.SaveError):
                save_roundtrip.roundtrip_pair(self.copies, self.output)
            self.assertFalse(self.output.exists())
        lobby.unlink()
        with self.assertRaises(OSError):
            save_roundtrip.roundtrip_pair(self.copies, self.output)
        self.assertFalse(self.output.exists())

    def test_existing_nested_and_same_output_refused(self):
        self.output.mkdir()
        sentinel = self.output / 'keep'
        sentinel.write_bytes(b'keep')
        for target in (self.output, self.copies, self.copies / 'nested'):
            with self.assertRaises(save.SaveError):
                save_roundtrip.roundtrip_pair(self.copies, target)
        self.assertEqual(sentinel.read_bytes(), b'keep')

    def test_symlinks_and_hardlinks_refused(self):
        alias = self.root / 'alias'
        alias.symlink_to(self.copies, target_is_directory=True)
        with self.assertRaisesRegex(save.SaveError, 'symlink'):
            save_roundtrip.roundtrip_pair(alias, self.output)
        lobby = self.copies / 'lobby.save'
        lobby.unlink()
        lobby.symlink_to(self.copies / 'save.save')
        with self.assertRaisesRegex(save.SaveError, 'symlink'):
            save_roundtrip.roundtrip_pair(self.copies, self.output)
        lobby.unlink()
        os.link(self.copies / 'save.save', lobby)
        with self.assertRaisesRegex(save.SaveError, 'hardlinked'):
            save_roundtrip.roundtrip_pair(self.copies, self.output)
        self.assertFalse(self.output.exists())

    def test_readback_failure_cleans_only_owned_output(self):
        original = save_roundtrip._read_copy

        def corrupt(path):
            if path.parent == self.output:
                return b'bad readback'
            return original(path)

        with patch.object(save_roundtrip, '_read_copy', side_effect=corrupt):
            with self.assertRaises(save.SaveError):
                save_roundtrip.roundtrip_pair(self.copies, self.output)
        self.assertFalse(self.output.exists())
        for name in save_roundtrip.NAMES:
            self.assertEqual((self.copies / name).read_bytes(), self.original)

    def test_source_change_aborts_before_output(self):
        original = save_roundtrip._read_copy
        calls = 0

        def changed(path):
            nonlocal calls
            calls += 1
            data = original(path)
            return data + b'changed' if calls > 2 else data

        with patch.object(save_roundtrip, '_read_copy', side_effect=changed):
            with self.assertRaisesRegex(save.SaveError, 'changed'):
                save_roundtrip.roundtrip_pair(self.copies, self.output)
        self.assertFalse(self.output.exists())

    def test_cli_summary_privacy_and_exit(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(main(['save', 'roundtrip', str(self.copies),
                                   '--out', str(self.output)]), 0)
        self.assertNotIn(str(self.root), output.getvalue())
        self.assertNotIn('field0', output.getvalue())
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(['save', 'roundtrip', str(self.copies),
                                   '--out', str(self.output)]), 1)


if __name__ == '__main__':
    unittest.main()
