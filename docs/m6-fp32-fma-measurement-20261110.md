# 本机M6：频率表与普通FP32 FMA吞吐实测

## 后续补齐：管理员频率采样已完成

用户授权管理员powermetrics后，运行500ms×30次gpu_power采样，与第三轮bench重叠。
没有保存凭据到项目文件，也没有改变sudo/系统配置。

- 12:51:00的501.78ms样本：GPU HW active frequency **1735MHz**，
  HW active residency **99.80%**，最高档1735MHz显示100%（舍入），GPU Power **14449mW**。
- 因此1735MHz不仅是设备树档位，本轮短负载下也确实达到；不是长时间热稳态保证。
- 同次24组输出抽样均PASS，最高单样本 **5.2256TFLOPS**，
  最佳配置7次均值 **5.1180TFLOPS**（32链/131072线程/512循环/tg64）。
- powermetrics为全GPU采样，不能把其14.449W直接归为单进程功耗。
- 原始记录：`build/m6-fp32-fma-20261110/powermetrics.txt`（关键行190–199），
  `results-with-frequency.txt`。以下“未取得实时频率”文字是授权前的历史状态。

2026-11-10；未启动/退出游戏、未改游戏设置、未修改全局环境。

## 频率

本机IODeviceTree `sgx@80000000` 的 `perf-states` 含14条8字节记录，
按little-endian uint32频率+uint32伴随字段读取；与`perf-state-count=14`吻合。
非零频率依次为502、669、834、1002、1090、1178、1266、1354、1442、1530、
1620、1680、1735 MHz。伴随字段单位未验证，不据此声称电压。

**最高已列频率档位1735 MHz；不是负载实时频率，也不保证全部状态可在当前条件下达到。**
`sudo -n powermetrics --samplers gpu_power -i 1000 -n 1`返回需要密码，
因此本轮没有运行时频率遥测；不能用FMA吞吐反算频率再当独立验证。
结构化记录：`build/m6-fp32-fma-20261110/frequency-table.json`。
原始设备树：`build/m6-devicetree-frequency.txt`。

## 测试

源码`tools/cd_plugin/fp32_fma_bench.m`，传统Metal compute提交，非MTL4路径；
同一GPU普通FP32算术测试不需要为了测峰值改用Metal4命令编码。
已核对所用Metal SDK头文件。`fastMathEnabled=NO`（SDK支持但已弃用，编译有提示）。
kernel只用float和显式标量fma，不调用矩阵、simdgroup矩阵、tensor或ANE API。
未检查最终ISA，不声称已从机器码独立证明每条FMA的硬件映射。

- 8/16/32独立累加链，每线程不同初值，每条链最终都写出，防止死代码删除。
- a/b从输入buffer加载；动态循环512/2048次，每轮源码展开8次。
- grid 32768/131072线程；threadgroup 64/256；共24组。
- 每组8次dispatch，丢首个warmup，统计另外7次；非长时间热稳态测试。
- FLOPs=threads×chains×iterations×8×2；不额外算初值、地址、循环整数操作。
- GPU时间=完成后的GPUEndTime−GPUStartTime，非CPU提交时间；含该command buffer其他开销。
- 每组抽查首/中/末线程的所有累加链，与CPU fmaf逐值相等；未全量验证输出buffer。
- 输入a=0.99999f/b=0.000003f，保持有限正常值；结果全部PASS。

## 两轮结果

| 轮次 | 最高单样本TFLOPS | 最佳配置7次平均TFLOPS |
| --- | --- | --- |
| 首轮 | 5.2025 | 5.1131 |
| 复跑 | 5.1984 | 5.1156 |

首轮最高配置为32链/131072线程/512循环/tg64；复跑最高与最佳平均也是此配置。
较短/较小grid初期可低至1–2T，不能用它代表硬件上限。各组运行顺序固定，
未随机化、未控制其他系统GPU活动，平均值不宜解释成各配置严格性能排名。

首轮结果`build/m6-fp32-fma-20261110/results.txt`；复跑`results-repeat.txt`
另含每次GPU秒数、FLOPs与吞吐，可复算。

**实测结论：本机普通FP32 FMA短时吞吐约5.2 TFLOPS；不是游戏吞吐或FPS换算。**
若采用第三方1536个FP32 FMA lane的假设，最高表列频率对应理论5.32992T，
实测约97.6%；这只是规格一致性检查，不独立证明lane数、实时频率或理论峰值。
比网络4.9/5.2/6.16T中直接挑一个更有本机依据。

## 补齐实时频率

需用户授权可用的管理员采样，在benchmark同时运行：

```sh
sudo powermetrics --samplers gpu_power -i 500 -n 30 > build/m6-fp32-fma-20261110/powermetrics.txt
```

记录负载期间的频率与驻留比例；采样平均最高值仍不必等于瞬时最高值。
不修改功率/频率/散热设置，不以ANE TOPS或矩阵吞吐代替FP32。
