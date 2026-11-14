"""Owned synthetic SAVE/PARC fixtures; never needs personal saves."""
import contextlib
import hashlib
import hmac
import io
from pathlib import Path
import struct
import tempfile
import unittest

from tools.HStool import save
from tools.HStool.__main__ import main


def u16(n):
    return struct.pack('<H', n)


def u32(n):
    return struct.pack('<I', n)


def text(value):
    value = value.encode()
    return u32(len(value)) + value


def fixture():
    # Root exercises every kind, present and absent; child holds one scalar.
    fields = [(f'field{i}', kind, 4) for i, kind in enumerate(range(8))]
    fields += [(f'absent{i}', kind, 4) for i, kind in enumerate(range(8))]
    schema = bytearray(b'\0' * 18 + u16(2))
    for name, definitions in [('Root', fields), ('Child', [('value', 0, 4)])]:
        schema += text(name) + u16(len(definitions))
        for name, kind, size in definitions:
            schema += text(name) + text('opaque') + u16(kind) + u16(size) + u32(0)
    start = len(schema) + 12 + 20
    record = bytearray(u16(2) + b'\xff\0' + u32(0))
    locations = []

    def child(indexed=False):
        record.extend(u16(1) + b'\1' + u16(1) + b'\0')
        record.extend(b'\x07' * 8 if indexed else b'\xff' * 8)
        locations.append(start + len(record))
        record.extend(u32(start + len(record) + 4))
        record.extend(u32(0) + u32(123) + u32(8))

    for kind in range(8):
        if kind in (0, 2):
            record += u32(123)
        elif kind in (1, 3):
            record += (b'\0' if kind == 3 else b'') + u32(2) + u32(4) + u32(5)
        elif kind in (4, 5):
            if kind == 5:
                record += b'\1'
            child()
        else:
            record += b'\0' + u32(1)
            record += b'\0' + u32(2) + b'\0' * 8 if kind == 7 else b'\0' * 13
            child(kind == 7)
    record += b'\1' * 3
    raw = bytes(schema + u32(0) + u32(1) + u32(start + len(record))
                + u32(0) * 3 + u32(start) + u32(len(record)) + record)
    return raw, locations


def container(raw, compressed=None, expanded=None):
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms
    import lz4.block
    seed = bytes.fromhex('C41B8E730DF259A637CC04E9B12F9668DA107A853E61F9224DB80AD75C13EF90')
    material = b'^Pearl--#Abyss__@!!PRIVATE_HMAC_SECRET_CHECK'
    key = bytes(seed[i] ^ material[i] for i in range(31)) + b'\0'
    compressed = lz4.block.compress(raw, store_size=False) if compressed is None else compressed
    header = bytearray(128)
    header[:8] = b'SAVE' + u16(2) + u16(128)
    header[18:26] = u32(len(raw) if expanded is None else expanded) + u32(len(compressed))
    header[26:42] = bytes(range(16))
    header[42:74] = hmac.digest(key, compressed, 'sha256')
    enc = Cipher(algorithms.ChaCha20(key, header[26:42]), None).encryptor()
    return bytes(header) + enc.update(compressed) + enc.finalize()


class SaveTests(unittest.TestCase):
    def test_crypto_backend_counter_carry_and_rfc_vector(self):
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms
        key = bytes(range(32))

        def transform(nonce, length):
            return save._chacha(bytes(length), key, bytes.fromhex(nonce))

        expected = bytes.fromhex(
            '10f1e7e4d13b5915500fdd1fa32071c4c7d1f4c733c068030422aa9ac3d46c4e'
            'd2826446079faa0914c2d705d98b02a2b5129cd1de164eb9cbd083e8a2503c4e')
        self.assertEqual(transform('01000000000000090000004a00000000', 64), expected)
        self.assertEqual(transform('ffffffff050000000000000000000000', 128)[64:],
                         transform('00000000060000000000000000000000', 64))

    def test_schema_and_block_corruption(self):
        raw, _ = fixture()
        reader = save.Parc(raw)
        for offset in (24, reader.schema_end, reader.schema_end + 8,
                       reader.schema_end + 12, reader.schema_end + 24):
            bad = bytearray(raw)
            bad[offset] = 255
            with self.subTest(offset=offset), self.assertRaises(save.SaveError):
                save.Parc(bytes(bad)).validate()

    def test_all_kinds_and_repeat_validation(self):
        raw, _ = fixture()
        reader = save.Parc(raw)
        expected = dict(types=2, blocks=1, objects=4, fields=20, lists=2)
        self.assertEqual(reader.validate(), expected)
        self.assertEqual(reader.validate(), expected)
        self.assertEqual(save.decode_container(container(raw)), raw)

    def test_reject_container_mutations(self):
        file = container(fixture()[0])
        for offset in (0, 4, 6, 18, 22, 26, 42, 128):
            bad = bytearray(file)
            bad[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(save.SaveError):
                save.decode_container(bytes(bad))
        for bad in (file[:100], file[:-1], file + b'X'):
            with self.assertRaises(save.SaveError):
                save.decode_container(bad)

    def test_authenticated_bad_compression_and_limit(self):
        with self.assertRaises(save.SaveError):
            save.decode_container(container(b'x', b'not an LZ4 block'))
        with self.assertRaises(save.SaveError):
            save.decode_container(container(b'x', expanded=save.MAX_BYTES + 1))

    def test_record_pointer_size_marker_and_toc(self):
        raw, pointers = fixture()
        for offset in (pointers[0], pointers[0] + 12, len(raw) - 1):
            bad = bytearray(raw)
            bad[offset] ^= 2
            with self.subTest(offset=offset), self.assertRaises(save.SaveError):
                save.Parc(bytes(bad)).validate()
        for length in (0, 19, len(raw) - 1):
            with self.assertRaises(save.SaveError):
                save.Parc(raw[:length]).validate()

    def test_unknown_kind_and_depth_fail_closed(self):
        raw, _ = fixture()
        bad = bytearray(raw)
        # First field kind follows type name, field count, field/type strings.
        offset = 20 + len(text('Root')) + 2 + len(text('field0')) + len(text('opaque'))
        bad[offset:offset + 2] = u16(8)
        with self.assertRaises(save.SaveError):
            save.Parc(bytes(bad))
        from unittest.mock import patch
        with patch.object(save, 'MAX_DEPTH', 1), self.assertRaises(save.SaveError):
            save.Parc(raw).validate()

    def test_cli_privacy_exit_codes_and_no_writes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'PRIVATE_PLAYER.save'
            path.write_bytes(container(fixture()[0]))
            before = hashlib.sha256(path.read_bytes()).digest()
            for command in ('inspect', 'check'):
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    self.assertEqual(main(['save', command, str(path)]), 0)
                for secret in ('PRIVATE_PLAYER', directory, 'field0', 'Root', 'Child'):
                    self.assertNotIn(secret, output.getvalue())
            self.assertEqual(list(Path(directory).iterdir()), [path])
            self.assertEqual(hashlib.sha256(path.read_bytes()).digest(), before)
            path.write_bytes(b'PRIVATE_CHARACTER')
            error = io.StringIO()
            with contextlib.redirect_stderr(error):
                self.assertEqual(main(['save', 'check', str(path)]), 1)
            self.assertNotIn('PRIVATE', error.getvalue())


if __name__ == '__main__':
    unittest.main()
