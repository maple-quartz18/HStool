#!/usr/bin/env python3
"""Read-only control/fast AIR and linked-library census; never changes a pack."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

from ._multicore import add_jobs, workers, map_tasks, signature, prepare_output, write_json


def inspect_row(task):
    row, root, manifest = task
    digest = row['original_sha256']; folder = Path(root)/digest
    result = dict(original_sha256=digest, rebuild_status=row['status'], in_manifest=digest in manifest,
                  legacy_changes=row.get('changes'), modules=[], failures=[])
    try:
        checkpoint=json.loads((folder/'accepted.checkpoint.json').read_text()) if row['status']!='failed' else {}
        artifacts=checkpoint.get('artifacts',{})
    except (OSError,ValueError):
        artifacts={}
        result['failures'].append('accepted checkpoint missing/corrupt')
    for module in row['modules']:
        i=module['index']; control=folder/f'control-{i}.ll'; fast=folder/f'fast-{i}.ll'
        try:
            a,b=control.read_bytes(),fast.read_bytes()
            for path,data in ((control,a),(fast,b)):
                expected=artifacts.get(str(path))
                if not expected or hashlib.sha256(data).hexdigest()!=expected:
                    result['failures'].append(f'{path.name}: checkpoint SHA missing/mismatch')
            aa,bb=a.splitlines(),b.splitlines()
            diff=sum(x!=y for x,y in zip(aa,bb))+abs(len(aa)-len(bb))
            result['modules'].append(dict(index=i, control_sha256=hashlib.sha256(a).hexdigest(),
                fast_sha256=hashlib.sha256(b).hexdigest(),identical=a==b,line_differences=diff,
                stages=module.get('stages',[])))
        except OSError as ex:
            result['failures'].append(f'module {i}: {ex}')
    for mode in ('control','fast'):
        try:
            data=(folder/f'{mode}.metallib').read_bytes()
            sha=hashlib.sha256(data).hexdigest()
            expected=row.get('versions',{}).get(mode,{}).get('sha256')
            if not expected or sha!=expected:result['failures'].append(f'{mode} metallib SHA mismatch/missing')
            result[mode+'_metallib_sha256']=sha
            if mode=='fast' and digest in manifest:
                if (sha,len(data))!=manifest[digest]:result['failures'].append('manifest SHA/size mismatch')
        except OSError as ex:result['failures'].append(f'{mode} metallib: {ex}')
    if row['status']=='failed':result['classification']='failed_not_comparable'
    elif result['failures'] or not result['modules']:result['classification']='incomplete'
    else:
        result['classification']='changed' if any(not m['identical'] for m in result['modules']) else 'identical'
        result['linked_control_fast_equal']=result['control_metallib_sha256']==result['fast_metallib_sha256']
    return result


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('report',type=Path);p.add_argument('manifest',type=Path);p.add_argument('--out',type=Path,required=True)
    add_jobs(p);a=p.parse_args(argv);jobs=workers(a.jobs)
    if a.resume:p.error('audit is a fresh read-only census; use a new output directory')
    rows=json.loads(a.report.read_text());manifest={}
    for line in a.manifest.read_text().splitlines():
        old,new,size=line.split()
        if not re.fullmatch('[0-9a-f]{64}',old) or not re.fullmatch('[0-9a-f]{64}',new) or old in manifest:raise ValueError('invalid/duplicate manifest')
        manifest[old]=(new,int(size))
    if len({x['original_sha256'] for x in rows})!=len(rows):raise ValueError('duplicate report hash')
    identity=dict(stage='air-control-fast-audit-v2',inputs=signature(a.report,a.manifest),
                  tools=signature(__file__,Path(__file__).with_name('_multicore.py')))
    prepare_output(a.out,False,identity)
    result=[]
    for n,row in enumerate(map_tasks(inspect_row,((x,str(a.report.parent),manifest) for x in rows),jobs),1):
        result.append(row)
        if n%1000==0:print(f'{n}/{len(rows)}',flush=True)
    known={x['original_sha256'] for x in result}
    summary=dict(rebuild_rows=len(result),manifest_entries=len(manifest),manifest_not_in_report=sorted(set(manifest)-known),
        classifications=dict(Counter(x['classification'] for x in result)),
        manifest_classifications=dict(Counter(x['classification'] for x in result if x['in_manifest'])),
        identical_linked_equal=sum(x['classification']=='identical' and x.get('linked_control_fast_equal',False) for x in result),
        identical_linked_different=sum(x['classification']=='identical' and not x.get('linked_control_fast_equal',False) for x in result),
        examined_modules=sum(len(x['modules']) for x in result),cpu_workers=jobs,
        limitation='Byte identity of pre-link LLVM IR, not semantic equivalence, runtime hit rate, final ISA identity, or performance.')
    write_json(a.out/'report.json',result);write_json(a.out/'summary.json',summary);print(json.dumps(summary,indent=2))
    if summary['manifest_not_in_report'] or any(x['classification']=='incomplete' for x in result):raise SystemExit(1)

if __name__=='__main__':main()
