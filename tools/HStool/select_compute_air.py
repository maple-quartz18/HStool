#!/usr/bin/env python3
"""Select a bounded, deterministic set of ordinary single-module compute AIRs."""
import argparse
import json
from pathlib import Path
import re
from .pamt import parse_pamt
from ._shader_workers import inspect_sample
from .inspect_air import inspect
from ._multicore import add_jobs,workers,map_tasks,signature,prepare_output,write_json

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('inventory',type=Path)
    p.add_argument('pamt',type=Path)
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--count',type=int,default=1024)
    p.add_argument('--llvm-dis',default='/opt/homebrew/opt/llvm/bin/llvm-dis')
    add_jobs(p);a=p.parse_args(argv)
    if not 1<=a.count<=1024:p.error('count must be 1..1024')
    jobs=workers(a.jobs)
    index=parse_pamt(str(a.pamt))
    if not index.crc_ok() or index.consumed!=index.file_size:raise RuntimeError('PAMT failed')
    entries={e.path:e for e in index.entries}
    inventory=json.loads(a.inventory.read_text());unique={}
    for row in inventory:
        # Type5/offset24 is only a prefilter; actual AIR stage is checked below.
        if row['wrappers']==1 and row['mtlb_offset']==24:
            unique.setdefault(row['original_sha256'],row)
    stats={e.paz_file:[Path(e.paz_file).stat().st_size,Path(e.paz_file).stat().st_mtime_ns] for e in entries.values()}
    identity=dict(stage='select-compute-v1',count=a.count,inputs=signature(a.inventory,a.pamt),paz_stats=stats,
        tools=signature(__file__,inspect_sample.__code__.co_filename,Path(__file__).with_name('_multicore.py'),inspect.__code__.co_filename,a.llvm_dis))
    prepare_output(a.out,a.resume,identity)
    sample=a.out/'sample';sample.mkdir(exist_ok=True)
    selected=[];rejected=[]
    candidates=sorted(unique)
    # Bounded batches avoid decoding thousands of unnecessary files after reaching target.
    for start in range(0,len(candidates),64):
        tasks=[]
        for digest in candidates[start:start+64]:
            row=unique[digest];entry=entries[row['path']]
            tasks.append(((digest,entry,row['mtlb_offset'],row['metallib_bytes'],str(sample),a.llvm_dis),a.resume))
        for report,_,_,_ in map_tasks(inspect_sample,tasks,jobs):
            reason=None
            if len(report['modules'])!=1 or 'llvm_ir' not in report['modules'][0]:reason='module/decode'
            else:
                text=Path(report['modules'][0]['llvm_ir']).read_text()
                stages=re.findall(r'^!air\.(\w+) =',text,re.M)
                if 'kernel' not in stages or any(x in stages for x in ['vertex','fragment','mesh','object']):reason='not plain kernel'
                if re.search(r'irconverter_(?:hull|tessellator|domain|geometry)|DXILAIRComputeTess',text):reason='emulation helper'
            if reason:rejected.append(dict(sha256=report['sha256'],reason=reason))
            elif len(selected)<a.count:selected.append(report)
        write_json(a.out/'sample-report.json',selected);write_json(a.out/'rejected.json',rejected)
        print(f'selected={len(selected)}/{a.count} examined={min(start+64,len(candidates))} rejected={len(rejected)}',flush=True)
        if len(selected)==a.count:break
    if len(selected)!=a.count:raise RuntimeError('Not enough accepted compute libraries')
    write_json(a.out/'summary.json',dict(selected=len(selected),candidate_libraries=len(candidates),rejected=len(rejected),cpu_workers=jobs))

if __name__=='__main__':main()
