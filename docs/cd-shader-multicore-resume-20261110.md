# Shader 离线流水线：CPU 多核与断点续跑（2026-11-10）

三条脚本已统一支持：

```text
--jobs 0      自动：min(逻辑CPU数, 8)，保守默认，避免编译/磁盘过度争用
--jobs 1      串行参考路径
--jobs N      显式使用N个worker，范围1..本机逻辑CPU数，不再有旧的4worker上限
--resume      在相同输出目录校验身份并续跑，可同时改变worker数量
```

## 实现与边界

`tools/cd_plugin/_multicore.py`：macOS spawn `ProcessPoolExecutor`，纯Python工作不受
单进程GIL限制；在途任务最多2×worker，不把整个万库任务队列/所有解压载荷一次塞内存。
结果按输入顺序汇总，确保manifest和统计确定性。worker失败向上传播，不发布假成功。

- `analyze_local_shaders.py`：索引解析/完整性门控在父进程；每64条PAZ读取、解密、解压、
  hash/头部解析是一个多进程任务；AIR样本逐库多进程提取、llvm-dis和统计。
  每个进程独立打开文件，不能共享seek文件句柄。只回传必要元数据，不回传大块shader二进制。
- `batch_rebuild_air.py`：每个库在一个worker内依序跑Apple解码、control/fast重组、
  Metal加载/PSO验收及重解码核对。多个库同时进行。外部工具每调用30s上限。
  **新增集成的输出验证阶段**：无需另写串行解码脚本再生成package所需verify报告。
- `package_fastmath.py`：逐库多进程校验hash/verify报告、写包文件；最终manifest由父进程
  按确定顺序原子发布。仍拒绝超过当前运行时1024项上限，不会悄悄截断。
- PAMT初次解析、去重/最终汇总等全局操作仍串行。这是正确性门控，不意味着逐库重工作串行。
  不调用GPU/ANE/Accelerate框架；使用CPU多核与Apple官方编译工具。

## 断点续跑

所有新输出目录带 `run-identity.json`。输入/参数/相关脚本及工具身份不符会拒绝续跑，
不能把不同版本结果混到同一包；`--jobs`不纳入身份，允许续跑时调核数。

- 本地分析：PAMT SHA、PAZ size/mtime_ns、抽样数量和工具/脚本身份。
  **PAZ用size+mtime，不是全文件SHA认证**；保留此证据边界，不宣称识别保持mtime的恶意改写。
  inventory每64条检查点；样本按原hash检查点，校验metallib/bitcode/IR产物hash。
- 编译验收：report身份、编译器/验证宿主/LLVM及脚本身份；逐库额外检查输入bitcode hash。
  只有成功结果建可复用检查点；原失败项、丢失/损坏产物会重做。
- 打包：report/脚本身份，逐库重新核对源库、verify报告和目标产物hash。
  显式续跑时先移除该输出包旧manifest，全部校验成功才重新发布；**不要在游戏使用的包上
  就地续跑**，应生成新版本目录再切换路径。
- 检查点JSON和manifest用同目录临时文件+rename，半写文件不被当完整检查点。
- 旧版无run-identity的目录不能自动迁移续跑，改用新目录，保留旧证据。

## 命令

```sh
vendor/venv/bin/python tools/cd_plugin/analyze_local_shaders.py \
  '/Volumes/LexarSSD/SteamLibrary/steamapps/common/Crimson Desert/packages/0017/0.pamt' \
  --out build/<new-analysis> --sample 128 --jobs 8
# 中断后：同命令、同目录，追加 --resume；也可以改 --jobs 4

vendor/venv/bin/python tools/cd_plugin/batch_rebuild_air.py \
  build/<analysis>/sample-report.json --out build/<new-rebuild> \
  --validator build/cd-air-rebuild/validate-library --jobs 8

vendor/venv/bin/python tools/cd_plugin/package_fastmath.py \
  build/<rebuild>/report.json --out build/<new-pack> --jobs 8
```

`--sample`仍只是1–1024份的抽样，不会因改成多核就自动变全库。当前batch只支持AIR2.7，
多阶段图形PSO及嵌套PA结构的局限不因并行化而消失。此轮没有扩大游戏启用包。

## 实测验证

`vendor/venv/bin/python tools/cd_plugin/test_multicore.py`：4项测试通过。

- worker配置与并发有序结果/异常传播。
- 身份不符拒绝续跑，检查点及产物篡改能检测。
- 5个真实AIR库单worker/双worker编译结果、改写计数、新库hash相同。
- 改3worker续跑，5库全部cache hit且库文件mtime不变。
- 人为损坏一个重建库后，续跑重新生成并恢复正确hash。
- 串行/并行pack manifest完全相同；续跑不重写有效库，损坏包文件重建。

本地全量实际运行：`build/cd-local-shaders-multicore-20261110/`，4worker清点28317条、
128库抽样。inventory / non-standalone / failures与旧串行版逐项一致；所有汇总指标相同。
改2worker续跑，572个inventory检查点/样本IR文件mtime全部未变，用时0.653s（一次观测，
不是新鲜运行的加速比）。验证记录：`build/cd-multicore-tests/local-analysis-validation.json`。

测试临时目录限定在本项目 `build/cd-multicore-tests/`，自动清理仅限测试自建目录；
不启动游戏，不用Instruments，不触碰用户T/C根目录或已有fast-math包。
