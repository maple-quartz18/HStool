from dataclasses import replace
import struct
import unittest
from tools.HStool.paair_root import parse, inspect_bytes


def fixture():
    parts=[struct.pack('<3I',2,1853,3),
           struct.pack('<4I',0,1,1,2)+struct.pack('<5I',3,4,5,6,0xffffffff),
           struct.pack('<5I',1,2,7,8,9),struct.pack('<5I',2,3,10,11,12),
           struct.pack('<I',1),struct.pack('<13I',*range(13)),
           struct.pack('<I',4),struct.pack('<4Q',0,8,16,24)]
    return b''.join(parts)


class RootTests(unittest.TestCase):
    def test_complete_reconstruction(self):
        data=fixture();record=parse(data)
        self.assertEqual(record.reconstruct(),data)
        self.assertEqual([p.kind for p in record.parameters],[0,1,2])
        self.assertEqual(record.parameters[0].ranges[0][-1],0xffffffff)
        self.assertTrue(inspect_bytes(data)['byte_exact'])

    def test_all_truncations_rejected(self):
        data=fixture()
        for i in range(len(data)):
            with self.subTest(size=i),self.assertRaises(ValueError):parse(data[:i])

    def test_trailing_bytes_refused(self):
        with self.assertRaises(ValueError):parse(fixture()+b'\0')

    def test_unknown_header_and_kind_refused(self):
        for off,value in [(0,5),(12,99),(8,0xffffffff),(20,0xffffffff)]:
            data=bytearray(fixture());struct.pack_into('<I',data,off,value)
            with self.subTest(offset=off),self.assertRaises(ValueError):parse(bytes(data))

    def test_modified_records_cannot_reconstruct(self):
        record=parse(fixture())
        with self.assertRaises(ValueError):replace(record,header_words=(2,0)).reconstruct()

    def test_raw_sampler_float_bits_preserved(self):
        data=bytearray(fixture());off=len(data)-36-52
        struct.pack_into('<I',data,off+16,0x7fc12345)
        struct.pack_into('<I',data,off+32,0x80000000)
        self.assertEqual(parse(bytes(data)).reconstruct(),bytes(data))


if __name__=='__main__':unittest.main()
