"""Named .paair root-binding records, not hashed shader-stage containers.

Read grammar traced in game SHA f3071a2767c820c57034e7cca0417bfccdad0407306685d6f556c975ef53bce3:
root loader 0x103e7dc0c -> arrays 0x103e7d168/0x103e7d488/0x103e7d678.
Numeric fields remain raw where their enum/units have not been proven.
No editing/writing CLI. reconstruct() only supports an unchanged parsed record.
"""
import argparse
from collections import Counter
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import struct
from ._multicore import map_tasks, workers
from .pamt import parse_pamt
from .paz import decode_entry

LIMIT=16*1024*1024


@dataclass(frozen=True)
class Parameter:
    kind: int
    visibility_raw: int
    words: tuple
    ranges: tuple = ()


@dataclass(frozen=True)
class RootRecord:
    header_words: tuple
    parameters: tuple
    sampler_words: tuple
    offsets: tuple
    source_sha256: str

    def reconstruct(self):
        parts=[struct.pack('<2I',*self.header_words),struct.pack('<I',len(self.parameters))]
        for p in self.parameters:
            parts.append(struct.pack('<2I',p.kind,p.visibility_raw))
            if p.kind==0:
                parts.append(struct.pack('<I',len(p.ranges)))
                parts.extend(struct.pack('<6I',*r) for r in p.ranges)
            else:parts.append(struct.pack('<3I',*p.words))
        parts.append(struct.pack('<I',len(self.sampler_words)))
        parts.extend(struct.pack('<13I',*s) for s in self.sampler_words)
        parts.append(struct.pack('<I',len(self.offsets)))
        parts.extend(struct.pack('<Q',x) for x in self.offsets)
        data=b''.join(parts)
        if hashlib.sha256(data).hexdigest()!=self.source_sha256:
            raise ValueError('Only unchanged parsed records may be reconstructed')
        return data


def parse(data):
    if not 20<=len(data)<=LIMIT:raise ValueError('Invalid record size')
    position=0
    def read(fmt):
        nonlocal position
        size=struct.calcsize(fmt)
        if position+size>len(data):raise ValueError(f'Truncated record at {position:#x}')
        value=struct.unpack_from(fmt,data,position);position+=size;return value
    def count(minimum):
        n=read('<I')[0]
        if n>65536 or n>(len(data)-position)//minimum:raise ValueError('Count exceeds remaining bytes or limit')
        return n
    header=read('<2I')
    if header[0]!=2:raise ValueError('Unsupported named root record header')
    parameters=[]
    for _ in range(count(12)):
        kind,vis=read('<2I')
        if kind==0:
            ranges=tuple(read('<6I') for _ in range(count(24)))
            parameters.append(Parameter(kind,vis,(),ranges))
        elif kind in {1,2,3,4}:
            parameters.append(Parameter(kind,vis,read('<3I')))
        else:raise ValueError(f'Unknown parameter kind {kind}')
    samplers=tuple(read('<13I') for _ in range(count(52)))
    offsets=tuple(read('<Q')[0] for _ in range(count(8)))
    if position!=len(data):raise ValueError('Unparsed trailing bytes')
    return RootRecord(header,tuple(parameters),samplers,offsets,hashlib.sha256(data).hexdigest())


def inspect_bytes(data):
    record=parse(data);rebuilt=record.reconstruct()
    return dict(sha256=record.source_sha256,bytes=len(data),header_words=record.header_words,
        parameters=len(record.parameters),parameter_kinds=dict(Counter(str(x.kind) for x in record.parameters)),
        ranges=sum(len(x.ranges) for x in record.parameters),samplers=len(record.sampler_words),
        offsets=len(record.offsets),offsets_sequential_8=record.offsets==tuple(range(0,8*len(record.offsets),8)),
        offsets_equal_parameters_plus_one=len(record.offsets)==len(record.parameters)+1,
        reconstructed_sha256=hashlib.sha256(rebuilt).hexdigest(),byte_exact=rebuilt==data,
        limitation='Root binding layout observed; raw enums/flags/record meanings are not all identified. Byte-exact no-edit reconstruction is not edited-game acceptance.')


def archive_worker(entry):
    try:
        data=decode_entry(entry)[0]
        if len(data)!=entry.orig_size:raise ValueError('Entry size mismatch')
        return dict(path=entry.path,**inspect_bytes(data))
    except Exception as error:return dict(path=entry.path,error=str(error))


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('input',type=Path,help='Named root .paair or PAMT index')
    p.add_argument('--out',type=Path,help='New JSON report only; never reconstructed assets')
    p.add_argument('--jobs',type=int,default=0)
    a=p.parse_args(argv)
    if a.out and a.out.exists():p.error('Report exists; refusing overwrite')
    if a.input.suffix=='.pamt':
        idx=parse_pamt(a.input)
        if not idx.crc_ok() or idx.consumed!=idx.file_size:raise ValueError('PAMT CRC/layout failed')
        # Exact observed named-file class only; do not confuse hashed stage type2.
        entries=[e for e in idx.entries if e.path.endswith('.paair') and '_' not in Path(e.path).stem]
        rows=list(map_tasks(archive_worker,entries,workers(a.jobs)))
    else:
        if a.input.stat().st_size>LIMIT:raise ValueError('Input exceeds size limit')
        rows=[dict(path=str(a.input),**inspect_bytes(a.input.read_bytes()))]
    summary=dict(records=len(rows),parsed=sum('error' not in r for r in rows),
                 byte_exact=sum(r.get('byte_exact',False) for r in rows),
                 unique_payloads=len({r['sha256'] for r in rows if 'sha256'in r}),
                 errors=sum('error'in r for r in rows))
    if a.out:
        a.out.parent.mkdir(parents=True,exist_ok=True)
        with a.out.open('x') as stream:json.dump(dict(summary=summary,records=rows),stream,indent=2)
    print(json.dumps(summary,indent=2))
    return int(bool(summary['errors']))


if __name__=='__main__':raise SystemExit(main())
