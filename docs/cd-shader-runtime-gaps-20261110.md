# Fast-math剩余shader入口与237条type-2条目：只读研究（2026-11-10）

范围：梳理现有静态程序、探针源码和旧日志；读取游戏安装包，不改游戏/插件/默认配置，
不启动游戏。现有日志不能恢复源码正文、调用栈或文件路径。

## 1. 运行时MSL：确有调用，归属未知

完整探针旧会话 `~/Library/Logs/cd-plugin/texprobe-14236.log` 最终累计为
`data=51561 source=3(11K chars) file=3 archive=0`；另一个完整会话PID14271为
`data=53842 source=3(11K chars) file=3 archive=0`。这是被探针拦截的调用，
**不是3个唯一shader，也没有证据说明它们属于游戏而不是MetalFX、HUD或系统框架**。
两个日志都只有统计值；不能据此外推其他场景或版本。

当前`cd_plugin.m:hook_library_source`只统计同步
`-[MTLDevice newLibraryWithSource:options:error:]`，仅完整探针启用；不记录源码、
选项、调用者，也不改fast-math。轻量模式不挂它；PID21217没有此项统计，不能说该
会话源码调用是0。游戏主程序的selector字符串还包含同步/异步source、Metal4
`newLibraryWithDescriptor:error:`和`...:completionHandler:`；字符串仅证明静态引用，
**不证明上述调用在运行时执行**。

SDK已核对：`MTL4LibraryDescriptor.source/options/name`；Metal4 compiler拥有同步和
异步创建库方法。`MTLCompileOptions.mathMode`支持Safe/Relaxed/Fast，默认随语言版本
变化；旧`fastMathEnabled`已弃用。此前不能断言源码未启用fast或强改必有收益。
准确下一步是只读记录调用来源及原选项，再决定哪些属于游戏；不能盲目强改框架编译。

## 2. file/URL：3次file是真实观察，但对象未知

上述两次会话均`file=3`。当前`hook_library_file`只拦同步
`-[MTLDevice newLibraryWithFile:error:]`并计数；不记录路径、caller、返回结果，
不能说3次是同一个文件或必定是游戏库。该API已弃用，推荐URL入口；游戏二进制还含
`newLibraryWithURL:error:`，当前插件没有该hook，静态存在不等于实测命中。

安装包唯一独立metallib是`Contents/Resources/default.metallib`，SHA256
`36191ff9dae8968249c669b67eacb1bdfd5037d33e58d21898b4c3fc567ff791`；全阶段包manifest
含这个原哈希，22模块、1处改写。**但不能保证file入口被替换**：file hook只计数，
轻量模式不挂file hook；file内部是否转调被hook的data入口亦未知。3次file是否就是
这个库未知。须记录路径/调用者/返回值，区分可能的嵌套file→data调用以免重复计数。
不能未经验证把file改成data调用，因错误语义、资源定位与不同框架调用者可能不同。

## 3. 237条type-2：结构数据，不是已证明的独立shader

`tools/cd_plugin/research_shader_gaps.py`对完整237条逐条解码、与既有SHA核对，
PAMT CRC与布局通过（PAMT SHA `23da94e169d95a961fed2e3f75c0158d578d7a20687ea5f0580d5de6c2d9ed35`）。
完整逐条报告 `build/cd-shader-gaps-20261110/type2-census.json`：

- 237/237首个u32=2；237/237没有字面`MTLB`或原始LLVM `BC c0 de`魔数。
- 全部按完整内容SHA去重得到146个不同payload；33组跨多个文件名内容完全相同，
  最大一组19个名字。路径名多数为具体渲染pass名称，而不是hash形式的shader变体。
- 全部第3个u32记作N；文件尾部恰好是u32(N+1)，后接N+1个little-endian u64，
  值为`0,8,...,8N`。例如`airpocketdepthbottom`长度2096、N=18，表从1940开始，
  值0到144；`arealightobject`长度1716、N=9，表从1632开始，值0到72。
- 这些是全量验证的字节模式，不代表已知N、表基址、字段、引用目标或引擎加载语义。
  文件不像独立可直接喂Metal的MTLB；但没有魔数不能排除压缩/编码的其他内容，也不能
  断言已经证明只是metadata或它们不需要fast-math。
- 对第一条例子整段`data[8:]`在28,080条已清点含库条目中精确搜索，0命中；只排除
  那一段以完整相同字节直接嵌入，不能排除字段编码、路径引用或关联表。

重复可查：
```sh
vendor/venv/bin/python tools/cd_plugin/research_shader_gaps.py \
  '<game>/packages/0017/0.pamt' \
  build/cd-local-shaders-20261110-final/non-standalone.json \
  --out build/cd-shader-gaps-20261110/new-census.json
```

## 4. 历史：当时规划的最小取证方案

在单独显式开启的研究模式中，保留原样转发，对同步/异步source、file/URL和Metal4
compiler library描述符记录调用者镜像归属、源哈希/长度、路径、返回状态及编译选项；
捕获源码正文须单独考虑数据归档和访问范围。异步调用分别在返回/回调时记账，不能
变更回调语义或对象生命周期。对type-2，观测资产路径加载与紧邻的函数、library创建
关系；不可先假设是代码或直接修改文件。

目标程序深度反汇编Ghidra首次导入在900秒超时；未取得伪代码或引用结果，不把失败
当作“没有调用”。已按服务建议更新后续启动超时并关闭会话；本轮结论基于静态
符号、SDK、已有运行时日志和全量文件结构检查，未新增注入。

## 5. 后续已实现：显式只读定向取证

`CD_SHADER_TRACE=1`独立开启，不要求`CD_TEXPROBE`，默认关闭；不保存MSL源码正文，
不改传入源码、编译选项或加载路径。默认fast-math替换依旧独立生效；只读取证指新增
hook不改变编译/加载参数，不意味着其他已开启功能被关闭。

```sh
CD_SHADER_TRACE=1 /Volumes/LexarSSD/Library/emu/tools/cd_plugin/run.sh
```

用户原有HiDPI/FI/鼠标开关可照常保留；如果需要本次完全不运行fast-math，须显式
`CD_FORCE_FAST_MATH=0`（不建议擅自更改当前测试条件）。日志仍是
`~/Library/Logs/cd-plugin/texprobe-<pid>.log`，grep `[shader-trace]`。

- 覆盖device source sync/async、file/URL sync、Metal4 compiler descriptor sync/async。
- 每次记录caller栈最多32帧的镜像/偏移/可用符号、源码UTF-8 SHA/长度（>1MiB只报too_large）、
  路径或URL、descriptor name、显式/nil options、mathMode、mathFloatingPointFunctions、
  languageVersion、optimizationLevel、libraryType、preserveInvariance、macro数量及描述SHA。
  macro描述SHA是标识，不保证跨进程描述排序稳定；没记录macro具体键值，也不是完整选项快照。
  nil表示默认选项，其具体编译器默认不可从nil直接读出。
- 单个事件最多512个，超额打日志；大字符串/路径会截断标记。包含绝对路径及可能的URL，
  分享日志前检查隐私；不记录源码内容，也不另建shader源码文件。
- `id/parent`反映同线程嵌套；异步回调有独立结果记录，同线程嵌套data会标出parent。
  跨线程内部调用不会自动连成父子链；计数不能当唯一源码数。`error_present`只判断错误
  是否存在，错误正文不采集；正常return不会读可能未初始化的NSError槽。
- scanner在启动50ms后开始，随后只在新镜像出现时补挂，并非dyld启动全覆盖；hook日志
  与scanner结束时各入口挂钩数用于核对。未出现事件不证明没有更早调用、未覆盖实现或
  未拦截其它API；backtrace未必有符号，异步回调归属也不能替代提交调用栈。
- 支持`CD_TEXPROBE=1`并存；独立trace模式下也能单独开启；标准日志周期汇总不要求析构。
  所有观察均会造成额外backtrace/哈希/同步文件日志开销，不用于性能A/B。

验证：`tools/cd_plugin/test_shader_trace.m`真实Metal独立宿主，六类入口、显式/nil选项、
同步/异步失败原样传播、64次异步回调、Metal4→Metal3嵌套与caller栈通过；
trace关、trace+fast轻量、trace+fast完整探针三种模式均通过，data路径替换正常。
证据`build/cd-shader-trace-20261110/final-data-*.log`。测试没有启动游戏，也没捕获游戏源码；
后续游戏内归属结果见§6。

## 6. 定向取证首次游戏实测：PID 24573（游戏运行中快照）

用户开启`CD_SHADER_TRACE=1`并启动游戏；本次只读`~/Library/Logs/cd-plugin/texprobe-24573.log`，
不暂停/重启游戏。读取时已观察13个begin事件：source 3、file 3、URL 7；均有成功return，
未见错误或事件上限。scanner_done报告source/source_async/file/URL各2个类、Metal4两种
descriptor入口各4个类挂钩。读取时还没有Metal4 descriptor或source async事件，不等于游戏
从未调用：扫描有50ms启动空窗，且只覆盖当前类、入口与已经过的场景。

| id | 类型/归属 | 实际证据 |
| --- | --- | --- |
| 1 | file：**游戏自身** | `CrimsonDesert_Steam.app/Contents/Resources/default.metallib`；直接caller是游戏镜像，return成功 |
| 3、5 | source：**Metal HUD** | `libMTLHud.dylib`的`HUDUIOverlayGetPipelineState`，相同SHA；`mathMode=2`，即SDK的`MTLMathModeFast` |
| 4 | source：**Metal HUD** | `_HUDUIDownloadPipelineForPixelFormat`；options=nil，不能从nil推断mathMode |
| 2、6、7、10–13 | URL：**MetalFX** | `default.metallib`及`brnet_ane.mtlpackage/`；分别来自时域超分或帧插值初始化，return成功 |
| 8、9 | file：**MPS/MPSGraph** | `MPSNDArray.framework`和`MPSCore.framework`的`default.metallib`；栈进一步通向MetalFX时域超分初始化 |

这次source=3恰与旧会话source=3数量相同，且本次全部归HUD；**不能据此证明旧会话
三次一定同源**。本次三次file中有一条是游戏包自带库，不应再统称全为系统库。
URL路径是来源证据，栈中更深处出现游戏帧只说明游戏触发了系统框架，不等于shader
属于游戏本体。

游戏`default.metallib`原SHA已在10261 manifest，但`file`入口只读记录、不做替换；
本次id=1调用期间没有`[shader-trace] nested_data parent=1`，因此**没有观察到经现有data
hook替换**，不能说此库已实际应用fast-math。嵌套标记只关联同线程；不能排除跨线程或
其它未观察加载路径。是否应新增定点file替换需单独设计并验证，不要拦系统MetalFX/MPS。

本会话fast-math日志至少`hits=49000`，无fallback日志；这些为data入口的库加载请求，
非唯一数或性能量化。记录时无源码正文。鼠标日志成功解析三个原函数，但没有看到
“保护已启用”日志，不能据此宣称保护已开启或失焦行为通过。

## 7. 游戏default.metallib file替换试验：原库已是同一fast IR，不部署

用户要求针对该文件补file替换。独立宿主中实现并验证了限定应用自身
`Contents/Resources/default.metallib`、匹配原SHA、损坏/拒绝回退的方案，
但审查该库的重建过程发现**没有实际新增fast-math标记**：

- 原库SHA `36191ff9dae8968249c669b67eacb1bdfd5037d33e58d21898b4c3fc567ff791`；
  22个模块的`control-N.ll`与`fast-N.ll`逐字节相同。
- 模块15中唯一被计为`existing_bundles=1`的是原本就已经为
  `fmul fast <4 x float>`的指令。现有正则把已有`fast`替换成`fast`也计为一次改写，
  不是实际标志变化。
- `control.metallib`与`fast.metallib`均为SHA
  `2add7b448bbe2ac6093595c8f5ebf93422667da336dcf5d9694fbd6d8eb28cc6`，
  均为重链输出且与原库哈希不同；不能因哈希不同称生成了新fast优化。
- 尽管试验版在独立宿主的替换、关闭、非目标路径、空manifest、损坏与Metal拒绝回退
  均通过，替换相同IR重链库没有已知fast-math收益，却可能改变文件加载上下文或后续PSO。
  因此**没有部署file替换**，游戏继续按原file接口加载，原文件、默认包及运行中进程未改。
- 这只说明当前改写规则对该库没有实际文本变化，不证明所有运算已为fast，亦不证明
  额外重链优化有益或无害。后续全量复核确认10261项中只有此1项IR无文本变化，
  详见`cd-fastmath-full-audit-20261110.md`。

试验日志`build/cd-file-fastmath-20261110/host-*.log`，22模块IR和库保留在
`build/cd-all-air-rebuild-20261110/36191ff9dae8968249c669b67eacb1bdfd5037d33e58d21898b4c3fc567ff791/`。
