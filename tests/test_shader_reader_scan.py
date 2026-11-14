import struct
import tempfile
from pathlib import Path
import unittest
from tools.HStool.trace_shader_readers import scan, layout
from tools.HStool.trace_blob_calls import scan_calls


class ScanTests(unittest.TestCase):
    def test_positive_and_negative_adrp_add(self):
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/'code'
            # adrp x1, current page; add x1,x1,#0x100
            p.write_bytes(struct.pack('<II',0x90000001,0x91040021)+bytes(24))
            target={'address':0x1100,'value':'paair'}
            self.assertEqual(len(scan((str(p),0,0x1000,0,8,{0x1000:[target]}))),1)
            self.assertEqual(scan((str(p),0,0x1000,0,8,{0x1000:[dict(address=0x1200)]})),[])

    def test_invalid_macho(self):
        with self.assertRaises(ValueError):layout(b'not macho')

    def test_direct_call_and_tail_call(self):
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/'calls'
            p.write_bytes(struct.pack('<III',0x94000004,0x14000003,0xd63f0100))
            rows=scan_calls((str(p),dict(offset=0,address=0x1000),0,12,{0x1010}))
            self.assertEqual([r['kind'] for r in rows],['BL','B'])
            self.assertEqual([r['pc'] for r in rows],['0x1000','0x1004'])


if __name__=='__main__':unittest.main()
