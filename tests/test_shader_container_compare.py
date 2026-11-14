"""Owned synthetic containers, not evidence of game-format compatibility."""
from pathlib import Path
import struct
import unittest
from types import SimpleNamespace

from tools.HStool.compare_shader_containers import analyze_bytes, dxbc, prefixed_names, sample


def metal():
    lib = bytearray(b'MTLB' + bytes(84))
    struct.pack_into('<Q', lib, 16, len(lib))
    return struct.pack('<6I', 5, 1, 16, 16, 1, len(lib)) + lib + bytes(4)


def windows():
    digest = bytes(range(16))
    chunk = b'HASH' + struct.pack('<I',20) + struct.pack('<I',0) + digest
    body = bytearray(b'DXBC'+bytes(28))
    struct.pack_into('<II',body,24,36+len(chunk),1)
    body += struct.pack('<I',36) + chunk
    return b'PASC'+struct.pack('<4I',8,36+len(body),61,36)+digest+body


class CompareTests(unittest.TestCase):
    def test_paair_bounds_and_kind(self):
        row = analyze_bytes(metal(),'a_b_5_c_3_d_e.paair')
        self.assertTrue(row['filename_kind_matches_header'])
        self.assertEqual(row['candidate_thread_dimensions'],[16,16,1])
        self.assertEqual(row['candidate_thread_volume'],256)
        with self.assertRaises(ValueError):analyze_bytes(metal()[:-5],'x.paair')

    def test_reflection_size_and_identifier_offsets(self):
        name=b'SceneConstantBuffer'
        body=struct.pack('<I',1)+struct.pack('<I',len(name))+name
        data=struct.pack('<II',24,1)+bytes(16)+struct.pack('<I',4+len(body))+body
        row=analyze_bytes(data,'x.pareflect')
        self.assertTrue(row['size_from_24_matches'])
        self.assertEqual(row['name_occurrences'],{'SceneConstantBuffer':1})
        self.assertEqual(prefixed_names(b'\xff'*24),[])
        for count in [0,1,2,3,4,5]:
            header=8+16*count
            data=struct.pack('<II',header,count)+bytes(16*count)+struct.pack('<I',4+len(body))+body
            row=analyze_bytes(data,'x.pareflect')
            self.assertTrue(row['header_formula_matches'])
            self.assertTrue(row['size_from_header_matches'])
            self.assertEqual(len(row['candidate_digest_blocks']),count)
            self.assertFalse(analyze_bytes(data,'x.pareflect',False)['prefixed_names'])

    def test_windows_digest_and_container_bounds(self):
        row=analyze_bytes(windows(),'x.padxil')
        self.assertTrue(row['pasc_digest_matches_hash_chunk'])
        broken=bytearray(windows());struct.pack_into('<I',broken,36+32,999999)
        with self.assertRaises(ValueError):analyze_bytes(bytes(broken),'x.padxil')
        with self.assertRaises(ValueError):dxbc(b'DXBC'+bytes(24))
        broken=bytearray(windows());struct.pack_into('<I',broken,4,9)
        with self.assertRaises(ValueError):analyze_bytes(bytes(broken),'x.padxil')

    def test_samples_stratified_and_deterministic(self):
        entries=[SimpleNamespace(path=f'z_{i}_5_c_3_d_e.paair') for i in range(10)]
        entries += [SimpleNamespace(path='named.paair'),SimpleNamespace(path='x.pareflect')]
        a=[e.path for e in sample(entries,2)]
        b=[e.path for e in sample(list(reversed(entries)),2)]
        self.assertEqual(sorted(a),sorted(b))
        self.assertEqual(len(a),4)


if __name__=='__main__':unittest.main()
