#!/usr/bin/env python3
"""Inventory every local PA AIR entry and loose metallib, retaining all valid embedded libraries.

No stage filter, sample limit, archive writes, or game launch. Extraction checkpoints
verify source identities and artifacts. Rebuild separately with batch_rebuild_air.py.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import struct
from .pamt import parse_pamt
from .paz import decode_entry
from .inspect_air import inspect
from ._multicore import add_jobs, workers, map_tasks, signature, prepare_output, write_json, load_checkpoint, save_checkpoint


def extract(task):
    entry, loose, out, resume = task
    source = str(loose) if loose else entry.path
    identity = source if loose else str(entry.paz_file)+':'+str(entry.offset)+':'+source
    key = hashlib.sha256(identity.encode()).hexdigest()
    root = Path(out)/'entries'/key
    root.mkdir(parents=True, exist_ok=True)
    cp = root/'checkpoint.json'
    if resume:
        cached = load_checkpoint(cp, key)
        if cached is not None:
            return cached
    row = dict(source=source, libraries=[], rejected=[], status='ok')
    artifacts = []
    try:
        data = Path(loose).read_bytes() if loose else decode_entry(entry)[0]
        if not loose and len(data) != entry.orig_size:
            raise ValueError('decoded entry length mismatch')
        pos = 0
        while True:
            pos = data.find(b'MTLB', pos)
            if pos < 0:
                break
            start=pos; pos+=4
            if start+24>len(data):
                row['rejected'].append(dict(offset=start, reason='truncated MTLB header'));continue
            length=struct.unpack_from('<Q',data,start+16)[0]
            if length<88 or start+length>len(data):
                row['rejected'].append(dict(offset=start,reason='MTLB length out of bounds'));continue
            if start and (start<4 or struct.unpack_from('<I',data,start-4)[0]!=length):
                row['rejected'].append(dict(offset=start,reason='outer MTLB length mismatch'));continue
            lib=data[start:start+length]; digest=hashlib.sha256(lib).hexdigest()
            path=root/(digest+'.metallib');path.write_bytes(lib)
            report=inspect(path,root,None)  # Apple compiler decodes typed AIR during rebuild.
            report.update(archive_path=source,mtlb_offset=start)
            row['libraries'].append(report)
            artifacts.append(path)
            artifacts.extend(m['bitcode'] for m in report['modules'])
            pos=start+length
        if not row['libraries']:
            row['status']='no_standalone_library'
    except Exception as ex:
        row.update(status='failed',error=str(ex))
    if row['status']!='failed':save_checkpoint(cp,key,row,artifacts)
    return row


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('game',type=Path);p.add_argument('--out',type=Path,required=True)
    add_jobs(p);a=p.parse_args(argv);jobs=workers(a.jobs)
    entries=[];pamts=sorted((a.game/'packages').rglob('*.pamt'))
    if not pamts:raise RuntimeError('No package indices')
    for path in pamts:
        index=parse_pamt(str(path))
        if not index.crc_ok() or index.consumed!=index.file_size:raise RuntimeError(f'PAMT invalid: {path}')
        entries.extend(e for e in index.entries if e.path.lower().endswith(('.paair','.metallib')))
    loose=sorted(a.game.rglob('*.metallib'))
    sources=sorted({Path(e.paz_file) for e in entries}|set(loose))
    identity=dict(schema=1,stage='all-air',inputs=signature(*pamts),
        sources={str(s):[s.stat().st_size,s.stat().st_mtime_ns] for s in sources},
        tools=signature(__file__,inspect.__code__.co_filename,Path(__file__).with_name('_multicore.py'),
                        *Path('tools/HStool').glob('*.py')))
    prepare_output(a.out,a.resume,identity)
    print(f'CPU workers={jobs} PAMTs={len(pamts)} archive_entries={len(entries)} loose_libraries={len(loose)}',flush=True)
    tasks=[(e,None,str(a.out),a.resume) for e in entries]+[(None,str(s),str(a.out),a.resume) for s in loose]
    unique={};coverage=[]
    for n,row in enumerate(map_tasks(extract,tasks,jobs),1):
        coverage.append(row)
        for lib in row['libraries']:unique.setdefault(lib['sha256'],lib)
        if n%256==0:print(f'extracted={n}/{len(tasks)} unique={len(unique)}',flush=True)
    write_json(a.out/'sample-report.json',[unique[h] for h in sorted(unique)])
    write_json(a.out/'coverage.json',coverage)
    summary=dict(pamts=len(pamts),archive_entries=len(entries),loose_libraries=len(loose),unique_libraries=len(unique),
                 statuses=dict(Counter(r['status'] for r in coverage)),cpu_workers=jobs,
                 limitation='All local indexed PA AIR and loose metallib candidates; runtime-generated/system libraries not covered.')
    write_json(a.out/'summary.json',summary);print(json.dumps(summary,indent=2),flush=True)

if __name__=='__main__':main()
