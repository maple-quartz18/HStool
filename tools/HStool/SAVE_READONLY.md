# HStool SAVE tools: read-only inspection and isolated-copy editing

Challenge completion editing has been removed. Supported save commands are
`inspect`, `check`, `roundtrip`, and `set-artifacts` on isolated copies.

```sh
vendor/venv/bin/python -B -m tools.HStool save inspect /path/to/save.save
vendor/venv/bin/python -B -m tools.HStool save check /path/to/lobby.save
```

Both commands authenticate and traverse the entire supplied file. `inspect`
prints only container sizes and structural counts; `check` prints a pass line.
Success exits 0, failure exits 1. Neither reads adjacent files, creates backups,
exports decrypted data, repairs, writes saves, nor starts/attaches to the game.
Requires the existing `cryptography` and `lz4` Python dependencies.

Supported: SAVE container v2, 128-byte header, original ChaCha20 counter layout,
HMAC-SHA256 over decrypted compressed bytes, raw LZ4 block, PARC schema and
field kinds 0–7. File and expanded sizes are capped at 128 MiB, nesting at 64.
Unknown versions, trailing container data, unknown kinds, malformed records
(including markerless mission records) fail closed. Opaque preamble and reserved
TOC/header bytes are not interpreted or claimed to be semantically validated.
Scalar/array values remain opaque; this is structural, not gameplay validation.
A pass does not guarantee that the game can load the save.

## Provenance

This is a new Python implementation based on format research from
https://github.com/geonuz/save-ultimate-crimson-desert/tree/3836771db37e10e32c30a8c084727aa9d5cdf84f
and local read-only validation, not a port or bundled copy of that application.
No upstream project, UI, editor, catalog or native binary is included.

Upstream `SaveContainer.cs` and `ParcLayout.cs` identify MPL-2.0 inherited code,
Copyright 2026 RicePaddySoftware; `ParcReader.cs` is covered by the repository's
MIT license, Copyright (c) 2026 geonuz. Those source files were consulted as
format references; they are not relicensed by this implementation. Any future
copying/adaptation of upstream source must preserve its applicable notices and
source-distribution obligations. Game assets and personal saves are not included.

Tests use owned synthetic fixtures only:

```sh
vendor/venv/bin/python -B -m unittest discover -s tests -p test_hstool_save.py -v
```

## Isolated copy-pair round trips

```sh
vendor/venv/bin/python -B -m tools.HStool save roundtrip /isolated/copied-slot --out /isolated/new-encoded-slot
```

The input directory must contain both `save.save` and `lobby.save`, copied out
of the live save directory. Output must be a new, separate directory whose
parent already exists. Live Mac save paths, symlink paths, hardlinked inputs,
missing pairs, invalid records, existing outputs and input/output nesting are
rejected. The command does not copy from, write to, or deploy into real slots.
Path checks protect normal local use, not hostile concurrent filesystem changes.

Both authenticated payloads are validated before output creation. Each is
recompressed with raw LZ4 HC, given a fresh cryptographic random counter/nonce,
HMAC-signed, encrypted and decoded again in memory. Output files (0600, directory
0700) are read back from disk, compared byte-for-byte against decoded input,
and fully PARC-validated. Original reserved header bytes are preserved; payload
lengths, nonce and HMAC are regenerated. Encrypted file bytes need not match.
There is no replacement-payload argument, gameplay edit, counter update, repair,
backup pruning, cloud sync or game invocation. Each member retains its original
payload independently; passing does not assert the pair was semantically
consistent to begin with or that the game accepts the re-encoded container.
Inputs are rechecked for content changes. On failure, only the command's freshly
created output is removed; pre-existing files are never overwritten.

Results contain only booleans/counts, never plaintext, player names, paths or
save hashes. No plaintext files are created. These outputs remain personal
saves: keep them out of Git and do not publish them.

```sh
vendor/venv/bin/python -B -m unittest discover -s tests -p 'test_hstool*.py' -v
```

## Standard normal/faded Abyss Artifact quantity editing (copies only)

Help: `python -m tools.HStool save -h` or
`python -m tools.HStool save set-artifacts -help` (`--help` also supported).

```sh
# Ordinary Abyss Artifact (75001)
vendor/venv/bin/python -B -m tools.HStool save set-artifacts /isolated/copied-slot --kind normal --quantity NUMBER --out /isolated/new-normal-result

# Faded Abyss Artifact (75002)
vendor/venv/bin/python -B -m tools.HStool save set-artifacts /isolated/copied-slot --kind faded --quantity NUMBER --out /isolated/new-faded-result
```

`NUMBER` must be explicitly supplied, an integer 1–999999999. This is a tool
input limit, NOT a verified in-game safe stack size. No quantity is selected by
default. The quantity is an absolute target, not an increment.

| `--kind` | Item key | Identity |
| --- | --- | --- |
| `normal` | 75001 | Abyss Artifact (`Abyss_Artifact`) |
| `faded` | 75002 | Faded Abyss Artifact (`Deactived_Abyss_Artifact`) |

Omitting `--kind` preserves the original command's behavior: **normal only**.
Selecting one kind never modifies the other. There is no arbitrary item-key
argument: sealed artifacts, skill bonds/points, vendors and mercenaries remain
excluded. The IDs come from the referenced SaveUltimate item catalog; both
operate on the same strictly checked owned bag-2 ItemSaveData layout.
The source must contain exactly one existing bag-2 stack of the selected kind with a unique
inventory item number and supported typed fields. Missing/ambiguous stacks,
unknown layouts and damaged saves are rejected; no insertion or deletion.

Output layout:

```text
new-result/
  backup/     complete byte-identical original copied slot, including extra files
  edited/     complete copied slot, with only save.save's artifact quantity changed
```

All nested regular files and empty directories of the input copy are retained;
links/special files are rejected. Limits: 4096 files, 4096 directories, directory
depth 32, 256 MiB total slot files, existing per-file 128 MiB cap. Directories
are 0700 and files 0600. File contents are preserved, not original timestamps or
permissions. A full byte-verified backup is written before the edited files.
Both output trees are exclusively created, never overwritten; failed operations
remove only their newly-created files/directories, preserving source copies.

The edit is a single fixed-width 8-byte quantity replacement. Decode/readback
checks prove all other uncompressed bytes identical, revalidate PARC, and locate
the target again. Only container length/nonce/HMAC/ciphertext are rebuilt.
`lobby.save` is authenticated/structurally checked and copied byte-for-byte, with
no new item IDs or counter changes. The input tree is re-snapshotted to detect
changes, and complete backup bytes are verified. No source write, auto-deploy,
live-slot output, game launch or cloud operation exists in the command.

Live Mac paths and all symlink path components are forbidden, as with roundtrip;
this protects normal local use, not adversarial concurrent directory changes.
The backup is of the **supplied copied slot**, not an independently obtained live
slot: copy the complete slot before using this command. No personal counts,
names, paths or save hashes are printed. Successful structural/edit checks do
not prove game acceptance, gameplay correctness or cross-version item semantics.
Direct real-slot writing remains unsupported and requires separate approval and
an independently agreed deployment/backup/cloud-sync procedure.

Python callers retain the normal default, or explicitly select the whitelisted
key: `edit_copy(copies, out, quantity, item_key=75002)`. The CLI and Python API
reject missing/ambiguous selected stacks instead of editing the other kind or
creating a new item. Existing normal positional calls remain compatible.

Validation status: the normal 205→316 edit in the separately authorized slot102
was confirmed loadable by the user. Faded quantity editing is covered by owned
synthetic schema/container/CLI/backup/safety tests, but **has not received an
in-game edited-save acceptance test**. Standard feature availability is not a
claim that either kind is safe at all quantities or on every game build.

```sh
vendor/venv/bin/python -B -m unittest discover -s tests -p 'test_hstool*.py' -v
```
