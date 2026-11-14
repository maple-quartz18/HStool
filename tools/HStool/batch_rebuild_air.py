#!/usr/bin/env python3
"""Offline multi-process AIR rewrite/rebuild/validation; no game deployment.

Non-compute functions are loaded, NOT graphics-PSO validated. Output verification
also runs in the library worker, so no serial llvm-dis pass is needed afterwards.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import subprocess

from ._multicore import (add_jobs, workers, map_tasks, signature, prepare_output,
                        load_checkpoint, save_checkpoint, write_json)
from .inspect_air import inspect

FLAGS = r"(?:(?:fast|reassoc|nnan|ninf|nsz|arcp|contract|afn)\s+)+"
EXISTING = re.compile(r"^(\s*%[\w.]+ = (?:(?:tail|musttail|notail) )?(?:fadd|fsub|fmul|fdiv|frem|fneg|fcmp|call|phi|select) )(" + FLAGS + r")", re.M)
PLAIN = re.compile(r"^(\s*%[\w.]+ = (?:fadd|fsub|fmul|fdiv|frem|fneg) )(?!(?:" + FLAGS + r"))(?=(?:half|float|double|<))", re.M)
COMPARE = re.compile(r"^(\s*%[\w.]+ = fcmp )(?!(?:" + FLAGS + r"))(?=(?:false|oeq|ogt|oge|olt|ole|one|ord|ueq|ugt|uge|ult|ule|une|uno|true)\s)", re.M)
FAST = re.compile(r"^\s*%[\w.]+ = (?:(?:tail|musttail|notail) )?(?:fadd|fsub|fmul|fdiv|frem|fneg|fcmp|call|phi|select) fast\b", re.M)


def rewrite_fast_math(text):
    """Return rewritten IR and count only instructions whose flags actually change.

    Existing fast instructions still contribute to the expected final fast total;
    they are not newly changed instructions. This is not a semantic equivalence test.
    """
    stats = dict(existing_bundles=0, plain_arithmetic=0, plain_compares=0,
                 already_fast=0, normalized_fast_format=0, matched_existing=0)
    def existing(match):
        before=match.group(0);after=match.group(1)+'fast '
        stats['matched_existing'] += 1
        if match.group(2).split() == ['fast']:
            stats['already_fast'] += 1
            if before != after:
                stats['normalized_fast_format'] += 1
            return before
        else:
            stats['existing_bundles'] += 1
        return after
    rewritten = EXISTING.sub(existing, text)
    rewritten, stats['plain_arithmetic'] = PLAIN.subn(r'\1fast ', rewritten)
    rewritten, stats['plain_compares'] = COMPARE.subn(r'\1fast ', rewritten)
    stats['changes'] = stats['existing_bundles'] + stats['plain_arithmetic'] + stats['plain_compares']
    stats['expected_fast_instruction_count'] = len(FAST.findall(rewritten))
    return rewritten, stats


def process_library(task):
    lib, output, validator, llvm_dis, resume, allow_link_optimization = task
    root = Path(output) / lib["sha256"]
    root.mkdir(exist_ok=True)
    result = dict(original_sha256=lib["sha256"], status="failed", modules=[], versions={})

    def run(cmd, label):
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            (root / (label + ".log")).write_text(r.stdout + r.stderr)
            if r.returncode:
                raise RuntimeError(f"{label}: exit {r.returncode}, see log")
            return r.stdout
        except subprocess.TimeoutExpired as ex:
            (root / (label + ".log")).write_text(str(ex))
            raise RuntimeError(f"{label}: 30s timeout") from ex

    try:
        if not lib["modules"]:
            raise RuntimeError("No extracted modules")
        checkpoint = root/'accepted.checkpoint.json'
        key = dict(original=lib['sha256'],inputs=signature(*(m['bitcode'] for m in lib['modules'])),
                   allow_link_optimization=allow_link_optimization)
        if resume:
            cached=load_checkpoint(checkpoint,key)
            if cached is not None:
                print(f"cache hit {lib['sha256'][:16]}",flush=True)
                return cached
        for index, module in enumerate(lib["modules"]):
            bc = Path(module["bitcode"])
            native = root / f"native-{index}.ll"
            run(["xcrun", "metal", "-target", "air64-apple-macosx15.0.0", "-x", "ir",
                 "-S", "-emit-llvm", str(bc), "-o", str(native)], f"decode-{index}")
            text = native.read_text()
            module_stages = re.findall(r'^!air\.(kernel|vertex|fragment|object|mesh) =', text, re.M)
            version = re.search(r"!air.version = !\{!(\d+)\}", text)
            if not version or not re.search(r"!" + version[1] + r" = !\{i32 2, i32 7, i32 0\}", text):
                raise RuntimeError("Only AIR 2.7 is supported; refusing version guess")
            fast, stats = rewrite_fast_math(text)
            result["modules"].append(dict(index=index, original_bitcode=str(bc),
                sha256=hashlib.sha256(bc.read_bytes()).hexdigest(), **stats, stages=module_stages))
            for mode, ir in [("control", text), ("fast", fast)]:
                ll = root / f"{mode}-{index}.ll"
                ll.write_text(ir)
                run(["xcrun", "metal", "-target", "air64-apple-macosx15.0.0", "-x", "ir", "-c",
                     str(ll), "-o", str(root / f"{mode}-{index}.air")], f"assemble-{mode}-{index}")
        entry_points = {}
        for mode in ["control", "fast"]:
            dest = root / f"{mode}.metallib"
            inputs = [str(root / f"{mode}-{i}.air") for i in range(len(result["modules"]))]
            run(["xcrun", "metallib", *inputs, "-o", str(dest)], f"link-{mode}")
            stdout = run([validator, str(dest)], f"validate-{mode}")
            entry_points[mode] = sorted(line for line in stdout.splitlines()
                                        if line.startswith(('COMPUTE_PSO_OK\t', 'FUNCTION_ONLY\t')))
            result["versions"][mode] = dict(path=str(dest), sha256=hashlib.sha256(dest.read_bytes()).hexdigest(),
                compute_psos=stdout.count("COMPUTE_PSO_OK\t"), functions_only=stdout.count("FUNCTION_ONLY\t"))
        result["changes"] = sum(m["existing_bundles"] + m["plain_arithmetic"] + m["plain_compares"] for m in result["modules"])
        result["expected_fast_instruction_count"] = sum(m['expected_fast_instruction_count'] for m in result['modules'])
        verify_dir = root / "verify"
        verify_dir.mkdir(exist_ok=True)
        verification = inspect(Path(result["versions"]["fast"]["path"]), verify_dir, llvm_dis)
        count = 0
        if not verification["modules"]:
            raise RuntimeError("No rebuilt AIR modules")
        for module in verification["modules"]:
            if "llvm_ir" not in module:
                raise RuntimeError(f"Rebuilt AIR decode failed: {module.get('decode_error')}")
            count += len(FAST.findall(Path(module["llvm_ir"]).read_text()))
        verification["rewritten_instruction_count"] = result["changes"]
        verification["expected_fast_instruction_count"] = result["expected_fast_instruction_count"]
        verification["decoded_fast_instruction_count"] = count
        (verify_dir / "report.json").write_text(json.dumps(verification, indent=2)+"\n")
        if not entry_points['control'] or entry_points['control'] != entry_points['fast']:
            raise RuntimeError('Control/fast entry point name or type mismatch')
        verification['entry_points_match'] = True
        verification['allow_link_optimization'] = allow_link_optimization
        verification['count_delta'] = count-result['expected_fast_instruction_count']
        (verify_dir / 'report.json').write_text(json.dumps(verification, indent=2)+'\n')
        if count != result["expected_fast_instruction_count"] and not allow_link_optimization:
            raise RuntimeError(f"Output fast count {count} != prelink fast count {result['expected_fast_instruction_count']}")
        result["status"] = "compute_pso_pass" if not result["versions"]["fast"]["functions_only"] else "function_only_graphics_pso_unvalidated"
    except (OSError, RuntimeError) as ex:
        result["error"] = str(ex)
    write_json(root/'result.json',result)
    if result['status']!='failed':
        artifacts=[p for p in root.rglob('*') if p.is_file() and p!=checkpoint and not p.name.endswith('.tmp')]
        save_checkpoint(checkpoint,key,result,artifacts)
    return result


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("report", type=Path)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--validator", required=True, type=Path)
    p.add_argument("--llvm-dis", default="/opt/homebrew/opt/llvm/bin/llvm-dis")
    p.add_argument('--allow-link-optimization', action='store_true',
                   help='Accept linker instruction-count changes after matching control/fast entry points; retain counts as diagnostics')
    add_jobs(p)
    a = p.parse_args(argv)
    try:
        jobs = workers(a.jobs)
    except ValueError as ex:
        p.error(str(ex))
    libs = json.loads(a.report.read_text())
    hashes = [lib["sha256"] for lib in libs]
    if len(set(hashes)) != len(hashes) or any(not re.fullmatch(r"[0-9a-f]{64}", h) for h in hashes):
        p.error("Report requires unique SHA-256 library IDs")
    apple_tools=[subprocess.check_output(['xcrun','--find',name],text=True).strip() for name in ['metal','metallib']]
    identity=dict(schema=3,stage='rebuild',allow_link_optimization=a.allow_link_optimization,inputs=signature(a.report),tools=signature(
        __file__,Path(__file__).with_name('_multicore.py'),inspect.__code__.co_filename,
        a.validator,a.llvm_dis,*apple_tools))
    try:
        prepare_output(a.out,a.resume,identity)
    except ValueError as ex:
        p.error(str(ex))
    print(f"CPU workers={jobs} libraries={len(libs)}", flush=True)
    tasks = ((lib,str(a.out),str(a.validator.resolve()),a.llvm_dis,a.resume,a.allow_link_optimization) for lib in libs)
    results = []
    for result in map_tasks(process_library, tasks, jobs):
        results.append(result)
        print(result["original_sha256"][:16],result["status"],result.get("error",""),flush=True)
    write_json(a.out/'report.json',results)
    (a.out / "workers.json").write_text(json.dumps(dict(cpu_workers=jobs),indent=2)+"\n")
    print(dict(Counter(r["status"] for r in results)))


if __name__ == "__main__":
    main()
