# 全阶段fast-math扩覆盖（2026-11-10）

**收口与数字修正**：当前结论以`cd-fastmath-closeout-20261110.md`与
`cd-fastmath-full-audit-20261110.md`为准。下文保留过程记录，其中“10,261库有改写”
使用旧计数：复核确认manifest为10,261项，其中10,260项IR有文本变化、1项完全一致。
后续PID21217已完成游戏内观察；历史“未启动游戏”“默认971包”等表述只代表当时状态。

用户授权：不要求全面数值/画面一致性验证，接受精度降低；目标扩到全部游戏shader，
含图形阶段。本轮不把输出等价当门槛；仍检查输入完整性、编译、库加载和函数入口。
这不是FP16/FP8转换，不改游戏档案、不启动游戏、不加载CoreBinder。

## 全本地清点（已完成）

`select_all_air.py`遍历游戏packages全部34个PAMT（含DLC目录），检查CRC与布局，
选择全部`.paair`/`.metallib`索引项并扫描游戏目录独立metallib。
不按compute/图形阶段筛选，不限1024，不再仅检查每个条目的第一个MTLB。
每个内嵌MTLB核对外部长度与库自身长度，明确拒绝原因；保留原bitcode与哈希。

- 28,317个PA AIR条目、1个独立metallib。
- 28,081条输入含可提取库，237条无独立MTLB，读取失败0。
- 共10,605个唯一库：10,538个单模块、45个双模块、21个四模块、1个22模块。
- 比旧10,590主库清单多15个：后续内嵌库与独立库也纳入。
- 237条没有独立库的条目如何在运行时组成/引用库尚未知，**不能声称已覆盖**。
- 运行时MSL源码生成与系统框架内部库也不在这份离线库清单内。

证据：`build/cd-all-air-20261110/{summary,coverage,sample-report}.json`。

## 重建门控调整（已实现）

- 保留Apple工具解码typed-pointer AIR、AIR2.7目标及多模块重链。
- 新增显式`--allow-link-optimization`：链接后fast指令计数可变化，原计数与delta如实保留，
  control/fast入口名和类型须一致；不会再因合法优化合并指令拒绝库。
- 普通compute仍建PSO；含function constants的入口不臆造游戏特化值，输出
  SPECIALIZATION_REQUIRED，仅检查函数加载。图形/object/mesh同样只做函数加载，
  不伪造vertex layout/RT格式或声称已验证完整图形PSO。
- 23库试批（各wrapper偏移、mesh/object与22模块独立库）重建全部通过；11库有改写。
- 全10,605库以8worker启动，支持输入/工具身份与产物哈希检查的断点续跑。

```sh
vendor/venv/bin/python tools/cd_plugin/batch_rebuild_air.py \
  build/cd-all-air-20261110/sample-report.json \
  --out build/cd-all-air-rebuild-20261110 \
  --validator build/cd-all-air-tools-20261110/validate-library \
  --allow-link-optimization --jobs 8 --resume
```

当时总结果尚待任务完成，不把试批成功当全库成功。失败库将记录具体原因并继续使用原库；
没有浮点可改写的库单列，不冒称新增优化。

## 运行时容量与测试（已完成源码，隔离构建）

- manifest容量1024→65536；初始化排序并相邻检测重复，查询改二分，避免全库线性查找。
- 保留SHA/尺寸验证、首次加载缓存、损坏/Metal拒绝回退及CD_FORCE_FAST_MATH=0。
- 当时新dylib隔离构建于`build/cd-all-air-tools-20261110/cd_plugin.dylib`，尚未覆盖日常dylib。
- 独立宿主2049条逆序manifest测试：初始化2049项、实际替换成功，两次库加载成功。
- 提取多MTLB/外部长度错误/断点损坏修复测试2项通过；原多进程/续跑测试4项通过。
- 当时默认仍为971包；全批结束、失败归因与打包完整性检查后再接入，不发布半成品manifest。

## 全批结果与接入

- 10,605个唯一库：10,604通过原批次门控；其中10,261有改写，343无改写。
  唯一失败为AIR 2.5版本，不是重建失败；独立以macOS13目标验证可以加载、compute PSO
  建成，且该库无可改写浮点指令，因此原样保留即可，不需要纳入包。
- 有改写库阶段（同库可多阶段）：fragment 4527、kernel 4189、vertex 1384、mesh 70、object 38。
  并不是这些阶段的完整PSO验证或游戏执行覆盖率。
- 新包`build/cd-fastmath-all-stages-20261110/`含10261项、371094157字节；逐项检查
  SHA和大小全部通过，完整包含旧971项的原库哈希。保留旧包，不删除。
- 独立宿主用真实10261项manifest加载并替换成功。构建签名后的常规插件已更新，
  `run.sh`默认指向新包；`CD_FORCE_FAST_MATH=0`重启回原库，或通过
  `CD_FAST_MATH_DIR=.../build/cd-fastmath-merged971-20261110`回旧971包。
- 当时没有重新启动游戏；后续游戏内反馈见下节。涉及shader模拟，用户接受精度变化也不等于
  已证明存档安全。运行时源码、file入口和237条非独立条目尚未覆盖，不能称全部游戏
  shader已实际命中。主库函数常量由游戏正常传入，图形PSO未离线验证。

## 游戏会话反馈与退出日志（PID 21217）

用户报告主菜单、读档和画面正常，缓存预热后流畅度很棒；这是用户体验反馈，
不是受控FPS/GPU耗时A/B。游戏已退出，`~/Library/Logs/cd-plugin/texprobe-21217.log`
最后写入时间2026-11-10 14:37:06：

- 轻量模式启用10261项包，日志最后命中里程碑`hits=50000`；记录的是成功加载替换请求，
  含重复库，不是唯一shader数，也不是GPU执行次数。因限流是**至少50000次**，非最终精确值。
- 没有`[fastmath] fallback:`日志；只说明本日志未记录回退，不证明游戏所有PSO无错误。
- 首4次miss只出现2种哈希，均为离线`changes=0`的vertex库，保留原库符合预期；
  miss仅前4次及每10000次打印，不能据此推断最终miss总数。
- 可见命中日志包含82个唯一原库哈希，其中68个不在旧971包；匹配离线标签包括
  kernel 41、fragment 20、vertex 17、mesh 2（同库可多阶段、部分无标签）。
  日志限流，不能把82当实际唯一命中数或全库覆盖率。
- 退出日志没有`[fastmath] summary`，因此最终hits/misses/fallbacks精确计数未知；
  不能据此判断是否异常退出。用户此前报告稳定运行。
- `[mouse]`原函数解析失败发生在本会话使用的旧dylib；修复版已安装且只在下次启动生效，
  见`docs/cd-mouse-guard-alias-fix-20261110.md`。
