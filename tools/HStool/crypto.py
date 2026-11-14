"""校验和与对称加密的唯一实现。

两种派生共用 Bob Jenkins lookup3 的混合轮，只有初值不同：

  pa_checksum   初值 0xDEBA1DCD，尾部零填充不掩码  → PAMT 头 CRC、PAPGT CRC、
                纹理注册表键、PAMT folder hash
  hashlittle    初值调用方给（本引擎用 0x000C5EDE），按字节递增尾部 → ChaCha20 的 key/IV

等价性已实测：C# 参考实现用 ``(uint)length - 0x2145E233``（≡ length + 0xDEBA1DCD），
最终混合写法不同但输出逐位相同，所以全仓只保留这一份。
"""

from __future__ import annotations

import os
import struct

# ChaCha20 key/IV 派生常量（条目 basename 小写后作输入）
CHACHA20_HASH_INITVAL = 0x000C5EDE
CHACHA20_IV_XOR = 0x60616263
CHACHA20_XOR_DELTAS = (
    0x00000000, 0x0A0A0A0A, 0x0C0C0C0C, 0x06060606,
    0x0E0E0E0E, 0x0A0A0A0A, 0x06060606, 0x02020202,
)

# pa_checksum 的初值偏移
PA_LEN_SEED = 0xDEBA1DCD

_M32 = 0xFFFFFFFF


def _rot(v: int, k: int) -> int:
    v &= _M32
    return ((v << k) | (v >> (32 - k))) & _M32


def _mix(a: int, b: int, c: int) -> tuple[int, int, int]:
    """lookup3 的主混合轮（12 字节一块），返回新状态。"""
    a = (a - c) & _M32; a ^= _rot(c, 4);  c = (c + b) & _M32
    b = (b - a) & _M32; b ^= _rot(a, 6);  a = (a + c) & _M32
    c = (c - b) & _M32; c ^= _rot(b, 8);  b = (b + a) & _M32
    a = (a - c) & _M32; a ^= _rot(c, 16); c = (c + b) & _M32
    b = (b - a) & _M32; b ^= _rot(a, 19); a = (a + c) & _M32
    c = (c - b) & _M32; c ^= _rot(b, 4);  b = (b + a) & _M32
    return a, b, c


def _final(a: int, b: int, c: int) -> int:
    c = ((c ^ b) - _rot(b, 14)) & _M32
    a = ((a ^ c) - _rot(c, 11)) & _M32
    b = ((b ^ a) - _rot(a, 25)) & _M32
    c = ((c ^ b) - _rot(b, 16)) & _M32
    a = ((a ^ c) - _rot(c, 4)) & _M32
    b = ((b ^ a) - _rot(a, 14)) & _M32
    c = ((c ^ b) - _rot(b, 24)) & _M32
    return c


def pa_checksum(data: bytes) -> int:
    """PA 引擎完整性校验：PAMT 头、PAPGT、纹理注册表键、folder hash。"""
    data = bytes(data)
    length = remaining = len(data)
    a = b = c = (length + PA_LEN_SEED) & _M32
    off = 0
    unpack = struct.unpack_from
    while remaining > 12:
        a = (a + unpack("<I", data, off)[0]) & _M32
        b = (b + unpack("<I", data, off + 4)[0]) & _M32
        c = (c + unpack("<I", data, off + 8)[0]) & _M32
        a, b, c = _mix(a, b, c)
        off += 12
        remaining -= 12
    if remaining == 0:
        return c
    # 尾部：零填充到 12 字节后原样相加（不按长度掩码）
    tail = data[off:] + b"\x00" * (12 - remaining)
    a = (a + unpack("<I", tail, 0)[0]) & _M32
    b = (b + unpack("<I", tail, 4)[0]) & _M32
    c = (c + unpack("<I", tail, 8)[0]) & _M32
    return _final(a, b, c)


def hashlittle(data: bytes, initval: int) -> int:
    """lookup3 hashlittle：尾部按字节数递增，用作密钥派生。"""
    data = bytes(data)
    length = remaining = len(data)
    a = b = c = (0xDEADBEEF + length + initval) & _M32
    off = 0
    unpack = struct.unpack_from
    while remaining > 12:
        a = (a + unpack("<I", data, off)[0]) & _M32
        b = (b + unpack("<I", data, off + 4)[0]) & _M32
        c = (c + unpack("<I", data, off + 8)[0]) & _M32
        a, b, c = _mix(a, b, c)
        off += 12
        remaining -= 12
    if remaining == 0:
        return c
    tail = bytes(data[off:off + 12]) + b"\x00" * (12 - min(remaining, 12))
    if remaining >= 12:
        c = (c + unpack("<I", tail, 8)[0]) & _M32
    elif remaining >= 9:
        c = (c + (unpack("<I", tail, 8)[0] & (_M32 >> (8 * (12 - remaining))))) & _M32
    if remaining >= 8:
        b = (b + unpack("<I", tail, 4)[0]) & _M32
    elif remaining >= 5:
        b = (b + (unpack("<I", tail, 4)[0] & (_M32 >> (8 * (8 - remaining))))) & _M32
    if remaining >= 4:
        a = (a + unpack("<I", tail, 0)[0]) & _M32
    elif remaining >= 1:
        a = (a + (unpack("<I", tail, 0)[0] & (_M32 >> (8 * (4 - remaining))))) & _M32
    return _final(a, b, c)


def derive_key_iv(filename: str) -> tuple[bytes, bytes]:
    """条目 basename（小写）→ (32 字节 ChaCha20 key, 16 字节 IV)。"""
    seed = hashlittle(os.path.basename(filename).lower().encode(), CHACHA20_HASH_INITVAL)
    iv = struct.pack("<IIII", seed, seed, seed, seed)
    key = b"".join(struct.pack("<I", (seed ^ CHACHA20_IV_XOR) ^ d) for d in CHACHA20_XOR_DELTAS)
    return key, iv


def chacha20(data: bytes, filename: str) -> bytes:
    """按文件名派生密钥做 ChaCha20 变换（加密解密同一操作）。"""
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms

    key, iv = derive_key_iv(filename)
    nonce = iv[0:4] + iv[4:16]  # cryptography>=45 需要 16 字节：[4B 计数器][12B nonce]
    cipher = Cipher(algorithms.ChaCha20(key, nonce), mode=None)
    return cipher.decryptor().update(data)
