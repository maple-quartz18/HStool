"""Synthetic archive/AIR fixtures; no game access, Metal execution or deployment."""
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

from tools.HStool.crypto import pa_checksum
from tools.HStool.inspect_air import inspect
from tools.HStool import _multicore

ROOT = Path(__file__).resolve().parents[1]


def library(marker=0):
    payload = b'BC\xc0\xde' + struct.pack('<I', marker)
    wrapper = struct.pack('<5I', 0x0b17c0de, 0, 20, len(payload), 0) + payload
    data = bytearray(b'MTLB' + bytes(84) + wrapper)
    struct.pack_into('<Q', data, 16, len(data))
    return bytes(data)


def archive(folder):
    names, entries, paz = bytearray(), bytearray(), bytearray()
    for i in range(131):
        name = f'{i}.paair'.encode()
        name_offset = len(names)
        names.extend(struct.pack('<IB', 0xffffffff, len(name)) + name)
        lib = library(i % 2)
        data = struct.pack('<6I', 5, 0, 0, 0, 0, len(lib)) + lib if i < 130 else struct.pack('<I', 2) + bytes(28)
        entries.extend(struct.pack('<IIIIHH', name_offset, len(paz), len(data), len(data), 0, 0))
        paz.extend(data)
    body = (struct.pack('<III', 0, len(paz), 0) + struct.pack('<I', 0)
            + struct.pack('<I', len(names)) + names + struct.pack('<II', 0, 131) + entries)
    (folder / '0.paz').write_bytes(paz)
    pamt = folder / '0.pamt'
    pamt.write_bytes(struct.pack('<III', pa_checksum(body), 1, 0) + body)
    return pamt


class ShaderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        self.decoder = self.directory / 'fake-llvm-dis'
        self.decoder.write_text(f'#!{sys.executable}\nimport pathlib,sys\n'
            'pathlib.Path(sys.argv[sys.argv.index("-o")+1]).write_text('
            '\'define void @synthetic() {\\n  %x = fadd fast float 1.0, 2.0\\n  ret void\\n}\\n!air.kernel = !{}\\n\')\n')
        self.decoder.chmod(0o755)

    def tearDown(self):
        self.temp.cleanup()

    def cli(self, *args, expected=0):
        command = [sys.executable, '-m', 'tools.HStool']
        result = subprocess.run(command + list(map(str, args)), cwd=ROOT,
                                capture_output=True, text=True, timeout=45)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def test_canonical_imports_and_removed_entries(self):
        from tools.HStool._multicore import map_tasks
        from tools.HStool._shader_workers import inventory_batch
        self.assertEqual(inspect.__module__, 'tools.HStool.inspect_air')
        self.assertFalse((ROOT / 'tools/cd_plugin/inspect_air.py').exists())
        self.assertFalse((ROOT / 'tools/cd_plugin/analyze_local_shaders.py').exists())
        self.assertFalse((ROOT / 'tools/cd_plugin/_multicore.py').exists())
        self.assertFalse((ROOT / 'tools/cd_plugin/_local_shader_workers.py').exists())
        self.assertIs(map_tasks, _multicore.map_tasks)
        self.assertEqual(inventory_batch.__module__, 'tools.HStool._shader_workers')

    def test_wrapper_bounds_and_decode_unknown(self):
        path = self.directory / 'sample.metallib'
        path.write_bytes(library())
        report = inspect(path, self.directory, None)
        self.assertEqual(len(report['modules']), 1)
        self.assertIn('decode_error', report['modules'][0])
        broken = bytearray(library())
        struct.pack_into('<I', broken, 88 + 12, 999999)
        path.write_bytes(broken)
        self.assertEqual(inspect(path, self.directory, None)['modules'], [])

    def test_inspect_cli(self):
        path = self.directory / 'sample.metallib'
        path.write_bytes(library())
        out = self.directory / 'inspect'
        self.cli('shader', 'inspect', path, '--out', out, '--llvm-dis', self.decoder)
        rows = json.loads((out / 'report.json').read_text())
        self.assertEqual(rows[0]['sha256'], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(len(rows[0]['modules'][0]['math_evidence']), 1)

    def test_directory_inspect_and_empty_rejection(self):
        inputs = self.directory / 'inputs'
        inputs.mkdir()
        self.cli('shader', 'inspect', inputs, '--out', self.directory / 'empty-out', expected=2)
        for i in range(2):
            (inputs / f'{i}.metallib').write_bytes(library(i))
        self.cli('shader', 'inspect', inputs, '--out', self.directory / 'out', '--llvm-dis', self.decoder)
        self.assertEqual(len(json.loads((self.directory / 'out/report.json').read_text())), 2)

    def test_archive_spawn_resume_and_serial(self):
        pamt = archive(self.directory)
        original = hashlib.sha256(pamt.read_bytes()).hexdigest()
        out = self.directory / 'parallel'
        args = [pamt, '--out', out, '--sample', '2', '--jobs', '2', '--llvm-dis', self.decoder]
        self.cli('shader', 'analyze', *args)
        summary = json.loads((out / 'summary.json').read_text())
        self.assertEqual((summary['paair_entries'], summary['valid_entries'], summary['unique_libraries'], summary['non_standalone_entries'], summary['failed_entries']), (131, 130, 2, 1, 0))
        files = list((out / 'sample').glob('*.bc'))
        self.assertEqual(len(files), 2)
        times = {str(p): p.stat().st_mtime_ns for p in files}
        self.cli('shader', 'analyze', *args, '--resume')
        self.assertEqual(times, {str(p): p.stat().st_mtime_ns for p in files})
        # Corrupt checkpoint artifacts are rebuilt, not silently accepted.
        files[0].write_bytes(b'corrupt')
        self.cli('shader', 'analyze', *args, '--resume')
        self.assertTrue(files[0].read_bytes().startswith(b'BC\xc0\xde'))
        serial = self.directory / 'serial'
        self.cli('shader', 'analyze', pamt, '--out', serial, '--sample', '2', '--jobs', '1', '--llvm-dis', self.decoder)
        other = json.loads((serial / 'summary.json').read_text())
        for key in ['paair_entries', 'valid_entries', 'unique_libraries', 'non_standalone_entries', 'wrapper_count_histogram', 'sample_stages', 'sample_flags_by_library']:
            self.assertEqual(summary[key], other[key])
        self.assertEqual(original, hashlib.sha256(pamt.read_bytes()).hexdigest())

    def test_cli_options_and_archive_unchanged(self):
        self.cli('shader', 'analyze', '--help')
        self.cli('shader', 'inspect', '--help')
        pamt = archive(self.directory)
        self.cli('archive', 'list', pamt, '--stats')
        self.cli('shader', 'analyze', pamt, '--out', self.directory / 'bad', '--sample', '0', expected=2)

    def test_removed_experimental_commands_rejected(self):
        for domain,command in [('save','complete-challenges'),('shader','paair-repack'),
                               ('shader','fp16-bounded'),('shader','fp16-mips'),('shader','rebuild-mips')]:
            with self.subTest(command=command):
                result=self.cli(domain,command,'--help',expected=2)
                self.assertIn('invalid choice',result.stderr)

    def test_all_migrated_cli_help_and_no_old_entries(self):
        from tools.HStool._offline_cli import TOOLS
        from importlib import import_module
        for domain, commands in TOOLS.items():
            for command, (module, _) in commands.items():
                with self.subTest(command=command):
                    # Importing helpers must not parse arguments, load an image,
                    # compile shaders or inspect any game process.
                    imported = import_module('tools.HStool.' + module)
                    self.assertTrue(callable(imported.main))
                    self.assertFalse((ROOT / f'tools/cd_plugin/{module}.py').exists())
                    result = self.cli(domain, command, '--help')
                    self.assertIn('usage:', result.stdout)
        for name in ['test_all_air.py', 'test_fastmath_rewrite.py',
                     'test_fp16_color_candidates.py', 'test_multicore.py', 'compare_f32.c',
                     'compare_f32.h', 'test_compare_f32.c', 'fp16_fma_bench.m', 'fp32_fma_bench.m',
                      'test_air_dispatch.m', 'test_metalfx_exposure_zero.m',
                     'validate_air_library.m', 'fastmath_smoke.metal']:
            self.assertTrue((ROOT / 'tools/HStool' / name).is_file(), name)
            self.assertFalse((ROOT / 'tools/cd_plugin' / name).exists(), name)


if __name__ == '__main__':
    unittest.main()
