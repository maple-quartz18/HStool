#!/usr/bin/env python3
"""Read-only structural census of the local type-2 PA AIR entries."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import struct
from .pamt import parse_pamt
from .paz import decode_entry


def inspect(data, path):
    result = dict(path=path, size=len(data), sha256=hashlib.sha256(data).hexdigest())
    if len(data) < 12:
        return dict(result, status='truncated-header')
    kind, tag, count = struct.unpack_from('<III', data)
    result.update(kind=kind, header_word1=tag, header_word2=count,
                  contains_mtlb=b'MTLB' in data, contains_bc=b'BC\xc0\xde' in data)
    if count > (len(data)-16)//8:
        return dict(result, status='invalid-suffix-size')
    offset = len(data)-4-8*(count+1)
    suffix_count = struct.unpack_from('<I', data, offset)[0]
    offsets = list(struct.unpack_from('<' + 'Q'*(count+1), data, offset+4))
    result.update(suffix_offset=offset, suffix_count=suffix_count,
                  suffix_offsets=offsets,
                  observed_pattern=(suffix_count == count+1 and offsets == list(range(0,8*(count+1),8))))
    result['status']='ok'
    return result


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('pamt', type=Path);p.add_argument('inventory',type=Path)
    p.add_argument('--out',type=Path,required=True);args=p.parse_args(argv)
    if args.out.exists():p.error('output exists; choose a new file')
    index=parse_pamt(str(args.pamt))
    if not index.crc_ok() or index.consumed != index.file_size:raise ValueError('PAMT failed CRC/layout')
    entries={e.path:e for e in index.entries};inputs=json.loads(args.inventory.read_text());rows=[]
    for source in inputs:
        data=decode_entry(entries[source['path']])[0]
        row=inspect(data,source['path'])
        if row['sha256'] != source['sha256']:raise ValueError('source differs from inventory')
        rows.append(row)
    groups=defaultdict(list)
    for row in rows:groups[row['sha256']].append(row['path'])
    out=dict(pamt=str(args.pamt), pamt_sha256=hashlib.sha256(args.pamt.read_bytes()).hexdigest(),
             count=len(rows), unique_payloads=len(groups),
             status=dict(Counter(r['status'] for r in rows)),
             kind=dict(Counter(str(r.get('kind')) for r in rows)),
             header_word1=dict(Counter(str(r.get('header_word1')) for r in rows)),
             suffix_pattern_matches=sum(r.get('observed_pattern',False) for r in rows),
             contains_mtlb=sum(r.get('contains_mtlb',False) for r in rows),
             contains_bc=sum(r.get('contains_bc',False) for r in rows),
             repeated_payload_groups=[dict(sha256=h,paths=paths) for h,paths in groups.items() if len(paths)>1],
             limitation='Structural patterns only: field meanings, runtime usage and equivalent hidden encodings are unknown.',
             entries=rows)
    args.out.parent.mkdir(parents=True,exist_ok=True)
    args.out.write_text(json.dumps(out,indent=2)+'\n')
    print(json.dumps({k:v for k,v in out.items() if k not in ('entries','repeated_payload_groups')},indent=2))

if __name__=='__main__':main()
