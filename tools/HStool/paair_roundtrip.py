"""All-type PA AIR no-edit envelope audit; opaque tails are NOT semantic parsing."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import struct
from ._multicore import map_tasks, workers
from .pamt import parse_pamt
from .paz import decode_entry, require_entry_dependencies
from .paair_root import parse as parse_root

# Sequential read widths observed in 0x103e7d75c, including initial u32.
# Values remain raw bits: no invented enum/flag meanings or float conversions.
HEADER_WIDTHS={0:(4,4,4,4,4,1),1:(4,)*13+(1,4),
               2:(4,)*7+(1,),3:(4,4,1)+(4,)*6,4:(4,),
                5:(4,)*5,6:(4,),7:(4,)*9,8:(4,)*6}


def validate_library(data):
    if len(data)<88 or data[:4]!=b'MTLB' or struct.unpack_from('<Q',data,16)[0]!=len(data):
        raise ValueError('Invalid MTLB header/declared length')


def audit(data,path):
    source_hash=hashlib.sha256(data).hexdigest()
    if Path(path).suffix!='.paair':raise ValueError('Not a PA AIR path')
    if '_' not in Path(path).stem:
        record=parse_root(data);rebuilt=record.reconstruct()
        return dict(path=path,kind=2,category='root-binding',depth='complete-observed-grammar',
                    bytes=len(data),sha256=source_hash,rebuilt_sha256=hashlib.sha256(rebuilt).hexdigest(),
                    byte_exact=rebuilt==data,opaque_bytes=0,libraries=0)
    if len(data)<4:raise ValueError('Truncated type')
    kind=struct.unpack_from('<I',data)[0]
    if kind not in HEADER_WIDTHS:raise ValueError('Unknown stage type')
    fields=[];position=0
    for width in HEADER_WIDTHS[kind]:
        if position+width>len(data):raise ValueError('Truncated header')
        fields.append(int.from_bytes(data[position:position+width],'little'));position+=width
    if position+4>len(data):raise ValueError('Missing library length')
    length=struct.unpack_from('<I',data,position)[0];position+=4
    if length>len(data)-position:raise ValueError('Library length out of bounds')
    library=data[position:position+length];validate_library(library)
    tail=data[position+length:]
    rebuilt=b''.join(v.to_bytes(w,'little') for v,w in zip(fields,HEADER_WIDTHS[kind]))
    rebuilt+=struct.pack('<I',length)+library+tail
    return dict(path=path,kind=kind,category='shader-stage',depth='header-and-primary-library-envelope-only',
                header_fields=fields,header_widths=HEADER_WIDTHS[kind],mtlb_offset=position,
                libraries=1,library_sha256=hashlib.sha256(library).hexdigest(),bytes=len(data),
                sha256=source_hash,rebuilt_sha256=hashlib.sha256(rebuilt).hexdigest(),
                byte_exact=rebuilt==data,opaque_bytes=len(tail),
                limitation='Primary MTLB copied intact; tail preserved opaque, not interpreted. Additional libraries/MTLB internals and game acceptance not validated.')


def worker(entries):
    rows=[]
    for entry in entries:
        try:
            data=decode_entry(entry)[0]
            if len(data)!=entry.orig_size:raise ValueError('Decoded size mismatch')
            rows.append(audit(data,entry.path))
        except Exception as error:rows.append(dict(path=entry.path,error=str(error)))
    return rows


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('pamt',type=Path);p.add_argument('--out',type=Path,required=True)
    p.add_argument('--jobs',type=int,default=0);a=p.parse_args(argv)
    if a.out.exists():p.error('Output exists')
    idx=parse_pamt(a.pamt)
    if not idx.crc_ok() or idx.consumed!=idx.file_size:raise ValueError('PAMT CRC/layout failed')
    entries=sorted((e for e in idx.entries if e.path.endswith('.paair')),key=lambda e:e.path)
    require_entry_dependencies(entries)
    rows=[r for batch in map_tasks(worker,[entries[i:i+64] for i in range(0,len(entries),64)],workers(a.jobs)) for r in batch]
    kinds={}
    for kind in range(9):
        matches=[r for r in rows if r.get('kind')==kind]
        kinds[str(kind)]=dict(records=len(matches),byte_exact=sum(r['byte_exact'] for r in matches),
            complete_grammar=sum(r['depth']=='complete-observed-grammar' for r in matches),
            envelope_only=sum(r['depth']!='complete-observed-grammar' for r in matches),
            opaque_bytes=sum(r['opaque_bytes'] for r in matches))
    summary=dict(pamt_sha256=hashlib.sha256(a.pamt.read_bytes()).hexdigest(),records=len(rows),
        byte_exact=sum(r.get('byte_exact',False) for r in rows),errors=sum('error'in r for r in rows),
        by_kind=kinds,limitation='No-edit envelope equality is not a full semantic roundtrip, edited container acceptance, or all-installed-pack coverage.')
    a.out.mkdir(parents=True)
    (a.out/'report.json').write_text(json.dumps(dict(summary=summary,records=rows),indent=2)+'\n')
    print(json.dumps(summary,indent=2));return int(bool(summary['errors']))


if __name__=='__main__':raise SystemExit(main())
