"""Spawn-safe pure worker functions for read-only local shader analysis."""
from collections import Counter
import hashlib
from pathlib import Path
import re
import struct

from .paz import decode_entry
from .inspect_air import inspect
from ._multicore import load_checkpoint, save_checkpoint


def _inventory_batch(entries):
    results = []
    for e in entries:
        try:
            data, _, _ = decode_entry(e)
            if len(data) != e.orig_size or len(data) < 28:
                raise ValueError("entry size mismatch")
            pos = data.find(b"MTLB")
            if pos < 0:
                results.append(("non", dict(path=e.path, bytes=len(data), pa_type=struct.unpack_from("<I",data)[0],
                    sha256=hashlib.sha256(data).hexdigest(), prefix_hex=data[:32].hex())))
                continue
            if pos < 4 or pos > 256:
                raise ValueError(f"unrecognized MTLB offset {pos}")
            length = struct.unpack_from("<I",data,pos-4)[0]
            if length < 88 or pos+length > len(data):
                raise ValueError("invalid outer library length")
            lib = data[pos:pos+length]
            if struct.unpack_from("<Q", lib, 16)[0] != len(lib):
                raise ValueError("MTLB length invalid")
            digest = hashlib.sha256(lib).hexdigest()
            header = f"type={struct.unpack_from('<I',data)[0]} offset={pos} trailer={len(data)-pos-length}"
            count, start = 0, 0
            while (start := lib.find(b"\xde\xc0\x17\x0b", start)) >= 0:
                w = start; start += 4
                if w+20 > len(lib): continue
                _, version, offset, size, _ = struct.unpack_from("<5I", lib, w)
                if version == 0 and offset >= 20 and size >= 4 and w+offset+size <= len(lib) and lib[w+offset:w+offset+4] == b"BC\xc0\xde":
                    count += 1
            row = dict(path=e.path, original_sha256=digest, metallib_bytes=len(lib), wrappers=count,
                paz_file=e.paz_file, offset=e.offset, stored_bytes=e.comp_size,
                mtlb_offset=pos,pa_trailer_hex=data[pos+length:].hex())
            results.append(("library", (row, header, e, pos, length)))
        except Exception as ex:
            results.append(("failure", dict(path=e.path, error=str(ex))))
    return results


def inventory_batch(task):
    entries, checkpoint, resume = task
    key = [e.path for e in entries]  # Full input/PAZ identities are checked by the parent.
    if resume:
        saved = load_checkpoint(checkpoint, key)
        if saved is not None:
            by_path = {e.path:e for e in entries}
            return [(kind, (v[0],v[1],by_path[v[0]["path"]],v[2],v[3]) if kind=="library" else v)
                    for kind,v in saved]
    result = _inventory_batch(entries)
    saved = [(kind, (v[0],v[1],v[3],v[4]) if kind=="library" else v) for kind,v in result]
    if not any(kind=="failure" for kind,_ in result):
        save_checkpoint(checkpoint,key,saved)
    return result


def _inspect_sample(task):
    digest, entry, pos, length, directory, llvm_dis = task
    sample_dir = Path(directory)
    data, _, _ = decode_entry(entry)
    lib = data[pos:pos+length]
    if hashlib.sha256(lib).hexdigest() != digest:
        raise RuntimeError("archive changed during inspection")
    path = sample_dir / (digest+".metallib")
    path.write_bytes(lib)
    report = inspect(path, sample_dir, llvm_dis)
    report["archive_path"] = entry.path
    present, flags, stages, operations = set(), Counter(), Counter(), Counter()
    for module in report["modules"]:
        if "llvm_ir" not in module:
            flags["decode_failed_modules"] += 1
            continue
        text = Path(module["llvm_ir"]).read_text()
        stages.update(re.findall(r"^!air\.(kernel|vertex|fragment) =", text, re.M))
        for key, pattern in [("enable_metadata",r"air\.compile\.fast_math_enable"),
                             ("disable_metadata",r"air\.compile\.fast_math_disable"),
                             ("fast",r"\b(?:fadd|fsub|fmul|fdiv|fcmp|call) fast\b"),
                             ("nnan",r"\bnnan\b"),("ninf",r"\bninf\b"),
                             ("partial_flags",r"\breassoc nsz arcp contract afn\b")]:
            if re.search(pattern,text): present.add(key)
        for line in text.splitlines():
            match = re.search(r"\b(fadd|fsub|fmul|fdiv|fcmp|call)\s+((?:(?:fast|reassoc|nsz|arcp|contract|afn|nnan|ninf)\s+)+)",line)
            if match: operations[match[1]] += 1
    for key in present: flags[key] += 1
    if not present: flags["no_matched_math_evidence"] += 1
    return report, flags, stages, operations


def inspect_sample(task):
    args, resume = task
    digest, _, _, _, directory, _ = args
    checkpoint = Path(directory) / (digest+".checkpoint.json")
    if resume:
        saved = load_checkpoint(checkpoint,digest)
        if saved is not None:
            return saved[0],Counter(saved[1]),Counter(saved[2]),Counter(saved[3])
    report, flags, stages, operations = _inspect_sample(args)
    artifacts = [Path(directory)/(digest+".metallib")]
    for module in report["modules"]:
        for key in ("bitcode","llvm_ir"):
            if key in module: artifacts.append(module[key])
    if report["modules"] and all("llvm_ir" in m for m in report["modules"]):
        save_checkpoint(checkpoint,digest,[report,dict(flags),dict(stages),dict(operations)],artifacts)
    return report, flags, stages, operations
