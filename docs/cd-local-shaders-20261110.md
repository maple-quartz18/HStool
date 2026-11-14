# 本地 shader 包只读分析（2026-11-10）

后续工具升级：[CPU多核与断点续跑](cd-shader-multicore-resume-20261110.md)。
本页记录原始分析结果；新多核版已验证相同清点/抽样结果。

按 AGENTS §9.4 / §9.7 使用 HStool，而非继续等待游戏运行时捕获。
脚本 `tools/cd_plugin/analyze_local_shaders.py`，使用 vendor/venv Python；无游戏文件修改。

## 全量清点

对象 `Crimson Desert/packages/0017/0.pamt` + `0.paz`。
PAMT CRC 和布局通过，SHA-256：
`23da94e169d95a961fed2e3f75c0158d578d7a20687ea5f0580d5de6c2d9ed35`。

- `.paair`：28317；`.pareflect`：24424。
- 28080条找到主MTLB，并通过外层长度及MTLB自身长度校验。
- 主库按SHA去重 **10590个**；之前运行时捕获的64个原库哈希 **64/64全部匹配**。
- 另237条为PA type=2、无独立MTLB，已记 `non-standalone.json`，内容用途尚未解析，
  不称损坏，不做盲目重组。
- 校验失败0条；上述主库长度累计814363684B（含重复，未全部落盘）。
- 28080个主库的有效LLVM wrapper数量：27729个含1个，323个含2个，28个含4个。
  因此扩包工具必须考虑多模块/辅助阶段，不能全按单kernel处理。

**10590是本次每条取首个主MTLB的去重数，不是已证明穷尽所有嵌套库。**
部分PA尾部远大于4B（如type6尾部30796B），尚未完整解析；不能直接丢弃整个PA尾部
后把结果当全资产功能等价替代品。运行时按精确MTLB哈希替换，与修改PA资产是不同路径。

## 修正文档里的PA头

此前§9.7“20B头”错误。type5实例为6个u32共24B，最后一个u32为库字节数；
随后MTLB，再有尾部数据。全量发现：

| PA type | 主MTLB偏移 |
| --- | ---: |
| 0 | 25 |
| 1 | 61 |
| 2（含MTLB的28条） | 33 |
| 3 | 37 |
| 4 | 8 |
| 5 | 24 |
| 6 | 8 |
| 7 | 40 |
| 8 | 28 |

每条读取MTLB前4B的长度，再核对MTLB内部u64文件长度，且所有读取不得越PA条目边界。
不按固定偏移、不包含额外尾部。此前探索输出目录（无后缀、v2、v3）不作为最终证据，
以 **`build/cd-local-shaders-20261110-final/`** 为准。

## 128个去重库的确定性抽样AIR检查

按SHA排序等距取128个，不是随机统计样本，也不是GPU热点样本。
只保存这128个库及其解码结果，避免重复落盘整个~0.8GB库集合。

- 129个AIR模块，全部成功解码；普通阶段元数据：compute55、fragment56、vertex13，
  另有细分曲面辅助阶段，不强行归类为普通三阶段。
- 125/128个库含 `reassoc nsz arcp contract afn`，3个没有匹配的math证据。
- 1个库**原本已有完整fast和`air.compile.fast_math_enable`元数据**，它同时也含部分标志，
  因而与上面的125存在重叠，不能把计数直接相加。
- 原生完整fast样本哈希：
  `890a98f6091989743af616fa0a08434c5767a713482cedaa820a1d521e2922c5`。
  入口/辅助函数包括 `irconverter_hull_shader`、`irconverter_tessellator`；
  实际指令包括 `fcmp fast ole`。属于细分曲面辅助路径，不能据此说所有游戏逻辑都完整fast。
- 无nnan/ninf独立拼写不等于未包含这些许可：LLVM `fast`已包含它们。

本地包存在不等于游戏当前场景实际使用。抽样标志不能外推其余10462个库。
本轮未编译全部10590库，未部署新增替换库，现有49库运行时包不变。

## 下一步扩大fast-math

无需再进图采样，可以按inventory中的PA路径和偏移懒提取原始MTLB，按原库SHA做扩包。
应先处理普通compute/vertex/fragment，再单列mesh/object/tess辅助库，保留多模块布局；
每批Apple LLVM重组、重新解码和Metal验收。还须处理manifest当前1024条上限，不能
悄悄截断成1024后声称全库覆盖。仅分析本地包的本轮请求不自动授权部署全部库。

证据：`summary.json`、`inventory.json`、`non-standalone.json`、`sample-report.json`、
`sample/*.ll`，均在最终输出目录。未调用Instruments，无新增ktrace垃圾。
