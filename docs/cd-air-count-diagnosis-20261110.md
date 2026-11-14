# 161库fast指令计数不一致：逐阶段归因（2026-11-10）

## 已确定根因

不是Metal拒绝、不是重写漏标记，也不是Homebrew文本计数遗漏。
**Apple metallib链接阶段会优化IR，输入和输出指令数不必相等。**

`tools/cd_plugin/diagnose_air_counts.py`以8worker对全部161库做：

1. 原始改写`fast-0.ll`；
2. Apple `metal -S -emit-llvm fast-0.air`，保持typed pointers；
3. 对最终metallib提取的bitcode再次用Apple读取；
4. 与已有Homebrew解码的最终fast计数交叉验证。

| 核验 | 结果 |
| --- | --- |
| 输入IR与汇编后IR（仅忽略ModuleID）完全一致 | 161/161 |
| 汇编后IR与链接后IR发生变化 | 161/161 |
| Apple/Homebrew最终fast计数一致 | 161/161 |
| 所有define函数签名完全一致 | 161/161 |
| 所有AIR/LLVM `!`元数据行完全一致 | 161/161 |
| 调用目标及各目标调用次数一致 | 161/161 |
| control与fast均加载/PSO创建通过 | 161/161（先前本批验收记录） |

因而“fast计数完全相等”是保守的错误拒绝条件，不是正确的通用链接后完整性不变量。
也不能反过来用“少了指令”证明性能提升或输出正确。

## 可复查的具体变换

### BilateralReconstructDiffuseGITiled_CS

原hash `00b27b56eb12e4b0aef13790d38926b9053e45da281756e3e8bf0ae15b189269`：

```llvm
; 链接前
%2151 = fadd fast float %2150, 2.000000e+00
%2152 = fadd fast float %2151, 1.000000e+00
; 链接后
%2151 = fadd fast float %2150, 3.000000e+00
```

一条fadd被合并，821→820。常见差值组中53库只有fadd少1条。

### RenderDiffuseCS

原hash `007ee4a6d30557ff17df88a7c899d86313c0216e532f589051c227df958a54f3`：
fast fmul净少2条，fast select净多1条，3555→3554。
差异含select与乘法的改写、运算重排；不是某条fast标志丢失。

### GPUParticleUpdateCS

原hash `024d4c078cc8cccc273f06c9e7923de8c046547cfe33bf8b2ace8141fa9739a6`：
10933→10293，较大差值。具体包含：

```llvm
; 链接前
%v = fdiv fast float %v, 6.553500e+04
; 链接后
%v = fmul fast float %v, 0x3EF0001000000000
```

另有多条零乘法/加零、冗余表达式被消除；净opcode变化fadd=-340、fmul=-125、
fsub=-103、fdiv=-88、fcmp=-2、fneg=+18。
涉及particle simulation，不应把该库当作只有视觉颜色变化的无状态pass。

## 是否纳入

结论是：**可列为后续独立实验包候选，但本轮不加入当前默认810包。**
它们不是“编译坏库”；但签名/元数据/调用目标一致并不是语义等价证明，fast增加的
nnan/ninf许可本来就可能改变异常值保护和模拟状态。

下一步若改通用验收门控，应保留原失败历史，并增加单独的“链接优化、结构核验通过”状态，
不能把输出计数改写成输入计数，不能去掉校验后伪造全量通过。
输出执行测试应优先无状态渲染pass；particle/模拟类单列，不自动混入默认包。

未修改重建脚本门控、默认manifest、运行时dylib或当前游戏配置。

## 证据

`build/cd-air-count-diagnosis-20261110/`：
- `summary.json` / `report.json`：161库逐项检查与opcode delta。
- 各原hash子目录`assembled.ll`、`linked.ll`、`link.diff`及Apple调用日志。
- 两个复杂示例另有`normalized-instruction.diff`帮助定位；该文件抹掉SSA名字仅用于
  阅读，不作为等价判定依据。原始typed IR和完整diff才是原始证据。

这是只读离线分析，没有Instruments录制，也没有新增ktrace垃圾。

## 后续用户授权：独立161库候选包已生成

用8个CPU worker运行 `package_link_optimized_candidates.py`：
`build/cd-fastmath-link161-experimental-20261110/`，manifest=161项，总metallib=9661581字节。
逐库重查原失败类别、诊断typed IR、签名/元数据、PSO日志及新库SHA；独立校验manifest
161/161尺寸与SHA一致。所有count差值保留在`candidates.json`，没有篡改成相等。
43库函数名含particle/simulation/rigid/physics相关字样（名称预警，不是完整副作用分类）。

这是**独立实验包，不包含默认810包**；当前默认路径不改，也没有启动游戏。
不能称“优化更好”已成立，只能说链接阶段应用了额外IR变换，性能与输出待实测。

```sh
CD_FORCE_FAST_MATH=1 \
CD_FAST_MATH_DIR=/Volumes/LexarSSD/Library/emu/build/cd-fastmath-link161-experimental-20261110 \
/Volumes/LexarSSD/Library/emu/tools/cd_plugin/run.sh
```

默认是轻量模式；需要完整取证再加CD_TEXPROBE=1。有异常退出重启并取消自定义目录，
回到默认810包，或CD_FORCE_FAST_MATH=0回原库。粒子模拟涉及状态，实验期间避免覆盖重要存档。
脚本支持--jobs和--resume，最终manifest在所有worker成功后才原子发布。

### 用户确认后默认切换

用户反馈161实验包“没问题”，明确要求默认开启。已核验161项尺寸/SHA并将run.sh
默认目录改为 `build/cd-fastmath-link161-experimental-20261110/`，fast-math默认1、
完整探针仍默认关闭。旧810包保留，未合并两包；默认覆盖是161库而不是971库。
可显式CD_FAST_MATH_DIR指向compute810包回退，或CD_FORCE_FAST_MATH=0回原库。
本次只改脚本默认路径，不将用户反馈冒充量化性能或全场景正确性验证。

### 两包合并（用户授权）

已逐项校验810包和161包的文件尺寸及SHA，原库哈希无重叠、无冲突，合并为
`build/cd-fastmath-merged971-20261110/`，共971项（低于运行时1024项上限）。
复制后再次核对全部971项，最后发布manifest；来源见包内SOURCE.json。
两份源包保留，run.sh默认仍指向161包，未自动切默认或启动游戏。

### 合并包游戏反馈后收口

用户反馈971合并包效果非常好，并明确要求删除两份源包、默认合并包。
已重新核验971项SHA/尺寸后，精确删除 `build/cd-fastmath-compute810-20261110/` 和
`build/cd-fastmath-link161-experimental-20261110/`。其它编译、诊断证据未删除。
run.sh默认目录现为 `build/cd-fastmath-merged971-20261110/`，轻量模式及
CD_FORCE_FAST_MATH=0反开关保留。反馈仍为用户观察，不冒充量化性能或全场景验证。
