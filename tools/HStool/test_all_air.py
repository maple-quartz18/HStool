#!/usr/bin/env python3
"""Extraction boundary/resume tests; no game process or assets modified."""
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest
from .select_all_air import extract

ROOT=Path(__file__).resolve().parents[2]

def library(payload):
    data=bytearray(88);data[:4]=b'MTLB'
    struct.pack_into('<Q',data,16,len(data)+len(payload))
    return bytes(data)+payload

class ExtractionTests(unittest.TestCase):
    def test_multiple_embedded_and_no_length_guess(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);path=root/'entry.metallib';out=root/'out'
            a,b=library(b'a'),library(b'b')
            path.write_bytes(b'HEAD'+struct.pack('<I',len(a))+a+b'TAIL'+struct.pack('<I',len(b))+b)
            result=extract((None,str(path),str(out),False))
            self.assertEqual([r['sha256'] for r in result['libraries']],
                             [hashlib.sha256(a).hexdigest(),hashlib.sha256(b).hexdigest()])
            self.assertEqual(result['rejected'],[])
            self.assertEqual(extract((None,str(path),str(out),True)),result)
            bc=Path(result['libraries'][0]['path']);bc.write_bytes(b'corrupt')
            extract((None,str(path),str(out),True))
            self.assertEqual(bc.read_bytes(),a)

    def test_invalid_outer_length(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);path=root/'entry.metallib';data=library(b'a')
            path.write_bytes(b'HEAD'+struct.pack('<I',len(data)+1)+data)
            result=extract((None,str(path),str(root/'out'),False))
            self.assertEqual(result['status'],'no_standalone_library')
            self.assertEqual(result['rejected'][0]['reason'],'outer MTLB length mismatch')

if __name__=='__main__':unittest.main(verbosity=2)
