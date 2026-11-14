"""Build one replacement function; never relink unrelated MetalFX modules."""
import hashlib
import argparse
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / 'build/cd-metalfx409-exposure-20261111'
OUT = ROOT / 'build/cd-metalfx-auto-zero-fix-20261111'
SHA = 'da0225cc853c3dac172913805449a53057186e1beafeaac018f274977520be56'


def main(argv=None):
    argparse.ArgumentParser(description=__doc__).parse_args(argv)
    original = Path('/System/Library/Frameworks/MetalFX.framework/Resources/default.metallib')
    assert hashlib.sha256(original.read_bytes()).hexdigest() == SHA
    OUT.mkdir(exist_ok=True)
    text = (SRC / 'module-10.ll').read_text()
    assert hashlib.sha256(text.encode()).hexdigest() == '0b29079afb711767e5ce0f4e643eb73cd438feb1caa5909fb78af578eddfc61a'
    changes = {
        '%17 = fptrunc float %16 to half': '%17 = fadd fast float %16, 0.000000e+00',
        '%18 = insertelement <3 x half> poison, half %17, i64 0': '%18 = insertelement <3 x float> poison, float %17, i64 0',
        '%19 = fdiv fast <3 x half> <half 0xH3C00, half poison, half poison>, %18': '%19 = fdiv fast <3 x float> <float 1.000000e+00, float poison, float poison>, %18',
        '%20 = shufflevector <3 x half> %19, <3 x half> poison, <3 x i32> zeroinitializer': '%20 = shufflevector <3 x float> %19, <3 x float> poison, <3 x i32> zeroinitializer',
        '%42 = fmul fast <3 x half> %41, %20': '%cd_rgb_f32 = fpext <3 x half> %41 to <3 x float>\n  %42 = fmul fast <3 x float> %cd_rgb_f32, %20',
    }
    for a, b, lane in [(43, 44, 0), (46, 47, 1), (50, 51, 2)]:
        changes[f'%{a} = extractelement <3 x half> %42, i64 {lane}'] = f'%{a} = extractelement <3 x float> %42, i64 {lane}'
        changes[f'%{b} = fpext half %{a} to float'] = f'%{b} = fadd fast float %{a}, 0.000000e+00'
    for old, new in changes.items():
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    ll = OUT / 'luma-fp32.ll'
    ll.write_text(text)
    air = OUT / 'luma-fp32.air'
    subprocess.run(['xcrun', 'metal', '-target', 'air64-apple-macosx27.0.0', '-x', 'ir', '-c', str(ll), '-o', str(air)], check=True)
    library = OUT / 'luma-fp32.metallib'
    subprocess.run(['xcrun', 'metallib', str(air), '-o', str(library)], check=True)
    (OUT / 'identity.json').write_text(json.dumps(dict(original_sha256=SHA,
        replacement_sha256=hashlib.sha256(library.read_bytes()).hexdigest(),
        replacement_bytes=library.stat().st_size, changed_modules=[10],
        replacement_functions=['luma_log_sum'], untouched_original_modules=89), indent=2)+'\n')
    print((OUT / 'identity.json').read_text())


if __name__ == '__main__':
    main()
