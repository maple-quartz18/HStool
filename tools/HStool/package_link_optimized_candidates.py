#!/usr/bin/env python3
"""Package diagnosed linker-optimized candidates, never auto-enable/deploy.

Counts are preserved as observed, not rewritten to masquerade as equal.
Requires the original rejected result plus independent Apple IR diagnosis.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re

from ._multicore import (add_jobs, workers, map_tasks, signature, prepare_output,
                        load_checkpoint, save_checkpoint, write_json)


def package_candidate(task):
    rejected, diagnosis, diagnosis_root, output, resume = task
    original=rejected['original_sha256']
    info=rejected['versions']['fast']
    library=Path(info['path'])
    verify=library.parent/'verify/report.json'
    evidence=Path(diagnosis_root)/original
    paths=[library,verify,evidence/'result.json',evidence/'assembled.ll',evidence/'linked.ll',
           library.parent/'fast-0.ll',library.parent/'validate-control.log',library.parent/'validate-fast.log']
    key=dict(inputs=signature(*paths),diagnosis=diagnosis,rejected=rejected)
    checkpoint=Path(output)/'.checkpoints'/(original+'.json')
    if resume:
        cached=load_checkpoint(checkpoint,key)
        if cached is not None:return cached
    required=['assembler_preserves_ir','linker_changes_ir','entry_signatures_equal','metadata_equal','call_targets_equal','psos_accepted']
    if not all(diagnosis.get(k) is True for k in required):
        raise ValueError(f'Incomplete structural diagnosis: {original}')
    if json.loads((evidence/'result.json').read_text())!=diagnosis:
        raise ValueError(f'Diagnosis report mismatch: {original}')
    verification=json.loads(verify.read_text())
    data=library.read_bytes();digest=hashlib.sha256(data).hexdigest()
    if data[:4]!=b'MTLB' or digest!=info['sha256'] or digest!=verification['sha256']:
        raise ValueError(f'Library integrity failure: {original}')
    input_count=rejected['changes'];output_count=verification['decoded_fast_instruction_count']
    if not (input_count==diagnosis['input_fast_count']==diagnosis['assembled_fast_count'] and
            output_count==diagnosis['linked_fast_count']==diagnosis['llvm_dis_fast_count'] and
            input_count!=output_count):
        raise ValueError(f'Count evidence mismatch: {original}')
    # Recheck structural assertions from retained typed IR, not boolean fields alone.
    def canonical(t):return '\n'.join(l.rstrip() for l in t.splitlines() if not l.startswith('; ModuleID'))
    before=(library.parent/'fast-0.ll').read_text()
    assembled=(evidence/'assembled.ll').read_text();linked=(evidence/'linked.ll').read_text()
    if canonical(before)!=canonical(assembled) or canonical(assembled)==canonical(linked):
        raise ValueError(f'IR evidence mismatch: {original}')
    for prefix in ['define ','!']:
        if [l for l in assembled.splitlines() if l.startswith(prefix)]!=[l for l in linked.splitlines() if l.startswith(prefix)]:
            raise ValueError(f'Structural drift: {original}')
    for mode in ['control','fast']:
        if 'COMPUTE_PSO_OK\t' not in (library.parent/f'validate-{mode}.log').read_text():
            raise ValueError(f'PSO evidence missing: {original}')
    dest=Path(output)/(original+'.metallib')
    temp=dest.with_suffix('.tmp');temp.write_bytes(data);temp.replace(dest)
    result=dict(original_sha256=original,replacement_sha256=digest,bytes=len(data),
                function=diagnosis['function'],input_fast_count=input_count,linked_fast_count=output_count,
                status='link_optimized_structural_candidate_output_unvalidated',
                simulation_name_warning=bool(re.search(r'particle|simulat|rigid|physics',diagnosis['function'] or '',re.I)))
    save_checkpoint(checkpoint,key,result,[dest])
    return result


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('rebuild_report',type=Path);p.add_argument('diagnosis',type=Path)
    p.add_argument('--out',type=Path,required=True);add_jobs(p);a=p.parse_args(argv)
    jobs=workers(a.jobs)
    rejected={r['original_sha256']:r for r in json.loads(a.rebuild_report.read_text()) if r['status']=='failed'}
    diagnosed=json.loads((a.diagnosis/'report.json').read_text())
    hashes=[r['original_sha256'] for r in diagnosed]
    if len(hashes)!=len(set(hashes)) or len(hashes)>1024 or any(not re.fullmatch('[0-9a-f]{64}',h) for h in hashes):
        p.error('Invalid or oversized diagnosed library set')
    if any(h not in rejected or not rejected[h].get('error','').startswith('Output fast count') for h in hashes):
        p.error('Candidate must originate from a diagnosed count-only rejection')
    identity=dict(stage='link-optimized-candidate-v1',inputs=signature(a.rebuild_report,a.diagnosis/'report.json'),
                  tools=signature(__file__,Path(__file__).with_name('_multicore.py')))
    prepare_output(a.out,a.resume,identity);(a.out/'.checkpoints').mkdir(exist_ok=True)
    manifest=a.out/'manifest.txt'
    if manifest.exists():manifest.unlink()
    print(f'CPU workers={jobs} candidates={len(hashes)}',flush=True)
    tasks=((rejected[r['original_sha256']],r,str(a.diagnosis),str(a.out),a.resume) for r in diagnosed)
    results=list(map_tasks(package_candidate,tasks,jobs))
    write_json(a.out/'candidates.json',results)
    (a.out/'WARNING.txt').write_text('EXPERIMENTAL: linker-optimized 161-library candidate pack.\n'
        'GPU outputs, simulation stability and performance unvalidated. Not a superset of the default 810 pack.\n'
        'Count mismatches are intentionally retained in candidates.json; not silently promoted to strict acceptance.\n')
    temp=a.out/'manifest.tmp'
    temp.write_text(''.join(f"{r['original_sha256']} {r['replacement_sha256']} {r['bytes']}\n" for r in results))
    temp.replace(manifest)
    print(f'Pack ready: {a.out} entries={len(results)} simulation-name warnings={sum(r["simulation_name_warning"] for r in results)}')


if __name__=='__main__':main()
