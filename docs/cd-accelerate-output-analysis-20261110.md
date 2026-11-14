# Accelerate CPU 输出误差统计：已实现，默认不启用（2026-11-10）

适用环节：CPU对shader回读数组做最大绝对误差、MAE、RMSE统计，不是AIR编译/解析。
`tools/cd_plugin/compare_f32.h` / `.c` 是可复用的原生比较器。

- 标量后端与Accelerate/vDSP后端，float输入先升double再减，防止±FLT_MAX差值溢出。
- NaN/Inf/逐位差异独立计数；数值指标只计两侧均有限的pair，不能让异常值悄悄污染归约。
- 固定16384元素分块缓冲（3个double数组，共384KiB），内存不随整张图增长。
- 使用本机SDK已核对的 `vDSP_vsubD` / `vDSP_maxmgvD` / `vDSP_svemgD` / `vDSP_svesqD`。
  `vsubD`的两个输入顺序与名字相反，代码按SDK确认。
- 分配失败回到标量，结果带 `allocation_fallback`，宿主打印该标记。
- `finite_pairs==0`时零误差指标仅为占位，**不是NaN/Inf输出正确或一致的证据**；
  精确一致性仍看逐位差异数及分类。

## 真实测量：本次负收益，不默认开

`test_compare_f32.c`：1048576个float，固定种子，含少量NaN/Inf，预热后20次平均。
包含完整筛选、计数、double转换、缓冲分配与归约，不只孤立测vDSP调用。

| 后端 | 每次比较 |
| --- | ---: |
| scalar（clang -O3，无fast-math） | 1.1721 ms |
| Accelerate | 1.8755 ms |

一次观测中Accelerate约慢1.60倍。因此遵守“先量再做”，**保留显式试验后端，不默认启用**。
大数组并不自动意味着Accelerate一定有收益：转换/打包有限值的成本在这里盖过归约优势。
没有声称这是纯NEON吞吐、没有ANE/GPU调用，也没有把CPU统计时间当游戏帧率收益。

## 验收

- 0/1/255/16383/16384/16385/1048576长度的后端一致性通过；覆盖分块边界。
- 正负零、NaN、Inf、极大有限值/float差值溢出边界通过。
- 计数和最大误差相同，MAE/RMSE按double归约允许1e-11相对/绝对容差。
- 已接入独立 `test_air_dispatch.m`：默认标量，`CD_COMPARE_ACCELERATE=1`显式选vDSP。
  7组shader执行测试仍通过；6组有限输出误差全零，异常组finite_pairs=0。
- 不链接进游戏注入dylib，不修改游戏配置或fast-math包。

```sh
clang -O3 -fno-fast-math -ffp-contract=off \
  tools/cd_plugin/compare_f32.c tools/cd_plugin/test_compare_f32.c \
  -framework Accelerate -o build/cd-accelerate-compare/test-compare
build/cd-accelerate-compare/test-compare

clang -fobjc-arc -ffp-contract=off tools/cd_plugin/test_air_dispatch.m \
  tools/cd_plugin/compare_f32.c -framework Metal -framework Foundation \
  -framework Accelerate -o build/cd-accelerate-compare/dispatch-host
CD_COMPARE_ACCELERATE=1 build/cd-accelerate-compare/dispatch-host \
  build/cd-air-rebuild/typed/control.metallib \
  build/cd-air-rebuild/typed/control.metallib \
  build/cd-air-rebuild/typed/fast.metallib
```

证据：`build/cd-accelerate-compare/results.log`、`dispatch-results.log`。
本次未用Instruments，无ktrace临时垃圾。

## 扩展数据量找拐点

`test_compare_f32`新增可选元素数参数，范围1048576–33554432；相同-O3严格浮点
标量基线、相同分类/逐位比较/有限pair语义，端到端预热后20次平均：

| float元素数 | scalar ms | Accelerate ms |
| ---: | ---: | ---: |
| 1048576 | 1.0471 | 1.8749 |
| 4194304 | 4.2525 | 7.4604 |
| 8388608 | 8.3245 | 15.0302 |
| 16777216 | 16.5844 | 29.9099 |
| 33554432 | 33.4236 | 61.0642 |

所有规模一致性测试通过。**截至3355万元素仍无拐点**，因此不编造自动切换阈值；
继续默认scalar，保留显式Accelerate对照。计数/有限值打包/额外内存访问不会仅因
数组增长自动消失，当前固定分块还使vDSP调用数随数据量增长。
这是当前实现的测量，不证明所有Accelerate算法都较慢。

`-whole-module-optimization`只适用Swift；本例是C/Objective-C，基线已启用-O3。
不能用乘加融合替代需要的NaN/Inf分类、绝对值和平方归约，必须保持指标语义。
跨样本聚合只有在真实业务存在大量小数组时才做；目前没有为制造基准收益而延迟采样。
后续可单独研究减少有限值打包和额外遍历的实现，再重新找阈值。

复现：`build/cd-accelerate-compare/test-compare 16777216`。
证据：同目录`crossover.json`及`benchmark-*.log`。当前没有新增自动后端切换策略。

## 后续：融合筛选、转换、差值，减少缓冲与归约遍历

`compare_f32.c`已改：

- binary32位分类与逐位比较复用同一次读取，独立累计NaN/Inf，排除非有限pair。
- 同次循环完成double转换、相减、绝对值，不再生成两路double输入缓冲。
- 只保留一个16384元素double绝对差缓冲，临时空间 **384KiB → 128KiB**。
- 移除vDSP减法调用；最大误差一次归约，MAE/RMSE用
  `vDSP_sve_svesqD`合并求和/平方和，**每块4次vDSP调用 → 2次**。
- 差值仍在double计算，±FLT_MAX不会因float减法溢出；NaN/Inf不能通过加零掩盖。
- 本机SDK已核对新增 `vDSP_sve_svesqD` 的签名与Sum/SumOfSquares定义。

同一-O3、无fast-math基准，20次平均（一次测量，不宣称严格因果A/B）：

| 元素数 | 旧scalar ms | 新scalar ms | 旧Accelerate ms | 新Accelerate ms |
| ---: | ---: | ---: | ---: | ---: |
| 1048576 | 1.0471 | 0.9575 | 1.8749 | 1.1936 |
| 4194304 | 4.2525 | 3.8325 | 7.4604 | 4.8253 |
| 8388608 | 8.3245 | 7.6553 | 15.0302 | 9.6582 |
| 16777216 | 16.5844 | 15.2850 | 29.9099 | 19.3243 |
| 33554432 | 33.4236 | 30.6059 | 61.0642 | 38.7062 |

观测到Accelerate端到端耗时减少约35–37%，但仍比新scalar慢约25–26%。
**默认仍scalar，没有虚构拐点，没有自动启用Accelerate。**

验证：上述所有规模后端一致性通过；额外32769对随机binary32原始位模式
（覆盖随机NaN payload、非规格化数及指数边界）通过。7组真实shader宿主再次运行通过。
证据：`fused-crossover.json`、`fused-*.log`，均在`build/cd-accelerate-compare/`。
没有修改游戏运行时探针或fast替换包，未使用Instruments。
