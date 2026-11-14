"""PAZ 数据段提取：先解密（ChaCha20），再按 compression 类型解压。

compression_type：0=none 1=partial-DDS 2=LZ4 3=zlib 4=quicklz。
当前构建出现的是 0/1/2；3/4 未实现（遇到会明确报错，不静默降级）。

partial(1) 有两种载荷：多数条目本身就是"合法 DDS 头 + 首 mip"，直接用；少数是引擎
自定义 LZ 流（首字节 0x01/0x02），走 ``decompress_partial`` 还原。后者移植自
``tools/CrimsonDesertTools/Utils/CompressionUtils.cs``（该工程已随单包化删除）。
"""

from __future__ import annotations

import os
import struct
import concurrent.futures as cf

from .crypto import chacha20
from .pamt import Entry


def require_entry_dependencies(entries) -> None:
    """Fail before spawning workers; missing packages are not corrupt archives."""
    import importlib
    modules = set()
    for entry in entries:
        if entry.compressed and entry.compression_type == 2:
            modules.add('lz4.block')
        if entry.encryption_type == 3:
            modules.add('cryptography.hazmat.primitives.ciphers')
    for module in sorted(modules):
        try:
            importlib.import_module(module)
        except ImportError as error:
            raise RuntimeError(f"Missing HStool dependency {module}; install tools/HStool/requirements.txt in the active Python environment; archive was not audited") from error


class UnsupportedFormat(ValueError):
    """当前实现不支持的压缩/加密类型。"""


def decompress_partial(input_data: bytes, decompressed_size: int) -> bytes:
    """引擎自定义 LZ（compression_type=1 的压缩变体）。

    首字节 0x01 → 3 字节头；0x02 → 9 字节头。随后是"控制位 + token"的混合编码：
    控制位 1 = 匹配段（token 低 2 位区分 3 种距离/长度编码），0 = 字面量。
    """
    if len(input_data) < 3 or input_data[0] not in (0x01, 0x02):
        return input_data
    out = bytearray(decompressed_size)
    in_ptr = 9 if input_data[0] == 0x02 else 3
    out_ptr = 0
    control = 1
    try:
        while out_ptr < decompressed_size:
            if control == 1:
                control = struct.unpack_from("<I", input_data, in_ptr)[0]
                in_ptr += 4
            if control & 1:
                control >>= 1
                token = struct.unpack_from("<I", input_data, in_ptr)[0]
                if (token & 3) == 3:
                    if (token & 0x7F) == 3:
                        distance = token >> 15
                        length = ((token >> 7) & 0xFF) + 3
                        in_ptr += 4
                    else:
                        distance = (token >> 7) & 0x1FFFF
                        length = ((token >> 2) & 0x1F) + 2
                        in_ptr += 3
                elif (token & 3) == 2:
                    distance = struct.unpack_from("<H", input_data, in_ptr)[0] >> 6
                    length = ((token >> 2) & 0xF) + 3
                    in_ptr += 2
                else:
                    distance = (token & 0xFF) >> 2
                    length = 3
                    in_ptr += 1
                for _ in range(length):
                    out[out_ptr] = out[out_ptr - distance]
                    out_ptr += 1
            else:
                control >>= 1
                out[out_ptr] = input_data[in_ptr]
                out_ptr += 1
                in_ptr += 1
    except (IndexError, struct.error):
        # 原实现同样容忍截断：返回已还原的部分
        pass
    return bytes(out)


def decode_entry(entry: Entry) -> tuple[bytes, bool, bool]:
    """读取并还原一条记录，返回 (数据, 是否解密, 是否解压)。"""
    read_size = entry.comp_size if entry.compressed else entry.orig_size
    with open(entry.paz_file, "rb") as f:
        f.seek(entry.offset)
        raw = f.read(read_size)
        if len(raw) != read_size:
            raise ValueError(f"{entry.path or entry.paz_file}: 数据被截断 "
                             f"（要 {read_size} 字节，得 {len(raw)}）")

    decrypted = decompressed = False
    data = raw
    if entry.encrypted:
        if entry.encryption_type != 3:
            raise UnsupportedFormat(f"加密类型 {entry.encryption_type} 未实现：{entry.path}")
        data = chacha20(data, os.path.basename(entry.path))
        decrypted = True

    if entry.compressed:
        ctype = entry.compression_type
        if ctype == 2:
            import lz4.block
            data = lz4.block.decompress(data, uncompressed_size=entry.orig_size)
            decompressed = True
        elif ctype == 3:
            raise UnsupportedFormat(f"zlib 压缩未实现：{entry.path}")
        elif ctype == 4:
            raise UnsupportedFormat(f"quicklz 压缩未实现：{entry.path}")
        elif ctype == 1:
            # partial：多数是"DDS 头 + 首 mip"原样；少数是引擎自定义 LZ 流
            if data[:1] in (b"\x01", b"\x02"):
                data = decompress_partial(data, entry.orig_size)
                decompressed = True
        elif ctype != 0:
            raise UnsupportedFormat(f"压缩类型 {ctype} 未实现：{entry.path}")
    return data, decrypted, decompressed


def extract_entry(entry: Entry, out_dir: str) -> tuple[str, int]:
    """还原并落盘一条记录，返回 (输出路径, 字节数)。"""
    data, _dec, _decomp = decode_entry(entry)
    out_path = os.path.join(out_dir, entry.path.replace("\\", "/"))
    parent = os.path.dirname(out_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(out_path, "wb") as f:
        f.write(data)
    return out_path, len(data)


def extract_all(entries: list[Entry], out_dir: str, *, jobs: int = 8) -> tuple[int, int]:
    """并发提取，返回 (成功数, 失败数)。失败逐条打到 stderr 之外的返回里由调用方展示。"""
    ok = err = 0
    with cf.ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        futures = {pool.submit(extract_entry, e, out_dir): e for e in entries}
        for fut in cf.as_completed(futures):
            entry = futures[fut]
            try:
                fut.result()
                ok += 1
            except Exception as exc:  # noqa: BLE001 —— 逐条失败不应中断整批
                err += 1
                print(f"  ERROR {entry.path}: {exc}")
    return ok, err
