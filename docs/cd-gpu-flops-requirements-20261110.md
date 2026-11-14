# Crimson Desert GPU浮点算力需求：配置等级不等于实测吞吐

后续本机测试：[M6频率表与纯FP32 FMA实测](m6-fp32-fma-measurement-20261110.md)：
最高表列档位1735MHz，管理员powermetrics也实测达到1735MHz，短时普通FP32 FMA约5.2TFLOPS。

2026-11-10。仅资料与已有证据研究，未启动游戏、未改配置、未采集GPU帧。

## 可确认的硬件等级

Steam当前配置：最低GTX1060/RX5500XT，推荐RTX2080/RX6700XT。
其典型桌面版本的标称FP32峰值分别约4.4/5.2/10.1/13.2 TFLOPS。
这里是显卡规格，不是游戏实际执行的FLOP/s，也不是跨架构通用的最低门槛。
1060具体版本、频率与非公版可影响数字。

来源：
- https://help.steampowered.com/en/wizard/HelpWithGameTechnicalIssue?appid=3321460
- https://www.geeks3d.com/20140305/amd-radeon-and-nvidia-geforce-fp32-fp64-gflops-table-computing/
- 官方性能公告：https://crimsondesert.pearlabyss.com/en-us/News/Notice/Detail?_boardNo=62

官方公告性能表为图片；第三方转录将PC最低对应900p内部升至1080p/30，
推荐对应Medium 1080p/60或4K/30。不能将不同预设按像素量直接归一化成FLOPs。
公告于2026-03-10发布，不保证当前DLC构建的每个场景都达到这些目标。

Mac的Steam最低M2 Pro/M3/M4，推荐M3 Pro/M4 Pro/M5，内存16GB。
官方“For this Mac”会按机型改变设置和分辨率，故这些型号也不是同负载算力横评。
macOS26性能目标含MetalFX超分/插帧，显示60FPS不能作为60个完整渲染帧计。

## 本地证据边界

历史探针观察到960x540→1920x1080的MetalFX时域超分路径，FI输出随呈现路径变化。
光追开启新增AS并显著增加heap-placement创建累计字节；它不是FLOP计数。
AIR静态指令数量不含动态dispatch/draw频率、循环/分支实际执行次数及编译后ISA映射，
不能把全库指令相加视作每帧运算量。971库fast-math替换目前无受控性能收益量化。

本轮system_profiler报告本机Apple M6/12核GPU/16GB；与旧记录机型不能直接混用。
未取得经核实的本机FP32峰值或可持续吞吐，不凭GPU核数外推，也不用ANE TOPS替代GPU TFLOPS。

## 要测什么

先固定场景/设置/内部尺寸与版本，关闭帧生成以分离基础FPS，固定fast-math状态并预热。
测GPU帧时间与各pass时间，观察ALU/纹理/访存/占用与同步指标；GPU忙不等于ALU满。
如果工具有可解释的FP指令执行计数，按向量有效lane、精度和FMA=2 FLOPs计数，
分别报告FP16/FP32的每帧FLOPs与每秒吞吐；特殊函数、矩阵/光追单元分开。
没有对应硬件计数器时，只能报告瓶颈和硬件等级，不能伪造“本游戏需要X TFLOPS”。
真实吞吐=每个完整渲染帧FLOPs×基础渲染FPS；峰值乘GPU利用率不是可靠替代。
