"""Bounded multicore ARM64 direct BL/B callers; no process attachment."""
import argparse
import hashlib
import json
import mmap
from pathlib import Path
import struct
from .trace_shader_readers import layout
from ._multicore import map_tasks, workers


def scan_calls(task):
    path,section,start,end,targets=task
    rows=[]
    with open(path,'rb') as f,mmap.mmap(f.fileno(),0,access=mmap.ACCESS_READ) as data:
        for i in range(start,end,4):
            ins=struct.unpack_from('<I',data,section['offset']+i)[0]
            if ins&0x7c000000!=0x14000000:continue
            imm=ins&0x3ffffff
            if imm&(1<<25):imm-=1<<26
            pc=section['address']+i;target=pc+imm*4
            if target in targets:rows.append(dict(pc=hex(pc),target=hex(target),kind='BL' if ins&0x80000000 else 'B'))
    return rows


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('binary',type=Path);p.add_argument('--target',type=lambda x:int(x,0),action='append',required=True)
    p.add_argument('--out',type=Path,required=True);p.add_argument('--jobs',type=int,default=0)
    a=p.parse_args(argv)
    if a.out.exists():p.error('Output exists')
    data=a.binary.read_bytes();section=next(s for s in layout(data) if s['name']=='__text');n=workers(a.jobs)
    chunk=((section['size']+n-1)//n+3)&~3
    rows=[r for group in map_tasks(scan_calls,[(str(a.binary),section,i,min(section['size']&~3,i+chunk),set(a.target)) for i in range(0,section['size']&~3,chunk)],n) for r in group]
    a.out.parent.mkdir(parents=True,exist_ok=True)
    a.out.write_text(json.dumps(dict(sha256=hashlib.sha256(data).hexdigest(),workers=n,targets=list(map(hex,a.target)),calls=rows,limitation='Direct B/BL only; indirect calls omitted.'),indent=2)+'\n')
    print(json.dumps(rows,indent=2))


if __name__=='__main__':main()
