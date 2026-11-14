#!/usr/bin/env python3
import unittest
from .make_fp16_color_candidates import rewrite


def module(extra=''):
    return '''source_filename = "BloomExtractCS"
define void @BloomExtractCS() {
  %uv = fmul float %coord, %scale
  %r = fmul reassoc nsz arcp contract afn float %red, %weight
  %v0 = insertelement <4 x float> undef, float %r, i64 0
  %v1 = insertelement <4 x float> %v0, float 0.0, i64 1
  %v2 = insertelement <4 x float> %v1, float 0.0, i64 2
  %v3 = insertelement <4 x float> %v2, float 1.0, i64 3
'''+extra+'''  call void @air.write_texture_2d.v4f32(%texture %tex, <2 x i32> %pos, <4 x float> %v3, i32 0, i32 3)
  ret void
}
!air.kernel = !{!1}
'''


class ColorTests(unittest.TestCase):
    def test_only_terminal_color_multiply(self):
        result,stats=rewrite(module())
        self.assertEqual(stats['values'],['%r'])
        self.assertIn('%uv = fmul float %coord, %scale',result)
        self.assertIn('fmul half',result)
        self.assertIn('%r = select i1 %cd_half0_ok',result)
        self.assertIn('fcmp ole float %cd_half0_delta',result)

    def test_reject_unreviewed_pass(self):
        with self.assertRaises(ValueError):rewrite(module().replace('BloomExtractCS','TemporalAAUpsampleCS'))

    def test_noncolor_scalar_use_is_not_rewritten(self):
        with self.assertRaises(ValueError):rewrite(module('  %index = fptoui float %r to i32\n'))

    def test_shared_output_vector_rejected(self):
        with self.assertRaises(ValueError):rewrite(module('  %other = extractelement <4 x float> %v3, i64 0\n'))

    def test_nonmultiply_output_rejected(self):
        with self.assertRaises(ValueError):rewrite(module().replace('%r = fmul reassoc','%r = fadd reassoc'))

    def test_unknown_color_constructor_rejected(self):
        with self.assertRaises(ValueError):rewrite(module().replace('%v3 = insertelement <4 x float> %v2, float 1.0, i64 3','%v3 = call <4 x float> @other()'))


if __name__=='__main__':unittest.main(verbosity=2)
