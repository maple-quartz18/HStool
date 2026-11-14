#!/usr/bin/env python3
"""Offline guarded output-color multiplication candidates; never changes deployment.

Only reviewed pass families, scalar fmul values used exclusively to construct a
texture-write color. No coordinate, reduction, exposure or resource type rewrite.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
from ._multicore import add_jobs, workers, map_tasks, signature, prepare_output, load_checkpoint, save_checkpoint

FAMILIES={'BloomExtractCS','BloomAndLumaExtractCS','ApplyToneMappingCS'}
SSA=r'%[-\w.$]+'
MUL=re.compile(r'^  ('+SSA+r') = fmul ((?:(?:fast|reassoc|nnan|ninf|nsz|arcp|contract|afn) )*)float ('+SSA+r'|[-+\w.]+), ('+SSA+r'|[-+\w.]+)$')
INSERT=re.compile(r'^  ('+SSA+r') = insertelement <4 x float> ('+SSA+r'|undef|poison), float ('+SSA+r'|[-+\w.]+), i\d+ [0-3]$')


def rewrite(text):
    name=re.search(r'^source_filename = "([^"]+)"',text,re.M)
    if not name or name[1] not in FAMILIES:raise ValueError('Unreviewed pass family')
    if text.count('define ')!=1 or '!air.kernel =' not in text:raise ValueError('Only single compute module')
    lines=text.splitlines();defs={};uses={}
    for i,line in enumerate(lines):
        m=re.match(r'^  ('+SSA+r') = ',line)
        if m:defs[m[1]]=(i,line)
        rhs=line.split(' = ',1)[-1]
        if line.startswith('  '):
            for token in re.findall(SSA,rhs):uses.setdefault(token,set()).add(i)
    color_nodes=set();scalars=set()
    def walk(v):
        if v in color_nodes:return
        if v not in defs:raise ValueError('Unknown output color constructor')
        i,line=defs[v];m=INSERT.fullmatch(line)
        if not m:raise ValueError('Output color is not a plain float4 constructor')
        color_nodes.add(v)
        if m[2].startswith('%'):walk(m[2])
        if m[3].startswith('%'):scalars.add(m[3])
    write_indices=set()
    for index,line in enumerate(lines):
        if 'call void @air.write_texture_2d.v4f32(' in line:
            m=re.search(r'<4 x float> ('+SSA+r'), i32',line)
            if not m:raise ValueError('Unrecognized write ABI')
            walk(m[1]);write_indices.add(index)
    if not color_nodes:raise ValueError('No explicit float4 color sink')
    allowed={defs[v][0] for v in color_nodes};edits=[]
    if any(not uses.get(v,set())<=allowed|write_indices for v in color_nodes):
        raise ValueError('Output color also feeds non-color work')
    for v in sorted(scalars):
        if v not in defs:continue
        i,line=defs[v];m=MUL.fullmatch(line)
        if m and uses.get(v,set())<=allowed:edits.append((i,m))
    if not edits:raise ValueError('No exclusive terminal color multiplications')
    for k,(i,m) in enumerate(edits):
        v,flags,a,b=m.groups();s=f'%cd_half{k}_'
        # FP32 result and runtime error/range checks are deliberately retained.
        # This is a correctness-oriented candidate, NOT an assumed speedup.
        lines[i]='\n'.join([
            f'  {s}ref = fmul {flags}float {a}, {b}',
            f'  {s}a = fptrunc float {a} to half',f'  {s}b = fptrunc float {b} to half',
            f'  {s}r = fmul half {s}a, {s}b',f'  {s}out = fpext half {s}r to float',
            f'  {s}delta = fsub float {s}out, {s}ref',
            f'  {s}refpos = fcmp oge float {s}ref, 0.000000e+00',
            f'  {s}negref = fneg float {s}ref',
            f'  {s}absref = select i1 {s}refpos, float {s}ref, float {s}negref',
            f'  {s}tol = fmul float {s}absref, 0x3F60624DE0000000', # float32 0.002
            f'  {s}negtol = fneg float {s}tol',
            f'  {s}lo = fcmp oge float {s}delta, {s}negtol',
            f'  {s}hi = fcmp ole float {s}delta, {s}tol',
            f'  {s}errorok = and i1 {s}lo, {s}hi',
            f'  {s}normal = fcmp oge float {s}absref, 0x3F10000000000000', # 2^-14
            f'  {s}bounded = fcmp ole float {s}absref, 6.550400e+04',
            f'  {s}rangeok = and i1 {s}normal, {s}bounded',
            f'  {s}ok = and i1 {s}errorok, {s}rangeok',
            f'  {v} = select i1 {s}ok, float {s}out, float {s}ref'])
    result='\n'.join(lines)+'\n'
    # Strong invariant: deleting only the edited lines leaves the module byte-for-byte equal.
    original_other=[l for i,l in enumerate(text.splitlines()) if i not in {x[0] for x in edits}]
    rewritten_other=[l for i,l in enumerate(lines) if i not in {x[0] for x in edits}]
    if original_other!=rewritten_other:raise ValueError('Non-color instructions changed')
    return result,dict(family=name[1],changed=len(edits),values=[m[1] for _,m in edits])


def build(task):
    source,out,validator,resume=task;source=Path(source);root=Path(out)/source.parent.name
    root.mkdir(exist_ok=True);key=signature(source,Path(__file__),Path(validator))
    cp=root/'checkpoint.json'
    if resume:
        cached=load_checkpoint(cp,key)
        if cached is not None:return cached
    row=dict(original_sha256=source.parent.name,input=str(source),status='failed')
    try:
        text=source.read_text();new,stats=rewrite(text);row.update(stats)
        row['input_sha256']=hashlib.sha256(source.read_bytes()).hexdigest()
        ll=root/'candidate.ll';ll.write_text(new)
        def run(cmd,label):
            r=subprocess.run(cmd,capture_output=True,text=True,timeout=45)
            (root/(label+'.log')).write_text(r.stdout+r.stderr)
            if r.returncode:raise RuntimeError(label+': '+r.stderr[:1000])
            return r.stdout
        air=root/'candidate.air';lib=root/'candidate.metallib';decoded=root/'redecoded.ll'
        run(['xcrun','metal','-target','air64-apple-macosx15.0.0','-x','ir','-c',str(ll),'-o',str(air)],'assemble')
        run(['xcrun','metallib',str(air),'-o',str(lib)],'link')
        validation=run([validator,str(lib)],'validate')
        if 'COMPUTE_PSO_OK\t'+row['family'] not in validation:raise ValueError('Expected compute PSO missing')
        run(['xcrun','metal','-target','air64-apple-macosx15.0.0','-x','ir','-S','-emit-llvm',str(air),'-o',str(decoded)],'decode')
        row['half_muls']=len(re.findall(r'\bfmul (?:[a-z]+ )*half ',decoded.read_text()))
        if row['half_muls']<row['changed']:raise ValueError('Half arithmetic missing after compilation')
        row.update(status='candidate',path=str(lib),replacement_sha256=hashlib.sha256(lib.read_bytes()).hexdigest(),bytes=lib.stat().st_size)
        save_checkpoint(cp,key,row,[ll,air,lib,decoded])
    except Exception as e:row['error']=str(e)
    return row


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--source',type=Path,default=Path('build/cd-all-air-rebuild-20261110'))
    p.add_argument('--out',required=True,type=Path);p.add_argument('--validator',type=Path,default=Path('build/cd-air-rebuild/validate-library'));add_jobs(p)
    a=p.parse_args(argv);inputs=[]
    for source in sorted(a.source.glob('*/native-0.ll')):
        with source.open() as f:f.readline();name=f.readline().strip()
        if any(name==f'source_filename = "{s}"' for s in FAMILIES):
            if len(list(source.parent.glob('native-*.ll')))==1:inputs.append(source)
    identity=dict(stage='guarded-terminal-color-fp16',inputs=signature(*inputs),tools=signature(Path(__file__),a.validator))
    prepare_output(a.out,a.resume,identity)
    rows=list(map_tasks(build,[(str(s),str(a.out),str(a.validator),a.resume) for s in inputs],workers(a.jobs)))
    (a.out/'report.json').write_text(json.dumps(dict(libraries=rows,
        limitation='OFFLINE CANDIDATES ONLY: PSO validated, no dispatch/output/performance/game validation. FP32 fallback retained; may be slower.'),indent=2)+'\n')
    pack=a.out/'candidate-pack';pack.mkdir(exist_ok=True);manifest=[]
    for r in rows:
        if r['status']!='candidate':continue
        target=pack/(r['original_sha256']+'.metallib')
        payload=Path(r['path']).read_bytes()
        if hashlib.sha256(payload).hexdigest()!=r['replacement_sha256'] or len(payload)!=r['bytes']:
            raise ValueError('Candidate changed after validation; refusing package')
        target.write_bytes(payload)
        manifest.append(f"{r['original_sha256']} {r['replacement_sha256']} {r['bytes']}")
    (pack/'manifest.txt').write_text('\n'.join(manifest)+'\n')
    print(json.dumps(dict(scanned=len(inputs),candidates=len(manifest),failed=len(rows)-len(manifest),changed=sum(r.get('changed',0) for r in rows if r['status']=='candidate'),pack=str(pack)),indent=2))


if __name__=='__main__':main()
