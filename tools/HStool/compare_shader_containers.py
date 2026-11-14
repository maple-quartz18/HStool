"""Read-only PA AIR/PA reflection/PASC comparison; candidates are not format claims."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import struct

from ._multicore import add_jobs, map_tasks, workers
from .pamt import parse_pamt
from .paz import decode_entry

EXTENSIONS = {'.paair', '.pareflect', '.padxil', '.pars'}


def prefixed_names(data):
    """Locate printable identifier-shaped u32-prefixed strings, not typed bindings."""
    names = []
    for offset in range(len(data)-4):
        length = struct.unpack_from('<I', data, offset)[0]
        if 3 <= length <= 256 and offset+4+length <= len(data):
            value = data[offset+4:offset+4+length]
            if re.fullmatch(rb'[A-Za-z_][A-Za-z0-9_.$:/\\-]*', value):
                names.append(dict(offset=offset, length=length, value=value.decode('ascii')))
    return names


def dxbc(data):
    if len(data) < 32 or data[:4] != b'DXBC':
        raise ValueError('Missing DXBC header')
    total, count = struct.unpack_from('<II', data, 24)
    if total != len(data) or count > 64 or 32+4*count > total:
        raise ValueError('DXBC length/chunk table invalid')
    chunks = []
    for i in range(count):
        offset = struct.unpack_from('<I', data, 32+4*i)[0]
        if offset < 32+4*count or offset+8 > total:
            raise ValueError('DXBC chunk outside declared data')
        size = struct.unpack_from('<I', data, offset+4)[0]
        if offset+8+size > total:
            raise ValueError('DXBC payload outside declared data')
        fourcc = data[offset:offset+4].decode('ascii', 'replace')
        payload = data[offset+8:offset+8+size]
        row = dict(fourcc=fourcc, offset=offset, bytes=size)
        if fourcc == 'HASH' and size >= 20:
            row['digest16'] = payload[4:20].hex()
        if fourcc == 'DXIL' and size >= 24:
            version, _, magic, dxil_version, bc_offset, bc_size = struct.unpack_from('<6I', payload)
            row.update(stage_kind=version >> 16, shader_model=[(version >> 4) & 15, version & 15],
                       dxil_magic_valid=magic == 0x4c495844, dxil_version=dxil_version,
                       bitcode_offset=bc_offset, bitcode_bytes=bc_size)
        chunks.append(row)
    return dict(container_bytes=total, chunks=chunks)


def analyze_bytes(data, path, include_names=True):
    suffix = Path(path).suffix.lower()
    row = dict(path=path, bytes=len(data), sha256=hashlib.sha256(data).hexdigest(),
               header_hex=data[:64].hex())
    if suffix == '.paair':
        if len(data) < 4:
            raise ValueError('Truncated PA AIR')
        kind = struct.unpack_from('<I', data)[0]
        row['pa_kind'] = kind
        fields = Path(path).stem.split('_')
        if len(fields) == 7:
            row['filename_fields'] = fields
            row['filename_kind_matches_header'] = fields[2] == str(kind)
        offset = data.find(b'MTLB')
        row['mtlb_found'] = offset >= 0
        if offset >= 0:
            if offset < 4 or offset+24 > len(data):
                raise ValueError('MTLB header out of bounds')
            size = struct.unpack_from('<I', data, offset-4)[0]
            if size < 88 or offset+size > len(data) or struct.unpack_from('<Q', data, offset+16)[0] != size:
                raise ValueError('MTLB inner/outer length mismatch')
            row.update(mtlb_offset=offset, mtlb_bytes=size,
                       mtlb_sha256=hashlib.sha256(data[offset:offset+size]).hexdigest(),
                       trailer_bytes=len(data)-offset-size)
            if kind == 5 and offset == 24:
                candidate = list(struct.unpack_from('<3I', data, 8))
                row['candidate_thread_dimensions'] = candidate
                row['candidate_thread_volume'] = candidate[0]*candidate[1]*candidate[2]
    elif suffix == '.pareflect':
        if len(data) < 28:
            raise ValueError('Truncated PA reflection')
        a, b = struct.unpack_from('<II', data)
        declared = struct.unpack_from('<I', data, 24)[0]
        formula = 0 <= b <= 64 and a == 8+16*b and a+4 <= len(data)
        digests = [data[8+16*i:24+16*i] for i in range(b)] if formula else []
        candidates = {name: function(payload).digest() for name, function, payload in [
            ('md5_from_body', hashlib.md5, data[a:] if formula else b''),
            ('md5_after_body_size', hashlib.md5, data[a+4:] if formula else b''),
            ('sha256_prefix_from_body', hashlib.sha256, data[a:] if formula else b''),
        ]}
        names = prefixed_names(data) if include_names else []
        row.update(header_u32=[a, b], candidate_digest16=data[8:24].hex(),
                   u32_at_24=declared, size_from_24_matches=declared == len(data)-24,
                   header_formula_matches=formula, candidate_digest_blocks=[v.hex() for v in digests],
                   size_from_header_matches=formula and struct.unpack_from('<I',data,a)[0] == len(data)-a,
                   digest_matches=[k for k,v in candidates.items() if v[:16] in digests],
                   prefixed_names=names, name_occurrences=dict(Counter(n['value'] for n in names)))
    elif suffix in {'.padxil', '.pars'}:
        if suffix == '.padxil':
            if len(data) < 36 or data[:4] != b'PASC':
                raise ValueError('Missing 36-byte PASC header')
            version, declared, unknown, offset = struct.unpack_from('<4I', data, 4)
            if version != 8 or declared != len(data) or offset != 36:
                raise ValueError('Unsupported PASC version/length/offset')
            row.update(pasc_version=version, declared_bytes=declared, unknown_u32=unknown,
                       payload_offset=offset, digest16=data[20:36].hex())
            row['dxbc'] = dxbc(data[offset:])
            hashes = [c['digest16'] for c in row['dxbc']['chunks'] if 'digest16' in c]
            row['pasc_digest_matches_hash_chunk'] = row['digest16'] in hashes
        else:
            row['dxbc'] = dxbc(data)
    return row


def task(args):
    entry, corpus, include_names = args
    try:
        row = analyze_bytes(decode_entry(entry)[0], entry.path, include_names)
        row['paz_file'] = entry.paz_file
        row['paz_offset'] = entry.offset
        if corpus and 'mtlb_sha256' in row:
            folder = Path(corpus) / row['mtlb_sha256']
            proofs = []
            for path in sorted(folder.glob('native-*.ll')):
                text = path.read_text()
                maxima = sorted(set(map(int, re.findall(r'!\{!"air.max_work_group_size", i32 (\d+)\}', text))))
                stages = re.findall(r'^!air\.(kernel|vertex|fragment|mesh|object) =', text, re.M)
                proof = dict(path=str(path), sha256=hashlib.sha256(text.encode()).hexdigest(),
                             stages=stages, max_work_group_sizes=maxima)
                if stages == ['kernel'] and len(maxima) == 1 and 'candidate_thread_volume' in row:
                    proof['volume_matches'] = maxima[0] == row['candidate_thread_volume']
                proofs.append(proof)
            row['air_metadata'] = proofs
        return row
    except Exception as error:
        return dict(path=entry.path, error=str(error))


def sample(entries, limit):
    groups = defaultdict(list)
    for e in entries:
        suffix = Path(e.path).suffix.lower()
        fields = Path(e.path).stem.split('_')
        key = (suffix, fields[2] if suffix == '.paair' and len(fields) == 7 else 'other')
        groups[key].append(e)
    result = []
    for values in groups.values():
        values.sort(key=lambda e:e.path)
        n = min(limit, len(values))
        result.extend(values[i*(len(values)-1)//max(1,n-1)] for i in range(n))
    return result


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('pamt', type=Path, nargs='+', help='Mac and optional Windows shader indexes')
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--sample', type=int, default=256, help='Deterministic samples per extension/PA filename kind')
    p.add_argument('--air-corpus', type=Path, help='Existing decoded per-MTLB-SHA native-*.ll corpus')
    p.add_argument('--all-reflection-headers', action='store_true', help='Check every reflection header; collect names only for the deterministic sample')
    add_jobs(p)
    args = p.parse_args(argv)
    if not 1 <= args.sample <= 4096:
        p.error('--sample must be 1..4096')
    if args.resume:
        p.error('Comparison does not support resume; choose a new output directory')
    if args.out.exists():
        p.error('Output exists; refusing overwrite')
    entries, identities = [], []
    for path in args.pamt:
        index = parse_pamt(path)
        if not index.crc_ok() or index.consumed != index.file_size:
            raise ValueError(f'PAMT CRC/layout failed: {path}')
        identities.append(dict(path=str(path.resolve()), sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
        entries.extend(e for e in index.entries if Path(e.path).suffix.lower() in EXTENSIONS)
    selected = sample(entries, args.sample)
    name_samples = {(e.paz_file,e.offset) for e in selected}
    if args.all_reflection_headers:
        selected.extend(e for e in entries if e.path.endswith('.pareflect') and (e.paz_file,e.offset) not in name_samples)
    rows = list(map_tasks(task, [(e,str(args.air_corpus) if args.air_corpus else None,(e.paz_file,e.offset) in name_samples) for e in selected], workers(args.jobs)))
    counts = Counter(Path(e.path).suffix.lower() for e in entries)
    air_fields = [Path(e.path).stem.split('_') for e in entries if e.path.endswith('.paair')]
    reflection_keys = {tuple(Path(e.path).stem.split('_')) for e in entries if e.path.endswith('.pareflect')}
    hypotheses = {str(column): sum((a[0],a[column],a[5],a[6],a[4]) in reflection_keys for a in air_fields if len(a)==7) for column in (1,3)}
    summary = dict(indexes=identities, inventory_counts=dict(counts), sampled=len(rows),
        all_reflection_headers=args.all_reflection_headers,
        sampled_counts=dict(Counter(Path(r['path']).suffix for r in rows)), errors=sum('error' in r for r in rows),
        sampled_paair_kind_matches=sum(r.get('filename_kind_matches_header',False) for r in rows),
        sampled_reflection_size_matches=sum(r.get('size_from_24_matches',False) for r in rows),
        reflection_header_formula_matches=sum(r.get('header_formula_matches',False) for r in rows),
        reflection_body_size_matches=sum(r.get('size_from_header_matches',False) for r in rows),
        reflection_header_histogram=dict(Counter(str(r['header_u32']) for r in rows if 'header_u32' in r)),
        thread_volume_matches=sum(m.get('volume_matches',False) for r in rows for m in r.get('air_metadata',[])),
        thread_volume_mismatches=sum(m.get('volume_matches') is False for r in rows for m in r.get('air_metadata',[])),
        filename_join_hypotheses=hypotheses,
        limitation='Header/name patterns and AIR metadata are observed; axis semantics, resource record grammar and cross-platform equivalence remain unproven. No Windows corpus means no real cross-platform pair validation.')
    args.out.mkdir(parents=True)
    (args.out/'report.json').write_text(json.dumps(dict(summary=summary,entries=rows),indent=2)+'\n')
    print(json.dumps(summary,indent=2))
    return 1 if summary['errors'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
