# Runtime metallib sampling

Start the game explicitly (restart an existing process first):

```sh
CD_TEXPROBE=1 CD_CAPTURE_METALLIB=1 tools/cd_plugin/run.sh
```

Only successful, outermost `newLibraryWithData:error:` calls are sampled.
Files go to `~/Library/Logs/cd-plugin/metallib-<pid>/<sha256>.metallib`.
The probe log associates the file/hash with the returned library pointer.
Sampling stops at 64 unique libraries, 64 MiB, or 4096 eligible calls;
individual inputs above 16 MiB are skipped with a log message. This is a
bounded early-session sample, not all shaders or necessarily world shaders.
Capture is disabled unless `CD_CAPTURE_METALLIB` is exactly `1` and the main
probe is enabled. No game assets or compile options are modified.
Capture uses synchronous hashing/writes: do not use this session for timing.

For expansion, set `CD_CAPTURE_METALLIB_LIMIT=1024` (range 1–1024).
The byte budget stays 64 MiB; limits above 64 allow 65536 eligible calls.
Capture with `CD_FORCE_FAST_MATH=0` so input hashes refer to original libraries,
not previously substituted output. The runtime manifest capacity is also 1024,
but raising capacity alone does not add entries to the current 49-library pack.

Inspect a specific capture directory, from the repository root:

```sh
python3 -m tools.HStool shader inspect \
  "$HOME/Library/Logs/cd-plugin/metallib-<pid>" \
  --out build/cd-air-<pid>
```

The tool validates LLVM bitcode wrapper bounds, extracts exact payloads and
runs local `llvm-dis` with a 30-second per-module limit. `--llvm-dis` overrides
the executable. Output includes `.bc`, decoded `.ll`, and `report.json` with
SHA-256, function definitions, evidence line numbers and decode errors.
An unsupported AIR version / absent wrapper is **unknown**, not evidence of
fast-math being disabled. Reports contain target-origin text, not instructions.

Evidence interpretation:

- `air.compile.fast_math_enable`: library compile metadata enables fast math.
- `fadd fast`, `fdiv fast`, etc.: particular IR operations carry fast-math flags.
- `air.fast_*` alone: fast intrinsic, not proof of global arithmetic mode.
- A loaded library does not establish that a function reached a draw/dispatch.
  PSO/encoder correlation and GPU ISA inspection are separate steps.

Validation performed with `fastmath_smoke.metal` and
`test_metallib_capture.m`: two successful loads produced one byte-identical
capture; LLVM decoded the AIR. `-ffast-math` produced fast-math-enable metadata
and fast arithmetic; `-fno-fast-math` produced fast-math-disable metadata.
Artifacts: `build/cd-metallib-smoke/`. No game launch was needed for this test.
