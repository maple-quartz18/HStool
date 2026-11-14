"""Crimson Desert (Pearl Abyss PA engine) toolkit.

统一入口：``python3 -m tools.HStool <domain> <command>``，见 ``__main__.py``。

模块划分：
  crypto  pa_checksum / hashlittle / ChaCha20  —— 全仓唯一实现
  vfs     PAMT 名字块路径解析（legacy + compact 两态）
  pamt    PAMT v2 索引读取
  paz     PAZ 数据段提取（解密 + 解压）
  pathc   meta/0.pathc 纹理注册表
  papgt   包组表与 pamt CRC 链
  analyze_local_shaders  .paair 全量清点、主 MTLB 去重与抽样检查
  inspect_air  metallib 内 LLVM wrapper 提取、AIR 解码与数学证据
  shader 离线子命令  提取、改写、重建、计数审计、FP16候选及离线打包（不部署）
  binary strings  隔离宿主显式加载原生镜像后读取字符串（不附加游戏）

格式依据：Ratty123/CDMW-Full（MIT，跟版维护）。本包是全仓唯一的 Crimson Desert 工具实现；
2026-11-07 之前的 C# 工程 CrimsonDesertTools 已删除（打包路线被 papgt 认证堵死），
其 partial-LZ 解码已移植到 ``paz.decompress_partial``。
"""

import sys

if sys.version_info < (3, 10):
    raise RuntimeError("HStool requires Python3.10+; use a venv with tools/HStool/requirements.txt (Apple system Python3.9 is unsupported)")

__all__ = ["crypto", "vfs", "pamt", "paz", "pathc", "papgt",
           "analyze_local_shaders", "inspect_air"]
