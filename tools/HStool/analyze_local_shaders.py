#!/usr/bin/env python3
"""Read-only PAMT/PAZ shader inventory plus bounded deterministic AIR inspection.

CLI: python3 -m tools.HStool shader analyze. No game files are modified.
Only sampled unique libraries and decoded AIR are retained, not the entire archive.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

from .pamt import parse_pamt
from ._multicore import add_jobs, workers, map_tasks, prepare_output, signature, write_json
from ._shader_workers import inventory_batch, inspect_sample


def add_arguments(p):
    p.add_argument("pamt", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--sample", type=int, default=128)
    p.add_argument("--llvm-dis", default="/opt/homebrew/opt/llvm/bin/llvm-dis")
    add_jobs(p)


def run(a, p):
    try:
        jobs = workers(a.jobs)
    except ValueError as ex:
        p.error(str(ex))
    print(f"CPU workers={jobs}", flush=True)
    if not 1 <= a.sample <= 1024:
        p.error("sample must be 1..1024")
    index = parse_pamt(str(a.pamt))
    if not index.crc_ok() or index.consumed != index.file_size:
        raise RuntimeError("PAMT CRC/layout failed; stopping")
    entries = sorted((e for e in index.entries if e.path.endswith(".paair")), key=lambda e: e.path)
    from .paz import require_entry_dependencies
    require_entry_dependencies(entries)
    source_stats = {path:dict(size=Path(path).stat().st_size,mtime_ns=Path(path).stat().st_mtime_ns)
                    for path in sorted({e.paz_file for e in entries})}
    scripts = sorted(Path(__file__).parent.glob('*.py'))
    identity = dict(schema=1,stage='local-analysis',inputs=signature(a.pamt),paz_stats=source_stats,
                    sample=a.sample,tools=signature(*scripts,a.llvm_dis))
    try:
        prepare_output(a.out,a.resume,identity)
    except ValueError as ex:
        p.error(str(ex))
    checkpoints=a.out/'inventory-checkpoints';checkpoints.mkdir(exist_ok=True)
    rows, failures, unique, non_mtlb = [], [], {}, []
    headers, wrappers = Counter(), Counter()
    batches = ((entries[i:i+64],str(checkpoints/f'{i//64}.json'),a.resume) for i in range(0,len(entries),64))
    done = 0
    for batch in map_tasks(inventory_batch, batches, jobs):
        for kind, value in batch:
            if kind == "failure": failures.append(value)
            elif kind == "non": non_mtlb.append(value)
            else:
                row, header, entry, pos, length = value
                rows.append(row)
                headers[header] += 1
                wrappers[row["wrappers"]] += 1
                unique.setdefault(row["original_sha256"], (entry,pos,length))
        done += len(batch)
        if done % 5056 == 0 or done == len(entries):
            print(f"inventory {done}/{len(entries)} unique={len(unique)} failures={len(failures)}", flush=True)
    (a.out / "inventory.json").write_text(json.dumps(rows, indent=2)+"\n")
    (a.out / "failures.json").write_text(json.dumps(failures, indent=2)+"\n")
    (a.out / "non-standalone.json").write_text(json.dumps(non_mtlb, indent=2)+"\n")
    hashes = sorted(unique)
    size = min(a.sample, len(hashes))
    selected = [hashes[i*(len(hashes)-1)//max(1,size-1)] for i in range(size)]
    sample_dir = a.out / "sample"
    sample_dir.mkdir(exist_ok=True)
    reports, flags, stages, operations = [], Counter(), Counter(), Counter()
    tasks = (((digest,*unique[digest],str(sample_dir),a.llvm_dis),a.resume) for digest in selected)
    for n, (r, f, s, o) in enumerate(map_tasks(inspect_sample, tasks, jobs)):
        reports.append(r)
        flags.update(f); stages.update(s); operations.update(o)
        if (n+1)%32==0: print(f"AIR sample {n+1}/{size}",flush=True)
    (a.out/"sample-report.json").write_text(json.dumps(reports,indent=2)+"\n")
    summary = dict(cpu_workers=jobs,pamt=str(a.pamt),pamt_sha256=hashlib.sha256(a.pamt.read_bytes()).hexdigest(),
        paair_entries=len(entries),valid_entries=len(rows),failed_entries=len(failures),unique_libraries=len(unique),
        non_standalone_entries=len(non_mtlb),non_standalone_types=dict(Counter(r['pa_type'] for r in non_mtlb)),
        embedded_bytes=sum(r["metallib_bytes"] for r in rows),pa_header_variants=dict(headers),
        wrapper_count_histogram=dict(wrappers),sample_libraries=size,sample_stages=dict(stages),
        sample_flags_by_library=dict(flags),sample_flagged_operations=dict(operations),
        limitation="Archive presence is not runtime use. AIR results cover the deterministic sample, not all shaders. No rewrite/deployment.")
    write_json(a.out/'summary.json',summary)
    print(json.dumps(summary,indent=2),flush=True)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    add_arguments(parser)
    return run(parser.parse_args(argv), parser)


if __name__ == "__main__":
    raise SystemExit(main())
