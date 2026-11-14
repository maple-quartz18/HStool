#!/usr/bin/env python3
"""Inspect local/captured MTLB files without executing shaders; decode failures are unknowns."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess


def inspect(path, output, llvm_dis):
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    result = dict(path=str(path), sha256=digest, bytes=len(data), modules=[],
                  limitation="Loaded library only; no PSO/draw association or GPU ISA proof.")
    if data[:4] != b"MTLB":
        result["error"] = "not MTLB"
        return result
    # LLVM bitcode wrapper: magic, version, payload offset, payload size, CPU type.
    # Validate exact payload bounds; never guess a raw bitcode's length from the next magic.
    pos = 0
    while True:
        pos = data.find(b"\xde\xc0\x17\x0b", pos)
        if pos < 0:
            break
        start = pos
        pos += 4
        if start + 20 > len(data):
            continue
        _, version, offset, size, _ = struct.unpack_from("<5I", data, start)
        end = start + offset + size
        if version != 0 or offset < 20 or size < 4 or end > len(data):
            continue
        payload = data[start + offset:end]
        if payload[:4] != b"BC\xc0\xde":
            continue
        index = len(result["modules"])
        stem = output / f"{digest}-{index}"
        bc = stem.with_suffix(".bc")
        ll = stem.with_suffix(".ll")
        bc.write_bytes(payload)
        entry = dict(wrapper_offset=hex(start), bitcode_bytes=size, bitcode=str(bc))
        result["modules"].append(entry)
        if not llvm_dis:
            entry["decode_error"] = "llvm-dis unavailable"
            continue
        try:
            run = subprocess.run([llvm_dis, str(bc), "-o", str(ll)],
                                 capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired) as exc:
            entry["decode_error"] = str(exc)
            continue
        if run.returncode:
            entry["decode_error"] = run.stderr[:4000]
            continue
        text = ll.read_text()
        entry["llvm_ir"] = str(ll)
        # Report evidence lines verbatim, not an automatic global fast-math verdict.
        entry["math_evidence"] = [dict(line=n, text=line) for n, line in
            enumerate(text.splitlines(), 1) if re.search(
                r"air\.[\w.-]*(?:fast|math|denorm)|unsafe-fp-math|no-nans-fp-math|"
                r"no-infs-fp-math|approx-func-fp-math|\b(?:fadd|fsub|fmul|fdiv|frem|fcmp|call)\s+"
                r"(?:(?:tail|float|double)\s+)*(?:fast|reassoc|nnan|ninf|nsz|arcp|contract|afn)\b",
                line)]
        entry["functions"] = [line for line in text.splitlines() if line.startswith("define ")]
    if not result["modules"]:
        result["error"] = "No validated LLVM wrappers found; AIR status unknown, not fast-math disabled."
    return result


def add_arguments(parser):
    parser.add_argument("input", type=Path, help="Captured .metallib file or capture directory")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--llvm-dis", default=shutil.which("llvm-dis") or
                        "/opt/homebrew/opt/llvm/bin/llvm-dis")


def run(args, parser):
    args.out.mkdir(parents=True, exist_ok=True)
    paths = sorted(args.input.glob("*.metallib")) if args.input.is_dir() else [args.input]
    if not paths:
        parser.error("No .metallib files found")
    results = [inspect(p, args.out, args.llvm_dis) for p in paths]
    report = args.out / "report.json"
    report.write_text(json.dumps(results, indent=2) + "\n")
    for r in results:
        decoded = sum("llvm_ir" in m for m in r["modules"])
        evidence = sum(len(m.get("math_evidence", [])) for m in r["modules"])
        print(f"{r['sha256'][:16]} modules={len(r['modules'])} decoded={decoded} evidence_lines={evidence}")
    print(report)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    add_arguments(parser)
    return run(parser.parse_args(argv), parser)


if __name__ == "__main__":
    raise SystemExit(main())
