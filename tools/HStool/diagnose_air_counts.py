#!/usr/bin/env python3
"""Read-only diagnosis of rejected count mismatches; never promotes runtime entries."""
import argparse
from collections import Counter
import difflib
import json
from pathlib import Path
import re
import subprocess
from ._multicore import add_jobs, workers, map_tasks, write_json

FAST=re.compile(r'^\s*%[\w.]+ = (?:(?:tail|musttail|notail) )?(fadd|fsub|fmul|fdiv|frem|fneg|fcmp|call|phi|select) fast\b',re.M)

def canonical(text):
    return '\n'.join(l.rstrip() for l in text.splitlines() if not l.startswith('; ModuleID'))

def diagnose(task):
    row,source,out=task
    root=Path(source)/row['original_sha256'];dest=Path(out)/row['original_sha256'];dest.mkdir()
    verification=json.loads((root/'verify/report.json').read_text())
    files=[root/'fast-0.air',Path(verification['modules'][0]['bitcode'])]
    texts=[]
    for label,path in zip(['assembled','linked'],files):
        target=dest/(label+'.ll')
        run=subprocess.run(['xcrun','metal','-target','air64-apple-macosx15.0.0','-x','ir','-S','-emit-llvm',str(path),'-o',str(target)],capture_output=True,text=True,timeout=30)
        (dest/(label+'.log')).write_text(run.stdout+run.stderr)
        if run.returncode:raise RuntimeError((label,row['original_sha256'],run.stderr))
        texts.append(target.read_text())
    before=(root/'fast-0.ll').read_text();assembled,linked=texts
    def definitions(t):return [l for l in t.splitlines() if l.startswith('define ')]
    def metadata(t):return [l for l in t.splitlines() if l.startswith('!')]
    def calls(t):return Counter(re.findall(r'\bcall\b[^\n]*?@([^\s(]+)',t))
    delta=Counter(FAST.findall(linked));delta.subtract(Counter(FAST.findall(before)))
    match=re.search(r'source_filename = "([^"]+)"',before)
    result=dict(original_sha256=row['original_sha256'],function=match[1] if match else None,
        recorded_error=row['error'],input_fast_count=len(FAST.findall(before)),
        assembled_fast_count=len(FAST.findall(assembled)),linked_fast_count=len(FAST.findall(linked)),
        llvm_dis_fast_count=verification['decoded_fast_instruction_count'],
        assembler_preserves_ir=canonical(before)==canonical(assembled),
        linker_changes_ir=canonical(assembled)!=canonical(linked),
        entry_signatures_equal=definitions(assembled)==definitions(linked),
        metadata_equal=metadata(assembled)==metadata(linked),
        call_targets_equal=calls(assembled)==calls(linked),opcode_delta={k:v for k,v in delta.items() if v},
        psos_accepted=len(row['versions'])==2,
        limitation='Structural comparison is not semantic equivalence or GPU output proof; no promotion.')
    (dest/'link.diff').write_text('\n'.join(difflib.unified_diff(assembled.splitlines(),linked.splitlines(),fromfile='assembled',tofile='linked',n=3))+'\n')
    write_json(dest/'result.json',result)
    return result

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('source',type=Path);p.add_argument('--out',type=Path,required=True);add_jobs(p);a=p.parse_args(argv)
    a.out.mkdir(parents=True,exist_ok=False)
    rows=[r for r in json.loads((a.source/'report.json').read_text()) if r['status']=='failed']
    if any(not r.get('error','').startswith('Output fast count') or len(r['modules'])!=1 for r in rows):raise RuntimeError('Unexpected failure class')
    results=list(map_tasks(diagnose,((r,str(a.source),str(a.out)) for r in rows),workers(a.jobs)))
    summary=dict(libraries=len(results),**{k:sum(bool(r[k]) for r in results) for k in ['assembler_preserves_ir','linker_changes_ir','entry_signatures_equal','metadata_equal','call_targets_equal','psos_accepted']},
        apple_and_llvm_counts_agree=sum(r['linked_fast_count']==r['llvm_dis_fast_count'] for r in results))
    write_json(a.out/'report.json',results);write_json(a.out/'summary.json',summary);print(json.dumps(summary,indent=2))

if __name__=='__main__':main()
