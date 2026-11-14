"""Isolated GPU arithmetic and runtime-hook regression; never launches the game."""
import argparse
import json
import os
from pathlib import Path
import subprocess


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--plugin', type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    out = root / 'build/cd-metalfx-auto-zero-fix-20261111'
    host = out / 'test_zero'
    subprocess.run(['xcrun', 'clang', '-fobjc-arc', '-fblocks', '-O2',
                    '-framework', 'Metal', '-framework', 'Foundation',
                    str(root / 'tools/HStool/test_metalfx_exposure_zero.m'), '-o', str(host)], check=True)
    corrupt = out / 'corrupt-luma-test.metallib'
    data = bytearray((out / 'luma-fp32.metallib').read_bytes())
    data[-1] ^= 1
    corrupt.write_bytes(data)
    clean = {k: v for k, v in os.environ.items() if not k.startswith(('CD_', 'DYLD_', 'MTL_'))}
    hooked = dict(DYLD_INSERT_LIBRARIES=str(args.plugin.resolve()), CD_FX_EXPOSURE='auto',
                  CD_FX_AUTO_ZERO_FIX='1', CD_TEST_SYSTEM_URL='1', CD_TEXPROBE='0',
                  CD_MOUSE_GUARD='0', CD_KBD_GUARD='0')
    cases = [
        ('original', {}, False),
        ('direct-fix', dict(CD_TEST_LUMA_LIBRARY=str(out / 'luma-fp32.metallib')), False),
        ('hook-on', hooked | dict(CD_TEST_EXPECT_FIX='1'), True),
        ('hook-specialized', hooked | dict(CD_TEST_EXPECT_FIX='1', CD_TEST_SPECIALIZED='1'), True),
        ('hook-off', hooked | dict(CD_FX_AUTO_ZERO_FIX='0'), False),
        ('non-auto', hooked | dict(CD_FX_EXPOSURE='0'), False),
        ('corrupt', hooked | dict(CD_FX_AUTO_ZERO_LIBRARY=str(corrupt)), False),
        ('trace-coexist', hooked | dict(CD_TEST_EXPECT_FIX='1', CD_SHADER_TRACE='1'), True),
    ]
    results = []
    baseline = None
    for name, env, expect_hook in cases:
        process = subprocess.Popen([str(host)], env=clean | env, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True)
        stdout, stderr = process.communicate(timeout=60)
        (out / f'{name}.jsonl').write_text(stdout)
        (out / f'{name}.stderr').write_text(stderr)
        rows = [json.loads(line) for line in stdout.splitlines()]
        assert process.returncode == 0 and len(rows) == 9, (name, process.returncode, stderr)
        log = Path.home() / f'Library/Logs/cd-plugin/texprobe-{process.pid}.log'
        text = log.read_text() if log.exists() else ''
        (out / f'{name}.plugin.log').write_text(text)
        assert ('substituted luma_log_sum' in text) == expect_hook, name
        if name == 'corrupt':
            assert 'fallback: patch missing/corrupt' in text
        if name == 'original':
            baseline = rows
        if name in ('direct-fix', 'hook-on', 'hook-specialized', 'trace-coexist'):
            for old, new in zip(baseline, rows):
                if old['infinite_luma_groups'] == 0:
                    assert old == new, (name, old, new)
        results.append(dict(case=name, exit=process.returncode, pid=process.pid,
                            substituted=expect_hook, gpu_cases=len(rows)))
        print('PASS', name)
    (out / 'tests.json').write_text(json.dumps(results, indent=2) + '\n')


if __name__ == '__main__':
    main()
