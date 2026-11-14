# 全量fast-math改写复核（2026-11-10）

用户要求只报告，**未修改现有10261项替换包或默认启动配置**，未启动游戏。
`tools/cd_plugin/audit_fastmath_changes.py`以8个CPU worker逐库读取已保留的control/fast
LLVM AIR文本，逐字节比较；对成功批次的每个IR文件与原accepted checkpoint SHA核对，
并核对重链metallib SHA与原批次报告、manifest SHA/大小。

## 统计

| 口径 | 有文本变化 | 完全一致 | 不可比较 |
| --- | ---: | ---: | ---: |
| 本地唯一库10,605 | 10,260 | 344 | 1 |
| 当前manifest 10,261 | **10,260** | **1** | 0 |

- 成功库10,604个：已比较所有模块；344个完全一致库的control/fast重链metallib也全部
  字节一致。343个本来不在当前包；唯一多打包的是游戏独立`default.metallib`，原SHA
  `36191ff9dae8968249c669b67eacb1bdfd5037d33e58d21898b4c3fc567ff791`，22模块全一致。
- 共读取10,733个模块（包括唯一失败库已生成的1个不完整模块记录）；成功库所有IR
  通过原checkpoint文件哈希核对，全部manifest项都在报告内，manifest与fast重链库一致。
- 唯一不可比较库是原批次AIR2.5拒绝项`31f980e58dba33305b8a3576617125032b97042f2b1cfd046d48751e64ce7c79`：
  原批没有control/fast成对产物，不能把它纳入344。先前独立macOS13目标实验显示规则
  未改其文本、库加载和compute PSO成功，但不并入本次全量逐对统计。
- 10,260是**重写前/后IR文本不同**的库数，不是执行覆盖、功能正确、性能提升或最终
  GPU ISA不同的证明。链接优化可能改变不同标志的最终表现。

证据：`build/cd-fastmath-audit-verified-20261110/{report,summary}.json`；原批未修改。

## 后续工具计数已修复

`batch_rebuild_air.py`的`rewrite_fast_math`把已有`fast`保持原样，**只数标志真正改变的
指令**；另报`already_fast`、`expected_fast_instruction_count`。结果校验比较的是完整
pre-link fast总数而不是新增变更数，避免把旧fast误判丢失；仍保留链接优化delta与显式
`--allow-link-optimization`。`package_fastmath.py`支持新字段，旧报告沿用原校验规则。

测试：已有fast、部分标志、无标志、幂等及包装预期fast数共3项通过；原多进程/断点
4项通过。单独重跑真实22模块默认库：`changes=0`、`already_fast=1`、输出包0项，
说明新规则不会重复把它算为新增改写；独立输出在`build/cd-fastmath-count-fix-default-20261110/`。
源码/工具身份改变后旧批目录的`--resume`按既有防护会拒绝，应使用新输出目录，不要
覆盖历史结果。现有包未重建。

## 移除评估

建议未来新包排除这唯一零差异条目，但**本次不执行删除、修改manifest或切换默认包**。
好处最多是免去它若经data替换时的一次额外文件加载/重链库替换、减少其替换文件体积；
这次游戏实际从file路径加载它，当前file不替换，所以**本次游戏路径不存在可证明的
速度收益**。若将来该库从data加载，移除会改变所加载库字节和系统缓存行为；两套重链
输出相同仍不保证与原metallib在所有上下文行为一致，必须单独评估并保持回退。
