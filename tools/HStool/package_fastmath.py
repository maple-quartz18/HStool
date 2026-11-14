#!/usr/bin/env python3
"""Freeze offline-accepted libraries into a hash-verified runtime pack, multi-core."""
import argparse
import hashlib
import json
from pathlib import Path
import re
from ._multicore import (add_jobs, workers, map_tasks, signature, prepare_output,
                        load_checkpoint, save_checkpoint)


def package_library(task):
    row, output, resume = task
    original = row["original_sha256"]
    info = row["versions"]["fast"]
    key=signature(info['path'],Path(info['path']).parent/'verify/report.json')
    key['expected_replacement']=info['sha256']
    key['changes']=row['changes']
    checkpoint=Path(output)/'.checkpoints'/(original+'.json')
    if resume:
        cached=load_checkpoint(checkpoint,key)
        if cached is not None:
            return cached
    data = Path(info["path"]).read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest != info["sha256"] or data[:4] != b"MTLB":
        raise ValueError(f"untrusted/stale output {original}")
    verification = json.loads((Path(info["path"]).parent / "verify/report.json").read_text())
    expected=verification.get('expected_fast_instruction_count',row['changes'])
    if verification["sha256"] != digest or (verification["decoded_fast_instruction_count"] != expected and
            not (verification.get('allow_link_optimization') and verification.get('entry_points_match'))):
        raise ValueError(f"verification mismatch {original}")
    dest=Path(output)/f'{original}.metallib'
    temporary=dest.with_suffix('.tmp')
    temporary.write_bytes(data)
    temporary.replace(dest)
    line=f"{original} {digest} {len(data)}\n"
    save_checkpoint(checkpoint,key,line,[dest])
    return line


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("report", type=Path)
    p.add_argument("--out", required=True, type=Path)
    add_jobs(p)
    a = p.parse_args(argv)
    try:
        jobs = workers(a.jobs)
    except ValueError as ex:
        p.error(str(ex))
    rows = [row for row in json.loads(a.report.read_text()) if row.get("changes") and
            row["status"] in ("compute_pso_pass", "function_only_graphics_pso_unvalidated")]
    hashes = [r["original_sha256"] for r in rows]
    if len(set(hashes)) != len(hashes) or any(not re.fullmatch(r"[0-9a-f]{64}", h) for h in hashes):
        p.error("Pack requires unique valid original SHA-256 IDs")
    if len(rows)>65536:
        p.error("Runtime supports at most 65536 entries; refusing an unusable pack")
    identity=dict(schema=1,stage='pack',inputs=signature(a.report),tools=signature(__file__,Path(__file__).with_name('_multicore.py')))
    try:
        prepare_output(a.out,a.resume,identity)
    except ValueError as ex:
        p.error(str(ex))
    (a.out/'.checkpoints').mkdir(exist_ok=True)
    print(f"CPU workers={jobs} libraries={len(rows)}",flush=True)
    # Do not publish a manifest until every worker has succeeded. A failed pack
    # cannot be enabled by run.sh; existing packs are never overwritten.
    manifest_path=a.out/'manifest.txt'
    # Invalidate only this explicitly resumed output until all files pass again.
    if manifest_path.exists():
        manifest_path.unlink()
    manifest = list(map_tasks(package_library, ((r,str(a.out),a.resume) for r in rows),jobs))
    temp=a.out/'manifest.tmp'
    temp.write_text(''.join(manifest))
    temp.replace(manifest_path)
    (a.out / "SOURCE.txt").write_text(f"Source: {a.report.resolve()}\nCPU workers={jobs}\nChanged libraries only; graphics PSOs unvalidated.\n")
    print(f"Pack: {a.out} libraries={len(manifest)}")


if __name__ == "__main__":
    main()
