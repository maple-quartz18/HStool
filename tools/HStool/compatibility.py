"""Read-only build identity and archive compatibility report; no version guessing."""
import concurrent.futures
import hashlib
import json
from pathlib import Path
import plistlib
import re
import time
from .pamt import discover_pamt_files, parse_pamt
from .pathc import parse_pathc, dds_shape
from .papgt import parse_papgt


def digest(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(8*1024*1024),b''):h.update(block)
    return h.hexdigest()


def check_index(path):
    p=Path(path);before=p.stat();problems=[]
    try:
        index=parse_pamt(p,resolve_paths=False)
        if not index.crc_ok():problems.append('header CRC mismatch')
        if index.consumed!=index.file_size:problems.append('layout not closed')
        if index.file_count!=len(index.entries):problems.append('entry count mismatch')
        missing=[n for n in index.paz_ids if not (p.parent/f'{n}.paz').is_file()]
        if missing:problems.append(f'missing PAZ: {missing}')
        row={'group':p.parent.name,'index':p.name,'sha256':digest(p),'header_crc':index.header_crc,'entries':index.file_count,'paz_count':index.paz_count,'compact':index.compact,'consumed':index.consumed,'file_bytes':index.file_size,'issues':problems}
    except Exception as error:
        row={'group':p.parent.name,'index':p.name,'issues':[str(error)]}
    after=p.stat()
    if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):row['issues'].append('input changed during audit')
    return row


def audit(root,jobs=8):
    root=Path(root).resolve()
    if not 1<=jobs<=32:raise ValueError('--jobs must be1..32')
    paths=discover_pamt_files(root)
    if not paths:raise ValueError('No PAMT indexes found')
    with concurrent.futures.ProcessPoolExecutor(max_workers=jobs) as pool:
        indexes=list(pool.map(check_index,paths))
    issues=[f"{r['group']}/{r['index']}: {v}" for r in indexes for v in r['issues']]
    metadata={}
    try:
        p=root/'meta/0.pathc';table=parse_pathc(p)
        if not table.layout_closed() or not table.strictly_ascending():issues.append('pathc layout/order failed')
        if len(set(table.checksums))!=len(table.entries):issues.append('pathc duplicate checksums')
        if any(dds_shape(header) is None for header in table.headers):issues.append('pathc invalid DDS header')
        if len(table.names)!=len(table.collisions):issues.append('pathc collision/name count mismatch')
        metadata['pathc']={'sha256':digest(p),'entries':len(table.entries),'headers':len(table.headers),'collisions':len(table.collisions)}
    except Exception as error:issues.append(f'pathc: {error}')
    try:
        p=root/'meta/0.papgt';table=parse_papgt(p)
        if table.serialize()!=p.read_bytes():issues.append('papgt no-edit reconstruction differs')
        expected={r['group']:r for r in indexes if r['index']=='0.pamt' and 'header_crc' in r}
        absent=[];matched=0
        for group in table.groups:
            if group.name not in expected:absent.append(group.name);continue
            if expected[group.name]['header_crc']!=group.pamt_crc:issues.append(f'papgt CRC mismatch: {group.name}')
            else:matched+=1
        metadata['papgt']={'sha256':digest(p),'layout':table.layout,'groups':len(table.groups),'matched_index_CRCs':matched,'missing_groups':absent,'authenticated':table.authenticated,'writable':table.writable}
    except Exception as error:issues.append(f'papgt: {error}')
    game=root.parent;identity={}
    app=game/'CrimsonDesert_Steam.app/Contents'
    info=app/'Info.plist';binary=app/'MacOS/CrimsonDesert_Steam'
    if info.is_file():
        values=plistlib.loads(info.read_bytes());identity['bundle_short_version']=values.get('CFBundleShortVersionString');identity['bundle_build']=values.get('CFBundleVersion')
    if binary.is_file():identity['binary_sha256']=digest(binary)
    manifest=game.parent.parent/'appmanifest_3321460.acf'
    if manifest.is_file():
        match=re.search(r'^\s*"buildid"\s*"(\d+)"',manifest.read_text(),re.M)
        if match:identity['steam_build_id']=match[1]
    dlc=game/'dlc'
    return {'schema':1,'identity':identity,'packages_root':str(root),'workers':jobs,'indexes':indexes,'metadata':metadata,'issues':issues,'passed':not issues,'DLC_subtree_present':dlc.is_dir(),'scope':'Only supplied packages tree; does not certify DLC absent from this tree, save edits, shader semantics or runtime hooks.','warnings':['Game marketing patch version is not inferred from bundle version or archive layout.','Re-extract/revalidate binary-address and shader-content pinned results after identity changes.','Structural success does not authenticate PAPGT signatures or permit writing compact PAPGT.']}


def run(args):
    out=Path(args.report)
    if out.exists() or out.is_symlink():raise ValueError('Report output already exists; refusing overwrite')
    root=Path(args.packages_root).resolve()
    resolved=out.resolve()
    if resolved.is_relative_to(root) or resolved.is_relative_to(root.parent/'CrimsonDesert_Steam.app'):
        raise ValueError('Report cannot be written into game packages or app')
    started=time.monotonic();report=audit(root,args.jobs);report['elapsed_seconds']=time.monotonic()-started
    with out.open('x') as stream:json.dump(report,stream,indent=2);stream.write('\n')
    print(json.dumps({'passed':report['passed'],'identity':report['identity'],'PAMTs':len(report['indexes']),'issues':report['issues'],'report':str(out)},indent=2))
    return 0 if report['passed'] else 1
