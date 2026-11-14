"""HStool 命令行入口。

    python3 -m tools.HStool archive list   <pamt> [--stats] [--filter PATTERN]
    python3 -m tools.HStool archive get    <pamt> <entry|glob> [-o OUT]
    python3 -m tools.HStool archive unpack <pamt> [-o OUT] [--filter PATTERN] [--jobs N]
    python3 -m tools.HStool pathc  dump    <pathc> [--pamt PAMT ...] [--sample N]
    python3 -m tools.HStool pathc  check   <pathc> [--pamt PAMT ...]
    python3 -m tools.HStool doctor         <packages_root>
    python3 -m tools.HStool shader analyze <pamt> --out OUT [--jobs N] [--resume]
    python3 -m tools.HStool shader inspect <metallib|directory> --out OUT
    python3 -m tools.HStool shader rebuild <report> --out OUT [--jobs N] [--resume]
    python3 -m tools.HStool binary strings <image> --out OUT
    python3 -m tools.HStool save inspect <save.save|lobby.save>
    python3 -m tools.HStool save check   <save.save|lobby.save>
    python3 -m tools.HStool save roundtrip <copied-slot> --out <new-directory>
    python3 -m tools.HStool save set-artifacts <copied-slot> [--kind normal|faded] --quantity N --out <new-directory>
"""

from __future__ import annotations

import argparse
import fnmatch
import os
import sys
import time

from . import pamt as pamt_mod
from . import papgt as papgt_mod
from . import pathc as pathc_mod
from . import paz as paz_mod


def _filter(entries, pattern: str):
    pattern = pattern.lower()
    return [
        e for e in entries
        if fnmatch.fnmatch(e.path.lower(), pattern)
        or fnmatch.fnmatch(os.path.basename(e.path).lower(), pattern)
        or pattern in e.path.lower()
    ]


# ── archive ─────────────────────────────────────────────────────────────
def cmd_archive(args) -> int:
    index = pamt_mod.parse_pamt(args.pamt, paz_dir=args.paz_dir)
    entries = index.entries

    if args.archive_cmd == "list":
        if args.filter:
            entries = _filter(entries, args.filter)
        if args.stats:
            lz4 = sum(1 for e in entries if e.compressed and e.compression_type == 2)
            enc = sum(1 for e in entries if e.encrypted)
            stored = sum(e.comp_size for e in entries)
            orig = sum(e.orig_size for e in entries)
            print(f"pamt={index.path}")
            print(f"  vfs={index.compact and 'compact' or 'legacy'} "
                  f"paz={index.paz_count} folders={index.folder_count:,} "
                  f"entries={len(entries):,}")
            print(f"  lz4={lz4:,} encrypted={enc:,}")
            print(f"  stored={stored:,}B ({stored / 2**20:.1f}MB) "
                  f"orig={orig:,}B ({orig / 2**20:.1f}MB)")
            return 0
        for e in entries:
            tag = {0: "raw", 1: "part", 2: "LZ4", 3: "zlib", 4: "qlz"}.get(
                e.compression_type, f"c{e.compression_type}")
            enc = {0: "   ", 3: "C20"}.get(e.encryption_type, f"e{e.encryption_type}")
            print(f"[{tag:>4}][{enc}] {e.comp_size:>10,}->{e.orig_size:<10,} "
                  f"paz#{e.paz_index} @0x{e.offset:08X} {e.path}")
        print(f"\n{len(entries):,} entries")
        return 0

    if args.archive_cmd == "get":
        hits = [e for e in entries if e.path.lower() == args.entry.lower()] \
            or _filter(entries, args.entry)
        if not hits:
            print(f"没有匹配条目：{args.entry}", file=sys.stderr)
            return 2
        out_path, size = paz_mod.extract_entry(hits[0], args.output)
        print(f"[+] {out_path} ({size:,}B)")
        return 0

    if args.filter:
        entries = _filter(entries, args.filter)
    if not entries:
        print("没有匹配条目", file=sys.stderr)
        return 2
    print(f"提取 {len(entries):,} 条 -> {args.output}/")
    started = time.monotonic()
    ok, err = paz_mod.extract_all(entries, args.output, jobs=args.jobs)
    print(f"完成：成功 {ok:,} / 失败 {err:,}，用时 {time.monotonic() - started:.1f}s")
    return 0 if err == 0 else 1


# ── pathc ───────────────────────────────────────────────────────────────
def _pathc_cross_check(table, pamt_paths: list[str], sample: int) -> int:
    """用 PAMT 里的 .dds 路径反查注册表，返回缺失条目数。"""
    known: dict[int, str] = {}
    total = 0
    for pf in pamt_paths:
        for e in pamt_mod.parse_pamt(pf).entries:
            if e.path.lower().endswith(".dds"):
                total += 1
                known.setdefault(_checksum_of(e.path), e.path)
    keys = set(table.checksums)
    hits = sum(1 for ck in keys if ck in known)
    missing = [p for ck, p in known.items() if ck not in keys]
    print(f"交叉对照：pamt 中 .dds {total:,} 条，checksum 命中 {hits:,}")
    if missing:
        print(f"注册表缺失（游戏会画占位图）：{len(missing):,}")
        for p in missing[:sample]:
            print(f"  {p}")
    return len(missing)


def _checksum_of(path: str) -> int:
    from .crypto import pa_checksum
    return pa_checksum(b"/" + path.encode())


def cmd_pathc(args) -> int:
    table = pathc_mod.parse_pathc(args.pathc)
    if args.pathc_cmd == "dump":
        shapes: dict[tuple[int, int, str, int] | None, int] = {}
        for header in table.headers:
            shape = pathc_mod.dds_shape(header)
            shapes[shape] = shapes.get(shape, 0) + 1
        print(f"headers={len(table.headers):,} entries={len(table.entries):,} "
              f"collisions={len(table.collisions)} names={len(table.names)}")
        print(f"布局：消耗 {table.consumed:,}B / 文件 {table.file_size:,}B "
              f"({'闭合' if table.layout_closed() else '不闭合'})")
        print("最大的共享 DDS 头形状（宽×高 fourcc mip 数）：")
        for shape, count in sorted(shapes.items(), key=lambda kv: -kv[1])[:8]:
            if shape is None:
                print(f"  <非 DDS 头> × {count}")
            else:
                print(f"  {shape[0]}×{shape[1]} {shape[2]} mips={shape[3]} × {count}")
        for i, (_off, header_index, _unk, _infos) in enumerate(table.collisions[:8]):
            name = table.names[i] if i < len(table.names) else "?"
            print(f"  collision[{i}] header={header_index} {name}")
        if args.pamt:
            _pathc_cross_check(table, args.pamt, args.sample)
        return 0

    # check：只做结构判定，返回码即结论
    problems: list[str] = []
    if not table.layout_closed():
        problems.append(f"布局未闭合：消耗 {table.consumed:,} != 文件 {table.file_size:,}")
    if not table.strictly_ascending():
        problems.append("checksum 表不是严格升序（二分查找会失效）")
    if len(set(table.checksums)) != len(table.entries):
        problems.append("checksum 存在重复")
    bad_header = sum(1 for h in table.headers if pathc_mod.dds_shape(h) is None)
    if bad_header:
        problems.append(f"{bad_header} 个共享头不是合法 DDS 头")
    if len(table.names) != len(table.collisions):
        problems.append(f"冲突名数量 {len(table.names)} != 冲突行 {len(table.collisions)}")
    if args.pamt:
        missing = _pathc_cross_check(table, args.pamt, args.sample)
        if missing:
            problems.append(f"{missing:,} 条 pamt 纹理未注册")
    for message in problems:
        print(f"  ✗ {message}")
    if not problems:
        print(f"  ✓ pathc 结构正常（{len(table.entries):,} 条，"
              f"{len(table.headers):,} 个共享头）")
    return 0 if not problems else 1


# ── papgt ───────────────────────────────────────────────────────────────
def _papgt_cross_check(table, packages_root: str) -> tuple[int, int, list[str]]:
    """每组的 pamt_crc 必须等于该组 0.pamt 的 header_crc。"""
    ok = bad = 0
    missing: list[str] = []
    for g in table.groups:
        pamt_path = os.path.join(packages_root, g.name, "0.pamt")
        if not os.path.exists(pamt_path):
            missing.append(g.name)
            continue
        if pamt_mod.parse_pamt(pamt_path, resolve_paths=False).header_crc == g.pamt_crc:
            ok += 1
        else:
            bad += 1
            print(f"  ✗ {g.name}: papgt=0x{g.pamt_crc:08X} 与 pamt 头不一致")
    return ok, bad, missing


def cmd_papgt(args) -> int:
    table = papgt_mod.parse_papgt(args.papgt)
    packages_root = args.packages or os.path.dirname(os.path.dirname(os.path.abspath(args.papgt)))
    if args.papgt_cmd == "dump":
        print(f"布局={table.layout} 组数={len(table.groups)} "
              f"名字块={table.table_size}B 尾块={len(table.trailer)}B "
              f"认证={table.authenticated} 可写={table.writable}")
        for g in table.groups:
            print(f"  {g.name}  [{g.languages:<18}] pamt_crc=0x{g.pamt_crc:08X}")
        if table.authenticated:
            print("\n注意：compact 布局由游戏认证，改动内容会导致整表拒绝加载（见模块文档）。")
        return 0

    problems: list[str] = []
    if table.serialize() != open(args.papgt, "rb").read():
        problems.append("重拼字节与原文不同（解析字段有误）")
    ok, bad, missing = _papgt_cross_check(table, packages_root)
    print(f"  pamt CRC 一致 {ok} / 不一致 {bad} / 目录无 pamt {len(missing)}"
          + (f"（{', '.join(missing[:6])}）" if missing else ""))
    if bad:
        problems.append(f"{bad} 个组的 pamt_crc 与对应 pamt 头不符")
    for message in problems:
        print(f"  ✗ {message}")
    if not problems:
        print(f"  ✓ papgt 结构正常（{table.layout}，{len(table.groups)} 组）")
    return 0 if not problems else 1


# ── doctor ──────────────────────────────────────────────────────────────
def cmd_doctor(args) -> int:
    if getattr(args, 'report', None):
        from . import compatibility
        return compatibility.run(args)
    root = args.packages_root
    problems: list[str] = []
    started = time.monotonic()

    pamt_paths = pamt_mod.discover_pamt_files(root)
    print(f"[1/3] PAMT 索引（{len(pamt_paths)} 个）")
    for path in pamt_paths:
        label = os.path.relpath(path, root)
        try:
            index = pamt_mod.parse_pamt(path, resolve_paths=False)
        except Exception as exc:  # noqa: BLE001
            problems.append(f"{label}: 解析失败 — {exc}")
            print(f"  ✗ {label}: 解析失败 — {exc}")
            continue
        issues = []
        if not index.crc_ok():
            issues.append("头 CRC 不匹配")
        if index.consumed != index.file_size:
            issues.append(f"布局未闭合（{index.consumed:,}/{index.file_size:,}）")
        missing_paz = [pid for pid in index.paz_ids
                       if not os.path.exists(os.path.join(os.path.dirname(path), f"{pid}.paz"))]
        if missing_paz:
            issues.append(f"缺 PAZ 文件 {missing_paz[:5]}")
        if index.file_count != len(index.entries):
            issues.append(f"记录数 {index.file_count} != 实解 {len(index.entries)}")
        if issues:
            problems.extend(f"{label}: {m}" for m in issues)
            print(f"  ✗ {label}: " + "；".join(issues))
        else:
            print(f"  ✓ {label}: vfs={index.compact and 'compact' or 'legacy'} "
                  f"paz={index.paz_count} entries={index.file_count:,}")

    print("[2/3] 纹理注册表 meta/0.pathc")
    pathc_path = os.path.join(root, "meta", "0.pathc")
    if not os.path.exists(pathc_path):
        problems.append("meta/0.pathc 不存在")
        print("  ✗ meta/0.pathc 不存在")
    else:
        try:
            table = pathc_mod.parse_pathc(pathc_path)
            issues = []
            if not table.layout_closed():
                issues.append(f"布局未闭合（{table.consumed:,}/{table.file_size:,}）")
            if not table.strictly_ascending():
                issues.append("checksum 非严格升序")
            if len(table.names) != len(table.collisions):
                issues.append(f"冲突名 {len(table.names)} != 冲突行 {len(table.collisions)}")
            if issues:
                problems.extend(f"meta/0.pathc: {m}" for m in issues)
                print("  ✗ meta/0.pathc: " + "；".join(issues))
            else:
                print(f"  ✓ meta/0.pathc: {len(table.entries):,} 条 / "
                      f"{len(table.headers):,} 个共享头 / {len(table.collisions)} 冲突")
        except Exception as exc:  # noqa: BLE001
            problems.append(f"meta/0.pathc: 解析失败 — {exc}")
            print(f"  ✗ meta/0.pathc: 解析失败 — {exc}")

    print("[3/3] 包组表 meta/0.papgt")
    papgt_path = os.path.join(root, "meta", "0.papgt")
    if not os.path.exists(papgt_path):
        problems.append("meta/0.papgt 不存在")
        print("  ✗ meta/0.papgt 不存在")
    else:
        try:
            table = papgt_mod.parse_papgt(papgt_path)
            issues = []
            if table.serialize() != open(papgt_path, "rb").read():
                issues.append("重拼字节与原文不同")
            checked_ok, checked_bad, missing = _papgt_cross_check(table, root)
            if checked_bad:
                issues.append(f"{checked_bad} 个组的 pamt_crc 与 pamt 头不符")
            if issues:
                problems.extend(f"meta/0.papgt: {m}" for m in issues)
                print("  ✗ meta/0.papgt: " + "；".join(issues))
            else:
                print(f"  ✓ meta/0.papgt: {table.layout} 布局 / {len(table.groups)} 组 / "
                      f"pamt CRC 一致 {checked_ok}"
                      + (f" / 目录无 pamt {len(missing)}" if missing else "")
                      + (f" / 认证=是（不可写）" if table.authenticated else " / 认证=否（可写）"))
        except Exception as exc:  # noqa: BLE001
            problems.append(f"meta/0.papgt: 解析失败 — {exc}")
            print(f"  ✗ meta/0.papgt: 解析失败 — {exc}")

    for name in ("0.papk", "0.paver"):
        candidate = os.path.join(root, "meta", name)
        if os.path.exists(candidate):
            print(f"  - meta/{name}: {os.path.getsize(candidate):,}B，未解析（尾部是 pa_checksum）")
        else:
            print(f"  - meta/{name}: 不存在")

    elapsed = time.monotonic() - started
    print()
    if problems:
        print(f"自检失败（{len(problems)} 项，{elapsed:.1f}s）：")
        for message in problems:
            print(f"  - {message}")
        return 1
    print(f"自检通过：{len(pamt_paths)} 个 PAMT + pathc + papgt（{elapsed:.1f}s）")
    return 0


# ── argparse ────────────────────────────────────────────────────────────
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="HStool", description="Crimson Desert 档案工具（PAMT v2）",
                                     epilog="帮助参数：-h / -help / --help；各子命令也支持。")
    domains = parser.add_subparsers(dest="domain", required=True)

    save = domains.add_parser("save", help="SAVE v2/PARC 检查与隔离副本工具，不写真实槽位",
                             description="SAVE v2 检查、副本往返及普通/褪色阿比斯神器数量编辑。",
                             epilog="数量编辑：set-artifacts --kind normal（普通75001）或 --kind faded（褪色75002）；"
                                    "仅修改完整槽位副本中的已有物品，输出全新目录及完整备份，不写真实槽位。帮助：-h / -help / --help。")
    subs = save.add_subparsers(dest="save_cmd", required=True)
    for command in ("inspect", "check"):
        p = subs.add_parser(command, help="完整验证，仅输出结构汇总/通过状态")
        p.add_argument("file", help="单个 save.save 或 lobby.save；不自动读取相邻文件")
    p = subs.add_parser("roundtrip", help="仅隔离副本对原内容重编码；拒绝真实槽位及覆盖")
    p.add_argument("copies", help="包含 save.save 和 lobby.save 的隔离副本目录")
    p.add_argument("--out", required=True, help="全新输出目录，父目录须已存在")
    p = subs.add_parser("set-artifacts", help="修改副本中已有普通/褪色阿比斯神器数量，附完整槽位备份",
                        description="设置已有普通阿比斯神器（75001）或褪色阿比斯神器（75002）的目标数量。",
                        epilog="数量是绝对目标，不是增加量；省略 --kind 默认普通神器。只编辑隔离副本，"
                               "输出 backup/ 完整备份和 edited/ 修改副本；拒绝真实槽位、已有输出、"
                               "缺失/多堆叠目标，不新增物品，不支持封印神器。褪色神器尚未游戏读档验收。帮助：-h / -help / --help。")
    p.add_argument("copies", help="已复制的完整槽位目录；禁止真实槽位")
    p.add_argument("--kind", choices=("normal", "faded"), default="normal",
                   help="normal=普通75001（默认，兼容旧命令）；faded=褪色75002；不支持封印神器")
    p.add_argument("--quantity", required=True, type=int, help="目标数量 1..999999999；不新增物品")
    p.add_argument("--out", required=True, help="全新输出目录，含 backup/ 与 edited/")

    from . import _offline_cli
    _offline_cli.register(subs, 'save')

    archive = domains.add_parser("archive", help="PAMT/PAZ 读取与提取")
    subs = archive.add_subparsers(dest="archive_cmd", required=True)

    p = subs.add_parser("list", help="列出条目")
    p.add_argument("pamt")
    p.add_argument("--paz-dir", help="默认与 .pamt 同目录")
    p.add_argument("--filter", help="glob 或子串，匹配完整路径/文件名")
    p.add_argument("--stats", action="store_true", help="只输出汇总")

    p = subs.add_parser("get", help="提取单条")
    p.add_argument("pamt")
    p.add_argument("entry", help="完整路径、glob 或子串")
    p.add_argument("-o", "--output", default="paz-out")
    p.add_argument("--paz-dir")

    p = subs.add_parser("unpack", help="批量提取")
    p.add_argument("pamt")
    p.add_argument("-o", "--output", default="paz-out")
    p.add_argument("--filter")
    p.add_argument("--jobs", type=int, default=8)
    p.add_argument("--paz-dir")

    pathc = domains.add_parser("pathc", help="纹理注册表")
    subs = pathc.add_subparsers(dest="pathc_cmd", required=True)
    p = subs.add_parser("dump", help="打印结构与交叉对照")
    p.add_argument("pathc")
    p.add_argument("--pamt", nargs="*", default=[], help="用这些 PAMT 的 .dds 路径交叉对照")
    p.add_argument("--sample", type=int, default=10)
    p = subs.add_parser("check", help="只做结构判定（返回码即结论）")
    p.add_argument("pathc")
    p.add_argument("--pamt", nargs="*", default=[])
    p.add_argument("--sample", type=int, default=10)

    papgt = domains.add_parser("papgt", help="包组表")
    subs = papgt.add_subparsers(dest="papgt_cmd", required=True)
    p = subs.add_parser("dump", help="列出所有组及其 pamt_crc")
    p.add_argument("papgt")
    p.add_argument("--packages", help="默认由 papgt 路径推 packages 根")
    p = subs.add_parser("check", help="结构与 pamt CRC 链校验（返回码即结论）")
    p.add_argument("papgt")
    p.add_argument("--packages")

    doctor = domains.add_parser("doctor", help="全库自检：PAMT CRC + pathc 闭合 + papgt 链")
    doctor.add_argument("packages_root", help="游戏的 packages 目录")
    doctor.add_argument("--report", help="写全新JSON兼容报告，含Steam build/主程序与索引SHA；不改游戏")
    doctor.add_argument("--jobs", type=int, default=8, help="--report模式的CPU进程数1..32，默认8")

    shader = domains.add_parser("shader", help="只读 .paair 清点与 Metal AIR 检查")
    subs = shader.add_subparsers(dest="shader_cmd", required=True)
    from . import analyze_local_shaders, inspect_air
    from . import _offline_cli
    p = subs.add_parser("analyze", help="清点 PAMT 中的 .paair，按 SHA 去重并抽样解码")
    analyze_local_shaders.add_arguments(p)
    p.set_defaults(shader_handler=analyze_local_shaders.run)
    p = subs.add_parser("inspect", help="提取 metallib 内 AIR，记录解码与数学标志证据")
    inspect_air.add_arguments(p)
    p.set_defaults(shader_handler=inspect_air.run)
    _offline_cli.register(subs, 'shader')

    binary = domains.add_parser("binary", help="游戏外二进制镜像工具")
    subs = binary.add_subparsers(dest="binary_cmd", required=True)
    _offline_cli.register(subs, 'binary')

    data = domains.add_parser("data", help="离线游戏数据表关联研究（不写游戏或存档）")
    subs = data.add_subparsers(dest="data_cmd", required=True)
    _offline_cli.register(subs, 'data')

    return parser


def main(argv: list[str] | None = None) -> int:
    from ._offline_cli import dispatch
    argv = list(sys.argv[1:] if argv is None else argv)
    # Accept the requested single-dash help spelling, including delegated tools.
    # Preserve literal filenames/arguments after the standard '--' separator.
    for index, value in enumerate(argv):
        if value == "--":
            break
        if value == "-help":
            argv[index] = "--help"
    delegated, result = dispatch(argv)
    if delegated:
        return result or 0
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.domain == "save":
        if args.save_cmd == "set-artifacts":
            from . import save_artifacts
            return save_artifacts.run(args)
        if args.save_cmd == "roundtrip":
            from . import save_roundtrip
            return save_roundtrip.run(args)
        from . import save
        return save.run(args)
    if args.domain == "archive":
        return cmd_archive(args)
    if args.domain == "pathc":
        return cmd_pathc(args)
    if args.domain == "papgt":
        return cmd_papgt(args)
    if args.domain == "shader":
        return args.shader_handler(args, parser)
    return cmd_doctor(args)


if __name__ == "__main__":
    raise SystemExit(main())
