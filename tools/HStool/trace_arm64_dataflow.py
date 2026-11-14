"""Conservative local ARM64 address propagation; candidates, not parser proofs."""
import argparse
import hashlib
import json
import mmap
from pathlib import Path
import struct
from ._multicore import map_tasks, workers
from .trace_shader_readers import layout


def signed(value,bits):
    return value-(1<<bits) if value&(1<<(bits-1)) else value


def trace(words, address, targets, pointer_map=None):
    regs={};hits=[];pointer_map=pointer_map or {}
    def record(pc,kind,slot,dst):
        if slot in targets:
            hits.append(dict(pc=hex(pc),kind=kind,slot=hex(slot),destination=dst,
                             origin=regs.get(base,(None,None))[1] if base in regs else None))
    for i,ins in enumerate(words):
        pc=address+4*i;rd=ins&31;base=(ins>>5)&31
        if ins&0x9f000000==0x90000000: # ADRP
            imm=signed(((ins>>5)&0x7ffff)<<2|((ins>>29)&3),21)
            regs[rd]=((pc&~4095)+(imm<<12),hex(pc));continue
        if ins&0x9f000000==0x10000000: # ADR
            imm=signed(((ins>>5)&0x7ffff)<<2|((ins>>29)&3),21)
            regs[rd]=(pc+imm,hex(pc));continue
        if ins&0xff000000==0x91000000: # ADD X immediate, no flags
            value=regs.get(base)
            regs.pop(rd,None)
            if value and rd!=31:
                regs[rd]=(value[0]+(((ins>>10)&4095)<<(12 if ins&(1<<22) else 0)),value[1])
            continue
        if ins&0xffe0ffe0==0xaa0003e0: # MOV Xd,Xm (ORR with XZR)
            value=regs.get((ins>>16)&31);regs.pop(rd,None)
            if value:regs[rd]=value
            continue
        if ins&0xffc00000==0xf9400000: # LDR X unsigned immediate
            value=regs.get(base);regs.pop(rd,None)
            if value:
                slot=value[0]+((ins>>10)&4095)*8
                record(pc,'LDR',slot,rd)
                if slot in pointer_map:regs[rd]=(pointer_map[slot],value[1])
            continue
        if ins&0xffc00000==0xa9400000: # LDP Xt1,Xt2 signed offset (no writeback)
            value=regs.get(base);rt2=(ins>>10)&31;regs.pop(rd,None);regs.pop(rt2,None)
            if value:
                slot=value[0]+signed((ins>>15)&127,7)*8
                for dst,at in [(rd,slot),(rt2,slot+8)]:
                    record(pc,'LDP',at,dst)
                    if at in pointer_map:regs[dst]=(pointer_map[at],value[1])
            continue
        if ins&0xfc000000==0x94000000 or ins&0xfffffc1f==0xd63f0000:
            # AAPCS: no caller-saved address fact survives a call.
            regs={r:v for r,v in regs.items() if 19<=r<=29};continue
        if ins&0x7c000000==0x14000000 or ins&0xff000010==0x54000000 or ins&0x7e000000 in [0x34000000,0x36000000] or ins&0xfffffc1f in [0xd65f0000,0xd61f0000]:
            regs.clear();continue
        # Only recognized no-write stores/NOP keep facts. Every other unknown
        # instruction clears all facts rather than risking stale register data.
        if ins==0xd503201f or ins&0xffc00000 in [0xf9000000,0xb9000000,0x39000000,0xa9000000]:continue
        regs.clear()
    return hits


def worker(task):
    path,section,start,end,targets,pointers=task
    begin=max(0,start-256)
    with open(path,'rb') as f,mmap.mmap(f.fileno(),0,access=mmap.ACCESS_READ) as data:
        words=struct.unpack_from('<'+'I'*((end-begin)//4),data,section['offset']+begin)
        rows=trace(words,section['address']+begin,targets,pointers)
    return [r for r in rows if int(r['pc'],16)>=section['address']+start]


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('binary',type=Path);p.add_argument('--target',type=lambda v:int(v,0),action='append',required=True)
    p.add_argument('--out',type=Path,required=True);p.add_argument('--jobs',type=int,default=0)
    a=p.parse_args(argv)
    if a.out.exists():p.error('Output exists')
    data=a.binary.read_bytes();sections=layout(data);text=next(s for s in sections if s['name']=='__text')
    pointers={}
    # Raw mapped pointers only. Encoded chained fixups remain unknown, not guessed.
    ranges=[(s['address'],s['address']+s['size']) for s in sections]
    for s in sections:
        if s['name'] not in {'__got','__const','__data','__auth_got','__auth_ptr'} or s['offset']+s['size']>len(data):continue
        for i in range(0,s['size']-7,8):
            value=struct.unpack_from('<Q',data,s['offset']+i)[0]
            if any(lo<=value<hi for lo,hi in ranges):pointers[s['address']+i]=value
    n=workers(a.jobs);chunk=((text['size']+n-1)//n+3)&~3
    rows=[r for group in map_tasks(worker,[(str(a.binary),text,start,min(start+chunk,text['size']&~3),set(a.target),pointers) for start in range(0,text['size']&~3,chunk)],n) for r in group]
    report=dict(sha256=hashlib.sha256(data).hexdigest(),workers=n,targets=list(map(hex,a.target)),raw_pointer_slots=len(pointers),references=rows,
                limitation='Local conservative ADR/ADRP ADD MOV LDR LDP propagation, branches/unknowns kill facts; no CFG merges, writeback/register-index addressing or chained fixup decoding. No parser semantics established.')
    a.out.parent.mkdir(parents=True,exist_ok=True);a.out.write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report,indent=2))


if __name__=='__main__':main()
