#!/usr/bin/env python3
"""Offline tests; no game launch, injection or modification of an existing pack."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from ._multicore import (map_tasks, workers, save_checkpoint, load_checkpoint,
                        prepare_output, file_hash)

ROOT=Path(__file__).resolve().parents[2]
ARTIFACTS=ROOT/'build/cd-multicore-tests'


class UnitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ARTIFACTS.mkdir(parents=True,exist_ok=True)

    def test_workers(self):
        self.assertEqual(workers(1),1)
        self.assertEqual(workers(os.cpu_count() or 1),os.cpu_count() or 1)
        with self.assertRaises(ValueError):workers(-1)

    def test_order_and_exception(self):
        self.assertEqual(list(map_tasks(abs,range(-12,0),2)),list(map(abs,range(-12,0))))
        with self.assertRaises(ValueError):list(map_tasks(int,['1','bad','3'],2))

    def test_checkpoint_integrity_and_identity(self):
        with tempfile.TemporaryDirectory(dir=ARTIFACTS) as directory:
            out=Path(directory)/'out'
            prepare_output(out,False,dict(input='a'))
            prepare_output(out,True,dict(input='a'))
            with self.assertRaises(ValueError):prepare_output(out,True,dict(input='b'))
            artifact=out/'data';artifact.write_bytes(b'good')
            cache=out/'cache.json';save_checkpoint(cache,'key',dict(ok=True),[artifact])
            self.assertEqual(load_checkpoint(cache,'key'),dict(ok=True))
            self.assertIsNone(load_checkpoint(cache,'wrong'))
            artifact.write_bytes(b'bad');self.assertIsNone(load_checkpoint(cache,'key'))


@unittest.skipUnless((ROOT/'build/cd-air-99749/report.json').exists() and
                     (ROOT/'build/cd-air-rebuild/validate-library').exists(), 'retained AIR test artifacts unavailable')
class IntegrationTests(unittest.TestCase):
    def run_tool(self, script, *args):
        command={'batch_rebuild_air.py':'rebuild','package_fastmath.py':'package'}[script]
        run=subprocess.run([sys.executable,'-m','tools.HStool','shader',command,*map(str,args)],
            cwd=ROOT,capture_output=True,text=True,timeout=120)
        self.assertEqual(run.returncode,0,run.stdout+run.stderr)
        return run.stdout

    def test_compile_parallel_resume_and_repair(self):
        with tempfile.TemporaryDirectory(dir=ARTIFACTS) as directory:
            directory=Path(directory)
            rows=json.loads((ROOT/'build/cd-air-99749/report.json').read_text())[:5]
            source=directory/'input.json';source.write_text(json.dumps(rows))
            serial,parallel=directory/'serial',directory/'parallel'
            validator=ROOT/'build/cd-air-rebuild/validate-library'
            for dest,jobs in [(serial,1),(parallel,2)]:
                self.run_tool('batch_rebuild_air.py',source,'--out',dest,'--validator',validator,'--jobs',jobs)
            def result(dest):
                return [(r['status'],r.get('changes'),r.get('versions',{}).get('fast',{}).get('sha256'))
                        for r in json.loads((dest/'report.json').read_text())]
            self.assertEqual(result(serial),result(parallel))
            self.assertTrue(all(status!='failed' for status,_,_ in result(parallel)))
            files=list(parallel.glob('*/fast.metallib'))
            timestamps={p:p.stat().st_mtime_ns for p in files}
            output=self.run_tool('batch_rebuild_air.py',source,'--out',parallel,'--validator',validator,'--jobs',3,'--resume')
            self.assertEqual(output.count('cache hit'),5)
            self.assertEqual(timestamps,{p:p.stat().st_mtime_ns for p in files})
            damaged=files[0];digest=file_hash(damaged);damaged.write_bytes(b'corrupt')
            self.run_tool('batch_rebuild_air.py',source,'--out',parallel,'--validator',validator,'--jobs',2,'--resume')
            self.assertEqual(file_hash(damaged),digest)
            self.assertEqual(result(serial),result(parallel))
            # Packaging consumes the integrated per-worker verification reports.
            p1,p2=directory/'pack1',directory/'pack2'
            for dest,jobs in [(p1,1),(p2,2)]:
                self.run_tool('package_fastmath.py',parallel/'report.json','--out',dest,'--jobs',jobs)
            self.assertEqual((p1/'manifest.txt').read_bytes(),(p2/'manifest.txt').read_bytes())
            paths=list(p2.glob('*.metallib'));times={p:p.stat().st_mtime_ns for p in paths}
            self.run_tool('package_fastmath.py',parallel/'report.json','--out',p2,'--jobs',3,'--resume')
            self.assertEqual(times,{p:p.stat().st_mtime_ns for p in paths})
            first=paths[0];digest=file_hash(first);first.write_bytes(b'bad')
            self.run_tool('package_fastmath.py',parallel/'report.json','--out',p2,'--jobs',2,'--resume')
            self.assertEqual(file_hash(first),digest)


if __name__=='__main__':
    ARTIFACTS.mkdir(parents=True,exist_ok=True)
    unittest.main(verbosity=2)
