import argparse
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
from tools.HStool import compatibility
from tools.HStool.crypto import pa_checksum
from tools.HStool.pamt import Entry
from tools.HStool.paz import require_entry_dependencies


def fixture(folder):
    folder.mkdir(parents=True)
    body=struct.pack('<III',0,1,0)+struct.pack('<IIII',0,0,0,1)+struct.pack('<IIIIHH',0,0,1,1,0,0)
    p=folder/'0.pamt';p.write_bytes(struct.pack('<III',pa_checksum(body),1,0)+body)
    (folder/'0.paz').write_bytes(b'x')
    return p


class CompatibilityTests(unittest.TestCase):
    def test_index_crc_missing_file_and_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=fixture(Path(tmp)/'0000')
            r=compatibility.check_index(str(p));self.assertEqual(r['issues'],[])
            self.assertEqual(r['entries'],1);self.assertEqual(len(r['sha256']),64)
            (p.parent/'0.paz').unlink();self.assertTrue(compatibility.check_index(str(p))['issues'])
            b=bytearray(p.read_bytes());b[0]^=1;p.write_bytes(b)
            self.assertIn('header CRC mismatch',compatibility.check_index(str(p))['issues'])

    def test_real_spawn_and_missing_meta_not_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'packages';fixture(root/'0000')
            r=compatibility.audit(root,jobs=2)
            self.assertFalse(r['passed']);self.assertEqual(len(r['indexes']),1)
            self.assertTrue(any(x.startswith('pathc:') for x in r['issues']))
            self.assertTrue(any(x.startswith('papgt:') for x in r['issues']))

    def test_report_refuses_existing_and_game_asset_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'packages';fixture(root/'0000')
            existing=Path(tmp)/'old.json';existing.write_bytes(b'keep')
            for dest in [existing,root/'new.json']:
                with self.assertRaises(ValueError):compatibility.run(argparse.Namespace(packages_root=str(root),report=str(dest),jobs=2))
            self.assertEqual(existing.read_bytes(),b'keep')

    def test_report_new_output_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'packages';root.mkdir();out=Path(tmp)/'new.json'
            report={'passed':True,'identity':{},'indexes':[],'issues':[]}
            with patch.object(compatibility,'audit',return_value=report):
                self.assertEqual(compatibility.run(argparse.Namespace(packages_root=str(root),report=str(out),jobs=2)),0)
            self.assertTrue(json.loads(out.read_text())['passed'])

    def test_dependency_preflight_no_corruption_report(self):
        raw=Entry('a','x',0,1,1,0,0)
        compressed=Entry('a','x',0,1,2,0,2)
        with patch('importlib.import_module',side_effect=ImportError('fixture')) as importer:
            require_entry_dependencies([raw]);importer.assert_not_called()
            with self.assertRaisesRegex(RuntimeError,'archive was not audited'):require_entry_dependencies([compressed])

    def test_jobs_validation(self):
        for jobs in [0,33]:
            with self.assertRaises(ValueError):compatibility.audit('.',jobs)


if __name__=='__main__':unittest.main()
