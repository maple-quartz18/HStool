# AIR 批量完整 fast 离线验收（2026-11-10）

后续工具升级：[CPU多核与断点续跑](cd-shader-multicore-resume-20261110.md)。
脚本现支持 `--jobs N`（不再限4）及 `--resume`，并集成重解码验证；下文旧worker描述为当轮历史记录。

## 授权范围与结果

用户选择“先离线全库验收”。本轮实际处理的是留存捕获样本 **64 个库**，
不是游戏约 2.8 万份 shader 的全库；不启动游戏，不安装运行时替换，不改资产。
原捕获容器已不存在，输入使用留存的原始 bitcode 和 `inspect_air` 报告。

| 项目 | 结果 |
| --- | --- |
| Apple LLVM 解码 / 两版本重组 | 64/64 |
| control + fast 库加载 / 函数获取 | 64/64，各版本均通过 |
| compute PSO 创建 | 55/55，control 与 fast 各一次 |
| vertex / fragment 库 | 9/9 函数可获取；**未验图形 PSO**（缺真实配套状态） |
| 修改后重解码验证 | 64/64，可读，fast 数量逐库对应改写计数 |
| 实际有改写的库 | 49 个（46 compute、3 graphics） |
| 未改写库 | 15 个，不能称其被“强制加速” |
| 最终 fast 指令计数 | 19938 |

这一轮只证明离线编译/加载/计算 PSO 接受度，不是输出正确性、游戏稳定性或性能验收。
先前单个 `GenerateMips_1AlignedCS` 的执行测试不能覆盖其它模块。

## 实现

- `tools/cd_plugin/batch_rebuild_air.py`：接受 `inspect_air` report，最多 4 worker、
  本次 2 worker。每个子命令 30s 超时，逐库独立日志与失败记录，输出目录必须全新。
- 使用 Apple LLVM 从原始 bitcode 读取 typed-pointer IR。只支持 AIR 2.7 并显式
  target `air64-apple-macosx15.0.0`；不猜版本或篡改版本元数据。
- 指令行限定的正则转换：已有浮点标志组合扩为 fast；未标记浮点算术和 fcmp 补 fast。
  不修改元数据、函数签名，不全文件替换，不对无标志 call 盲加 fast
  （texture read 等可能返回 aggregate，不满足 fast 的类型要求）。
- 18595 处已有组合（含带标志的 phi/select）+ 1343 处原无标志 fcmp；无额外无标志算术。
- Apple `metal -x ir -c` → `metallib`，不用 Homebrew llvm-as 写 AIR，不手改容器校验。
- `tools/cd_plugin/validate_air_library.m`：独立子进程加载库，枚举函数，计算函数创建 PSO；
  其它阶段显式 `FUNCTION_ONLY`，不误报 graphics PSO 成功。
- 使用的 Metal API 在本机 SDK 头文件核对过。

## 特别风险

**1343 条 fcmp 现在也带 nnan/ninf 许可**，原来的 NaN 分类/保护分支可能被简化。
这是比之前“只把已有宽松算术补齐”更激进的试验，不可称为无可观察副作用优化，
更不可默认开启。完整 fast 不保证异常输入的旧行为，也不等于已证明生成更快 ISA。
转换器只是本批样本已通过语法/编译校验的实验实现，不是覆盖任意 AIR 的通用重写器。
对更多版本、多模块库及特殊编译特性应逐项验证，不把本次 64 库外推全游戏。

## 证据与复现

`build/cd-air-batch-fast-20261110/`：

- `report.json`：原库 SHA、原 bitcode SHA、改写计数、两版本新库 SHA、验收状态。
- `verification.json`：64 库重解码的 fast 计数与汇总。
- 各原 SHA 子目录：Apple 原生文本、control/fast IR 与 metallib、编译/加载日志。
- 各子目录 `verify/`：fast 库重解码 `.bc/.ll` 和证据行报告。

```sh
clang -fobjc-arc tools/cd_plugin/validate_air_library.m \
  -framework Metal -framework Foundation -o build/cd-air-rebuild/validate-library
python3 tools/cd_plugin/batch_rebuild_air.py build/cd-air-99749/report.json \
  --out build/<new-output-directory> \
  --validator build/cd-air-rebuild/validate-library --jobs 2
```

尚未生成任何自动部署 manifest，未给游戏增加 `CD_FORCE_FAST_MATH`，未改变游戏读取行为。
本轮不使用 Instruments，不产生该工具的 `.ktrace` 采集垃圾。

## 后续：可选运行时替换已接入（尚未真机游戏验收）

上段“尚未接入”描述离线阶段；后续按用户“接入游戏”请求增加：

- `package_fastmath.py` 校验批量结果和重解码报告的哈希/计数，冻结 49 个有修改的库。
  包位置 `build/cd-fastmath-pack-20261110/`，`manifest.txt` 记录原哈希、新哈希、字节数。
- `CD_FORCE_FAST_MATH=1` **默认关且必须同时 CD_TEXPROBE=1**。run.sh 默认包路径如上，
  `CD_FAST_MATH_DIR` 可显式覆盖为绝对路径。缺包/未开探针时脚本拒绝干预启动。
- 原 `newLibraryWithData:error:` 顶层 hook 计算输入 SHA-256；仅精确命中 manifest 才替换。
  其它库不改。不会在游戏中执行 Python/LLVM，不写游戏文件，不强制修改源码编译选项。
- 首次命中读取替换文件并核对 MTLB/尺寸/SHA，之后缓存 dispatch_data；manifest 最多64项，
  单文件16MiB。重复拒绝的条目置 disabled，避免持续错误重试。
- 文件缺失、损坏或 Metal 返回 nil：记录 fallback 并调用原库；成功替换记新旧 SHA 和库指针。
  miss 日志前4次及每10000次输出，success 前64次及每1000次输出；快照给累计统计。
- 捕获与替换同时开启时，捕获的是实际交给 Metal 的数据（替换成功则是新库）。
- **后续 PSO 错误、输出错误、崩溃无法自动回退**。3个已修改图形库仍未验 graphics PSO，
  其余46个已修改计算库也未全部验输出。遇错关闭开关并重启，不能运行中恢复已建管线。
- 开启后需对输入进行散列，有CPU开销；不是纯性能提升保证。

启动（游戏须先退出，Steam 已打开）：

```sh
CD_TEXPROBE=1 CD_FORCE_FAST_MATH=1 /Volumes/LexarSSD/Library/emu/tools/cd_plugin/run.sh
```

回退（退出后重启）：

```sh
CD_TEXPROBE=1 CD_FORCE_FAST_MATH=0 /Volumes/LexarSSD/Library/emu/tools/cd_plugin/run.sh
```

`tools/cd_plugin/build.sh` 构建/adhoc签名已通过（保留原有4个未使用变量警告）。
独立宿主测试 `build/cd-fastmath-runtime-smoke/results.json`：

| 用例 | 结果 |
| --- | --- |
| 开关1 + 匹配替换包 | 替换日志存在，2次库加载/PSO均成功 |
| 开关0 | 无fastmath干预/日志，原库PSO成功 |
| 错误尺寸/哈希的替换文件 | fallback日志，原库PSO成功 |
| 合法manifest哈希但无效metallib内容 | Metal拒绝后fallback，原库PSO成功 |
| 原哈希不命中 | miss日志，原库PSO成功 |

宿主用保留的 control 库作为匹配输入构造测试包；该测试不冒充真实游戏原容器命中。
游戏现场尚未启动本轮新探针，49个库实际命中量与视觉稳定性尚未知。

## 首次游戏会话：PID 83573

检查 `~/Library/Logs/cd-plugin/texprobe-83573.log`，最后快照 uptime=430.1s：

- 包 entries=49，替换 **215 次**，original_misses=53435，fallbacks=0。
- 受成功日志节流影响（只逐条记录前64次），可直接数出 **至少36个不同原库哈希**
  命中，不能声称49个全部命中。
- 共53650次 data库加载；请求数命中比例约0.40%，不是GPU耗时/执行次数覆盖率。
  同一库可在很多帧重复执行，不能按加载次数推断性能收益。
- 最后管线计时：sync=6463 sum=3.79s max=73ms，>10ms=14；mtl4-async=8。
  这是CPU侧管线创建计时，不是帧率或GPU pass耗时，不能用它量化fast收益。
- 用户观察：画面正常、性能提升。未做同场景预热后开/关A/B，保留为主观正向反馈。
- 本会话记录中无fastmath文件/Metal加载回退；不能由此推断所有PSO和所有输出已验证。

这轮确认替换机制真实命中游戏，而非只在独立测试宿主成功。默认仍保持关闭。
