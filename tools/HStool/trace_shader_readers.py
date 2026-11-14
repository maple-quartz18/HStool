"""Offline ARM64 ADRP+ADD string-reference triage, bounded parallel workers."""
import argparse
import hashlib
import json
import mmap
from pathlib import Path
import struct
import time
from ._multicore import map_tasks, workers


def layout(data):
    if data[:4] != b'\xcf\xfa\xed\xfe':
        raise ValueError('Requires thin little-endian Mach-O64')
    if struct.unpack_from('<I',data,4)[0] != 0x100000c:
        raise ValueError('Requires ARM64')
    offset=32; sections=[]
    for _ in range(struct.unpack_from('<I',data,16)[0]):
        command,size=struct.unpack_from('<II',data,offset)
        if size<8 or offset+size>len(data):raise ValueError('Invalid load command')
        if command==0x19:
            for i in range(struct.unpack_from('<I',data,offset+64)[0]):
                at=offset+72+i*80
                if at+80>offset+size:raise ValueError('Truncated section')
                name=data[at:at+16].split(b'\0')[0].decode()
                address,length,fileoff=struct.unpack_from('<QQI',data,at+32)
                sections.append(dict(name=name,address=address,size=length,offset=fileoff))
        offset+=size
    return sections


def scan(task):
    path,offset,address,start,end,targets=task
    hits=[]
    with open(path,'rb') as stream, mmap.mmap(stream.fileno(),0,access=mmap.ACCESS_READ) as data:
        for i in range(start,end,4):
            ins=struct.unpack_from('<I',data,offset+i)[0]
            if ins&0x9f000000!=0x90000000:continue
            reg=ins&31;imm=((ins>>5)&0x7ffff)<<2 | ((ins>>29)&3)
            if imm&(1<<20):imm-=1<<21
            page=((address+i)&~4095)+(imm<<12)
            if page not in targets:continue
            # Deliberately local syntactic candidates, not full register dataflow.
            for j in range(1,6):
                at=offset+i+4*j
                if at+4>len(data):break
                nxt=struct.unpack_from('<I',data,at)[0]
                if nxt&0xff000000==0x91000000 and ((nxt>>5)&31)==reg:
                    value=page+(((nxt>>10)&4095)<<(12 if nxt&(1<<22) else 0))
                    for target in targets[page]:
                        if value==target['address']:
                            hits.append(dict(adrp=hex(address+i),add=hex(address+i+4*j),target=target))
    return hits


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('binary',type=Path);p.add_argument('--out',type=Path,required=True)
    p.add_argument('--jobs',type=int,default=0)
    p.add_argument('--needle',action='append',help='Additional/replacement UTF-8 literal needles')
    a=p.parse_args(argv)
    if a.out.exists():p.error('Output exists; refusing overwrite')
    started=time.monotonic();data=a.binary.read_bytes();sections=layout(data)
    text=next(s for s in sections if s['name']=='__text')
    strings=[]
    for s in sections:
        if s['name'] not in {'__cstring','__const'}:continue
        raw=data[s['offset']:s['offset']+s['size']]
        for needle in [v.encode() for v in a.needle] if a.needle else [b'paair',b'pareflect']:
            pos=0
            while True:
                pos=raw.find(needle,pos)
                if pos<0:break
                start=raw.rfind(b'\0',0,pos)+1;end=raw.find(b'\0',pos)
                if end<0:end=min(len(raw),pos+128)
                strings.append(dict(address=s['address']+start,match_address=s['address']+pos,
                                    value=raw[start:end].decode('utf8','replace'),section=s['name']))
                pos+=len(needle)
    targets={}
    for s in strings:targets.setdefault(s['address']&~4095,[]).append(s)
    count=workers(a.jobs);chunk=((text['size']+count-1)//count+3)&~3
    tasks=[(str(a.binary),text['offset'],text['address'],start,min(start+chunk,text['size']&~3),targets)
           for start in range(0,text['size']&~3,chunk)]
    hits=[h for batch in map_tasks(scan,tasks,count) for h in batch]
    report=dict(binary=str(a.binary),sha256=hashlib.sha256(data).hexdigest(),workers=count,
                seconds=time.monotonic()-started,sections=sections,strings=strings,references=hits,
                limitation='Exact string starts via ADRP and nearby ADD only; no pointer-table references, complete dataflow, function ownership or loader semantics established.')
    a.out.mkdir(parents=True);(a.out/'references.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(dict(sha256=report['sha256'],workers=count,seconds=report['seconds'],strings=strings,references=hits),indent=2))


if __name__=='__main__':main()
