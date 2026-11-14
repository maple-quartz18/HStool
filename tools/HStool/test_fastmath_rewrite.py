#!/usr/bin/env python3
"""Fast flag accounting and package regression tests, no live game required."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from .batch_rebuild_air import rewrite_fast_math
from .package_fastmath import package_library


class RewriteTests(unittest.TestCase):
    def test_already_fast_counts_zero(self):
        source='  %1 = fmul fast <4 x float> %a, %b\n  %2 = fadd fast   float %a, %b\n'
        out,stats=rewrite_fast_math(source)
        self.assertEqual(out,source)
        self.assertEqual(stats['changes'],0)
        self.assertEqual(stats['already_fast'],2)
        self.assertEqual(stats['normalized_fast_format'],1)
        self.assertEqual(stats['expected_fast_instruction_count'],2)

    def test_partial_and_plain(self):
        source=('  %1 = fmul fast float %a, %b\n'
                '  %2 = fadd reassoc nsz float %a, %b\n'
                '  %3 = fsub float %a, %b\n'
                '  %4 = fcmp oeq float %a, %b\n')
        out,stats=rewrite_fast_math(source)
        self.assertEqual(stats['changes'],3)
        self.assertEqual(stats['already_fast'],1)
        self.assertEqual(stats['matched_existing'],2)
        self.assertEqual(stats['expected_fast_instruction_count'],4)
        self.assertEqual(out.count(' fast '),4)
        again,second=rewrite_fast_math(out)
        self.assertEqual(again,out)
        self.assertEqual(second['changes'],0)
        self.assertEqual(second['already_fast'],4)

    def test_pack_checks_expected_fast_not_change_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/'source';src.mkdir();(src/'verify').mkdir()
            data=b'MTLBfake';path=src/'fast.metallib';path.write_bytes(data)
            digest=hashlib.sha256(data).hexdigest();original='a'*64
            (src/'verify/report.json').write_text(json.dumps(dict(sha256=digest,
                decoded_fast_instruction_count=4,expected_fast_instruction_count=4)))
            out=root/'pack';out.mkdir();(out/'.checkpoints').mkdir()
            row=dict(original_sha256=original,changes=3,versions={'fast':{'path':str(path),'sha256':digest}})
            line=package_library((row,str(out),False))
            self.assertEqual(line,f'{original} {digest} {len(data)}\n')

if __name__=='__main__':unittest.main(verbosity=2)
