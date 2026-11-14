# 单个真实游戏 AIR 完整 fast 标志重组验证（2026-11-10）

后续：[64 个捕获库的批量离线验收](cd-fastmath-batch-20261110.md)。该批次扩大了
改写范围（含 fcmp），不是本页单例执行正确性结论的自动延伸。

## 结果：库加载与计算 PSO 创建均成功

目标为实际捕获的 `GenerateMips_1AlignedCS`，原库 SHA-256：
`0035c3875f7bcbd05c0b28d934b86e9fd9beb8157e0cff6b85411e0fbb2bc85b`。
只将已有的 16 处 `reassoc nsz arcp contract afn` 扩为 LLVM `fast`，
未修改游戏文件、未接运行时替换、未运行该 shader 的 dispatch。

| 版本 | 重建库 SHA-256 | 加载 / PSO |
| --- | --- | --- |
| 原标志重组 control | `982a46028cd0ca967080cbf45eb169236e1865e8b5f8cf2fe43b82a6b76beb6b` | 各 2/2 成功 |
| 完整 fast 重组 | `cff73455e53583813039bd904936ecb0a21ba87e764552727d62b89d6167836b` | 各 2/2 成功 |

两个库大小均为 3837 字节。重新解码 fast 库，确认仍有 16 条 `fast` 运算：

```llvm
%35 = fadd fast float %31, %22
```

## 有效流水线

```text
捕获的原始 .bc
 → Apple metal -x ir -S -emit-llvm（保留 typed pointers）
 → 定点把 16 处已有标志组合改成 fast
 → Apple metal -target air64-apple-macosx15.0.0 -x ir -c
 → Apple metallib（负责构造合法库，不手改容器/哈希）
 → newLibraryWithData:error:
 → newFunctionWithName:
 → newComputePipelineStateWithFunction:error:
```

本次新使用的 Metal selectors 已先核对本机 SDK `MTLLibrary.h` / `MTLDevice.h`。
测试宿主不注入游戏，创建 PSO 但不执行任何有资源要求的 GPU 工作。

## 两个已验证的坑

1. **不要用 Homebrew llvm-dis 的文本做重组源。** 它能读原 bitcode，但会升级到
   opaque pointers 和新属性语法；构造的库可以加载，PSO 创建却报
   `Failed to upgrade function bitcode`。使用 Apple LLVM 读取原始 bitcode 可保留
   原有 typed pointers，控制版与 fast 版 PSO 均成功。
2. **必须保留目标 AIR 版本。** 不指定目标时本机工具会选 AIR 2.9，与样本
   `!air.version=2.7` 不一致，metallib 报 expecting 2.9。显式 macOS 15 target
   选择 `air64_v27`，无需篡改 AIR 版本元数据。

## 复现

```sh
python3 tools/cd_plugin/rebuild_air_experiment.py \
  build/cd-air-99749/0035c3875f7bcbd05c0b28d934b86e9fd9beb8157e0cff6b85411e0fbb2bc85b-0.bc \
  --out build/cd-air-rebuild/typed

clang -fobjc-arc tools/cd_plugin/test_metallib_capture.m \
  -framework Metal -framework Foundation -o build/cd-air-rebuild/host

build/cd-air-rebuild/host build/cd-air-rebuild/typed/fast.metallib GenerateMips_1AlignedCS
```

证据位于 `build/cd-air-rebuild/typed/`：Apple 输出、编译日志、control/fast 加载日志、
`verified-fast/report.json` 和重解码 `.ll`。

脚本刻意只支持这一个已检查的函数，固定目标并校验 16 处标志，不是通用 AIR 转换器。
结论仅证明 **修改实际游戏 AIR → 重建 → Metal 接受并编成 PSO** 可行。
不证明运行输出正确、游戏 ABI 全部一致、GPU ISA 有变化或性能提高。
后续必须先补有效资源下的输出对照，才考虑默认关的单哈希运行时替换。
本轮未用 Instruments，不新增 xctrace `.ktrace` 采集垃圾。

## 后续：已执行 shader 并回读输出

宿主：`tools/cd_plugin/test_air_dispatch.m`，结果：
`build/cd-air-rebuild/typed/dispatch-results.log`。

测试时原始 `~/Library/Logs/cd-plugin/` 捕获目录已不存在；故使用 **原标志重组 control
作为 baseline，重复一次检查确定性，再运行 fast**，不声称完成原始容器三方对照。
未删除或尝试重建用户已清理的原目录。

### 资源与执行

- 不改 shader 签名、参数布局和指令；使用原 shader 的完整间接寻址路径。
- 源为 16×16 RGBA32Float，目标为 8×8 RGBA32Float，共 64 像素 / 256 float。
- 按本样本 AIR：TLAB 的 byte+32 / byte+40 存描述符 GPU 地址，描述符 stride=24，
  byte+8 存纹理 gpuResourceID；不是推测所有 MSC shader 都是这个布局。
- Metal 3 command queue/encoder，`useResource` 声明间接访问的 buffer / texture。
  shared 资源先上传、等待 command buffer 完成后回读，无并发 CPU/GPU 写。
- 原 AIR `max_work_group_size=1`，因此 threadgroup=1×1，grid=8×8。
- 每个目标先写 poison；command buffer 必须 Completed，失败立即报错退出。

### 实测

七组输入各执行 baseline / repeat / fast，共 **21 次 dispatch**，全部正常完成。
七组的 baseline 与 fast **逐位一致（256/256 float）**，重复基线也逐位一致。

| 输入 | baseline / fast | CPU double 均值参考 |
| --- | --- | --- |
| 常量 | 逐位一致、全有限 | 误差 0 |
| 线性 ramp | 逐位一致、全有限 | 误差 0 |
| 固定种子随机数 | 逐位一致、全有限 | 最大绝对误差 6.10351562e-05，逐元素容差通过 |
| 大数抵消（1e10,1,-1e10,3） | 逐位一致、全有限 | 最大误差 0.25，仅诊断 |
| 正负零 | 逐位一致、全有限 | 数值误差 0，不要求保留零符号 |
| 极小/极大有限值混合（1e-30 / ±1e30） | 逐位一致、全有限 | 误差 0 |
| NaN / ±Inf | 逐位一致，三次均 256 个非有限输出 | 只作诊断，不据此保证 fast 的特殊值语义 |

常量/ramp/随机有限值以 `1e-5 × max(1, abs(reference))` 验收；其它有限值样本
确认没有非有限输出，并报告数值差异。抵消样本不是严格 IEEE oracle：原标志已允许
重结合，CPU double 与原 shader 本就不必一致。此次额外 nnan/ninf 未使抵消结果变化。

```sh
clang -fobjc-arc -ffp-contract=off tools/cd_plugin/test_air_dispatch.m tools/cd_plugin/compare_f32.c \
  -framework Metal -framework Foundation -framework Accelerate -o build/cd-air-rebuild/dispatch-host
build/cd-air-rebuild/dispatch-host \
  build/cd-air-rebuild/typed/control.metallib \
  build/cd-air-rebuild/typed/control.metallib \
  build/cd-air-rebuild/typed/fast.metallib
```

**结论边界**：这个真实 shader 的七组受控输入下执行/回读已通过，支持此单例重组路径
与测试绑定 ABI 可用；不覆盖其它 shader、纹理格式、实际游戏输入，且没有性能/ISA
结论。NaN/Inf 这次相同不构成完整 fast 对特殊值保真的承诺。尚未接入游戏运行时替换。
