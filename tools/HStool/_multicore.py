"""Ordered, bounded CPU process workers shared by the offline shader tools."""
from collections import deque
from concurrent.futures import ProcessPoolExecutor
import multiprocessing
import os
import hashlib
import json
from pathlib import Path


def add_jobs(parser):
    parser.add_argument("--jobs", type=int, default=0,
                        help="CPU worker processes; 0=auto (up to 8), 1=serial; explicit values may use all logical CPUs")
    parser.add_argument("--resume", action="store_true",
                        help="Resume this output directory after checking input/config identity and cached artifact hashes")


def file_hash(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024*1024), b""):
            h.update(block)
    return h.hexdigest()


def signature(*paths):
    # Consumers may import through a compatibility shim; hash this canonical
    # implementation too so a helper change cannot silently reuse old work.
    return {str(Path(p).resolve()): file_hash(p) for p in (*paths, __file__)}


def write_json(path, value):
    path = Path(path)
    temporary = path.with_name(path.name + f".{os.getpid()}.tmp")
    temporary.write_text(json.dumps(value, indent=2)+"\n")
    temporary.replace(path)


def prepare_output(output, resume, identity):
    output = Path(output)
    if output.exists():
        if not resume:
            raise ValueError("Output exists; choose a new directory or use --resume")
        marker = output / "run-identity.json"
        if not marker.exists() or json.loads(marker.read_text()) != identity:
            raise ValueError("Resume identity mismatch (inputs/config/tool versions changed); use a new output directory")
    else:
        output.mkdir(parents=True)
        write_json(output / "run-identity.json", identity)


def load_checkpoint(path, key):
    try:
        envelope = json.loads(Path(path).read_text())
        if envelope["key"] != key:
            return None
        data = envelope["data"]
        if hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest() != envelope["data_sha256"]:
            return None
        for artifact, digest in envelope["artifacts"].items():
            if file_hash(artifact) != digest:
                return None
        return data
    except (OSError, ValueError, KeyError, TypeError):
        return None


def save_checkpoint(path, key, data, artifacts=()):
    write_json(path, dict(key=key, data=data,
        data_sha256=hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest(),
        artifacts={str(Path(p)): file_hash(p) for p in artifacts}))


def workers(value):
    cpus = os.cpu_count() or 1
    if value < 0 or value > cpus:
        raise ValueError(f"--jobs must be 0..{cpus}")
    return min(cpus, 8) if value == 0 else value


def map_tasks(fn, tasks, jobs):
    """At most 2*jobs queued jobs; deterministic ordering, exceptions propagate.

    spawn avoids inheriting framework/LLVM state on macOS. A task is one library
    (or a small batch of index entries), not a process per instruction/module.
    """
    if jobs == 1:
        for task in tasks:
            yield fn(task)
        return
    pending = deque()
    tasks = iter(tasks)
    with ProcessPoolExecutor(max_workers=jobs, mp_context=multiprocessing.get_context("spawn")) as pool:
        try:
            for _ in range(2 * jobs):
                try:
                    pending.append(pool.submit(fn, next(tasks)))
                except StopIteration:
                    break
            while pending:
                yield pending.popleft().result()
                try:
                    pending.append(pool.submit(fn, next(tasks)))
                except StopIteration:
                    pass
        finally:
            for future in pending:
                future.cancel()
