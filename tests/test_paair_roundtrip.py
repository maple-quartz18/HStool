import struct
import unittest
from tools.HStool.paair_roundtrip import audit, HEADER_WIDTHS


def payload(kind,tail=b'\0'*4):
    lib=bytearray(b'MTLB'+bytes(84));struct.pack_into('<Q',lib,16,len(lib))
    fields=[kind]+[1]*(len(HEADER_WIDTHS[kind])-1)
    return b''.join(v.to_bytes(w,'little') for v,w in zip(fields,HEADER_WIDTHS[kind]))+struct.pack('<I',len(lib))+lib+tail


class RoundtripTests(unittest.TestCase):
    def test_all_nine_header_shapes(self):
        expected=[25,61,33,37,8,24,8,40,28]
        for kind,offset in enumerate(expected):
            with self.subTest(kind=kind):
                r=audit(payload(kind),f'a_b_{kind}_c_3_d_e.paair')
                self.assertTrue(r['byte_exact'])
                self.assertEqual(r['mtlb_offset'],offset)
                self.assertEqual(r['depth'],'header-and-primary-library-envelope-only')

    def test_opaque_tail_explicit_not_claimed_complete(self):
        r=audit(payload(6,b'unknown tail'*20),'a_b_6_c_3_d_e.paair')
        self.assertEqual(r['opaque_bytes'],240)
        self.assertIn('opaque',r['limitation'])

    def test_bad_length_magic_type(self):
        data=payload(5)
        for bad in [data[:23],data[:30],struct.pack('<I',99)+data[4:],data[:24]+b'XXXX'+data[28:]]:
            with self.assertRaises(ValueError):audit(bad,'a_b_5_c_3_d_e.paair')

    def test_root_branch_distinct_from_stage_two(self):
        data=struct.pack('<5I',2,1853,0,0,0)
        r=audit(data,'named.paair')
        self.assertEqual(r['depth'],'complete-observed-grammar')
        self.assertEqual(r['opaque_bytes'],0)
        self.assertEqual(audit(payload(2),'a_b_2_c_3_d_e.paair')['category'],'shader-stage')


if __name__=='__main__':unittest.main()
