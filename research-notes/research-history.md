# Private historical research — not publication-ready

## 9. Crimson Desert 游戏程序和资产研究线（Pearl Abyss PA 引擎）

对象：`/Volumes/LexarSSD/SteamLibrary/steamapps/common/Crimson Desert/`（Steam 版，2026-11 时为 DLC 后构建）。
分两块：**程序研究**（二进制符号、运行时 hook、窗口/游戏模式行为）与**资产研究**（PAZ 档案格式与解包）。
历史用途参照：赤血沙漠原生 Mac 版曾作为游戏模式窗口化的反推参照系，见 `docs/yuanshen-ipa-packaging-20261011.md` §3.11。

### 9.1 程序研究（2026-10-03 起的既有成果）

| 产物 | 内容 |
| --- | --- |
| `tools/HStool/` | 唯一的 Python 工具包：PAMT/PAZ/pathc/papgt 读写与提取（见 §9.3） |
| `tools/cd_console/cd_console.m` + `.dylib` | Objective-C 注入器：按 `__TEXT` vmaddr 定位游戏镜像、inline hook（16B `ldr x16/br x16` + trampoline）、采样 pa 引擎事件分发器的 `x0`(bus) / `x1`(事件名) / `x2`，日志写 `/tmp/cd_console.log` |
| `docs/yuanshen-ipa-packaging-20261011.md` §3.11 | 反向工程结论：PearlAbyss 引擎用 NSWindowDelegate **自定义全屏动画协议**（`ToggleFullscreen` / `EnterFullScreenJob`）实现"isFullScreen=YES 但窗口保持原尺寸"，从而在普通窗口下仍拿到 gamepolicyd 授权 |

`cd_console.m` 里两个已标定的链接期地址（版本相关，游戏更新后必须重新标定）：

```
EVT_DISPATCH_LINK  0x10317f96c   事件分发器（ShowDebugConsole 分支 0x103eea768 处 bl 而来）
CONSOLE_BIND_LINK  0x103eea69c   控制台绑定函数
```

构建/注入：
```bash
clang -arch arm64 -dynamiclib -O2 -framework Foundation tools/cd_console/cd_console.m -o tools/cd_console/cd_console.dylib
codesign --force --sign - tools/cd_console/cd_console.dylib
# 注入走 DYLD_INSERT_LIBRARIES（构造函数内含 30s 轮询 waiting 线程，兼容游戏镜像晚加载）
```

### 9.2 资产布局

```
packages/NNNN/N.pamt + N.paz     27 个目录、~139 GB；pamt=索引，paz=数据
packages/meta/0.pathc            纹理注册表（7.6 MB）
packages/meta/0.papgt|0.papk|0.paver   未解析的小 meta 文件
```

### 9.3 资产工具

**工具职责边界（2026-11-11，用户明确要求）**：`tools/cd_plugin/`只负责启动游戏这条
运行链；`tools/HStool/`负责游戏外的离线包体和二进制工具。归档解析、shader清点/
提取/解码/改写/重建/离线打包等应以HStool为归属，不再往cd_plugin新增离线工具。
HStool不启动游戏、不注入/附加运行中的游戏、不自动部署生产替换包。启动器所需的
现有运行时插件/注入实现不因本条擅自删除或停用；live LLDB/捕获/运行时诊断不混入
“离线HStool”。目前cd_plugin仍有历史离线脚本及兼容转发尚待后续整理，此条只明确
职责，不冒称已完成全目录迁移，也不授权移动既有build产物或改变已稳定部署路径。

**Python 版（`tools/HStool/`，唯一在读路径）**：依赖 vendor/venv 里的 `lz4` + `cryptography`。模块 `crypto` / `vfs` / `pamt` / `paz` / `pathc` / `papgt` / `analyze_local_shaders` / `inspect_air`，统一入口：

```bash
python3 -m tools.HStool archive list   <game>/packages/0000/0.pamt [--stats] [--filter '*.xml']
python3 -m tools.HStool archive get    <...0.pamt> <entry-path|glob> -o out/
python3 -m tools.HStool archive unpack <...0.pamt> -o out/ [--filter ...] [--jobs 8]
python3 -m tools.HStool pathc  dump    <game>/packages/meta/0.pathc [--pamt ...] [--sample N]
python3 -m tools.HStool pathc  check   <...0.pathc> [--pamt ...]        # 返回码即结论
python3 -m tools.HStool papgt  dump    <game>/packages/meta/0.papgt
python3 -m tools.HStool papgt  check   <...0.papgt> [--packages ...]   # 重拼往返 + pamt CRC 链
python3 -m tools.HStool doctor         <game>/packages                # 游戏更新后第一个要跑的
python3 -m tools.HStool shader analyze <...0.pamt> --out OUT [--sample 128] [--jobs 8] [--resume]
python3 -m tools.HStool shader inspect <metallib|directory> --out OUT [--llvm-dis PATH]
```

**Shader工具整合（2026-11-11，用户要求）**：`analyze_local_shaders.py`及`inspect_air.py`
的实现已迁入`tools/HStool/`，统一入口为上述`shader analyze/inspect`，保留原参数与
输出格式。依赖worker迁为`tools/HStool/_shader_workers.py`，多进程/检查点帮助器的
唯一实现迁为`tools/HStool/_multicore.py`；HStool不反向依赖cd_plugin。cd_plugin原四个
文件只留兼容转发，旧CLI/import仍可用，不保留重复shader实现。select_compute_air、
select_all_air、batch_rebuild_air已引用新实现并将其真实源码加入工具签名。
帮助器signature也包含自身canonical源码，避免兼容转发掩盖实现变更；此次迁移会使
旧输出目录resume identity不匹配，明确拒绝混用，需新输出目录。未删除旧结果。
新增`tests/test_hstool_shaders.py`6项全过：合成131条归档（130主库条目去重2库+
1条无独立MTLB）、真实spawn jobs=2、断点续跑、损坏缓存修复、旧CLI在非仓库cwd
调用、统一CLI、AIR wrapper边界与未知解码、原archive命令不变。原test_multicore.py
4项（含真实5库重建/并行/续跑/打包回归）全过。另用保留的原游戏库
`9862fec480c3114461eb39b342ca9aba900ff27d16667d65343359814c74f97f`做新CLI冒烟，
1模块解码成功、838条数学证据；临时输出已由测试自动清理，没有重跑全库或GPU工作。
未改shader内容、生产包/插件/启动配置、真实游戏资产或存档，未启动/附加游戏。

**整合后旧入口删除（2026-11-11，用户明确要求）**：已删除
`tools/cd_plugin/analyze_local_shaders.py`及`tools/cd_plugin/inspect_air.py`两个兼容转发，
仅保留HStool对应实现及统一shader CLI。此前“旧四文件均保留转发”是历史状态；
`_multicore.py`和`_local_shader_workers.py`的兼容导入仍保留，未扩大删除范围。
测试同步移除对已删入口的依赖，6项HStool shader测试全部通过。

**剩余历史离线工具迁移并删除旧文件（2026-11-11，用户明确授权）**：已将cd_plugin中
14个离线脚本迁入HStool：audit_fastmath_changes、batch_rebuild_air、
build_metalfx_auto_zero_fix、diagnose_air_counts、make_fp16_bounded_color、
make_fp16_color_candidates、package_fastmath、package_link_optimized_candidates、
read_image_strings、rebuild_air_experiment、research_shader_gaps、select_all_air、
select_compute_air、try_fp16_mips（均.py）。同时迁入5个离线Python测试
test_all_air/test_fastmath_rewrite/test_fp16_bounded_color/test_fp16_color_candidates/
test_multicore，以及10个必要宿主/fixture/比较器文件：compare_f32.c/.h、
test_compare_f32.c、fp16_fma_bench.m、fp32_fma_bench.m、test_air_dispatch.m、
test_fp16_dispatch.m、test_metalfx_exposure_zero.m、validate_air_library.m、fastmath_smoke.metal。
共29个文件均从原目录移除，不留转发；又删除`_multicore.py`和
`_local_shader_workers.py`旧兼容层，统一使用HStool包内相对导入。

新增HStool `shader`子命令：select-all/select-compute/rebuild/audit/diagnose-counts/
package/package-link-optimized/fp16-colors/fp16-bounded/fp16-mips/rebuild-mips/paair-gaps/
build-metalfx-auto-fix；新增`binary strings`。各工具原参数/验证语义由lazy路由转发
给其main(argv)，`--help`不会编译/读取游戏或加载镜像。也可
`python3 -m tools.HStool.<模块名> ...`；原直接cd_plugin脚本路径不再有效。
read_image_strings原本就会在自己宿主dlopen显式镜像，不是静态文件解析器，也不附加
运行中的游戏；迁移后只在明确调用main时执行，import无加载/解析参数副作用。
重建/候选/打包仍只生成离线产物，不调用部署，不改run.sh默认包。
cd_plugin保留启动/注入/配置修复、live LLDB以及这些运行时功能的回归测试；
test_metalfx_auto_zero_fix.py的离线GPU宿主源码引用已改为HStool路径。

7项HStool CLI/迁移测试、22项迁移后离线测试（含经统一CLI的真实5库重建/打包/
并行/续跑回归）、27项启动器stub测试全通过，共56项。8个迁移C/ObjC入口的clang
syntax-only均通过，未运行FMA负载/游戏shader dispatch。14个新增工具的--help及
模块import均测试，未发现tools/tests中指向旧离线文件的执行引用。移动会改变旧工具
签名/身份，旧输出resume不混用，原build研究数据不移动/删除。
生产dylib SHA仍dc1fc2a...；fast-math manifest仍7bd8e4...；Bloom manifest SHA
`f6abf292db37ad624b54ade445e60830adaa8c1e4daae4a8bdac6726d1bef8bb`；auto修复库仍
ccdba239...，运行期绝对补丁路径未改。未启动/停止/附加游戏、未新capture，未改
真实设置/存档或生产部署。此前本AGENTS中的cd_plugin离线脚本路径均属历史记录，
以后以HStool同名模块/统一子命令为准。交接仅更新本AGENTS。

**`.paair`公开研究检索（2026-11-11，用户要求网络搜索）**：精确`.paair`及
Crimson/Metal组合的websearch未返回结果；GitHub issues搜索`"paair" "Crimson"`、
`"paair" "Metal"`、`"pareflect"`均0结果。已直接读取Ratty123/CDMW-Full的
`docs/crimson-desert-research.md`及`cdmw/core/archive_shader_preview.py`：当前公开
研究针对Windows `.padxil`，后者SHADER_CACHE_EXTENSIONS仅`.padxil/.pars`，描述
36B PASC v8头+DXBC/DXIL；所读文档/解析器未提paair/pareflect，不能套该布局到Mac。
CDKit-Releases wiki/Game-Files亦明确shader为shadercache__/d3d12/windows下padxil，
可展示反汇编但shader只读，不是Mac PA AIR解析器。可借鉴Windows侧封装/反射对照
思路，尚未取得type2/PA尾部的外部字段定义。**没有找到可核实的专门.paair公开
格式研究，不等于已证明网上不存在**；GitHub全站code搜索需登录、grep.app返回429
安全检查，检索覆盖受限。未下载/执行社区工具，未改HStool或生产部署。
来源：https://github.com/Ratty123/CDMW-Full/blob/main/docs/crimson-desert-research.md 、
https://github.com/Ratty123/CDMW-Full/blob/main/cdmw/core/archive_shader_preview.py 、
https://github.com/Moon-yungg/CDKit-Releases/wiki/Game-Files 。

**借鉴Windows封装/反射方法的只读比较（2026-11-11）**：新增HStool
`shader compare-containers <pamt...> --out OUT --sample 256 --jobs 4
--air-corpus build/cd-all-air-rebuild-20261110 --all-reflection-headers`，实现
`compare_shader_containers.py`。Windows侧只借鉴CDMW公开的PASC v8长度/偏移/digest与
DXBC HASH/阶段交叉核对方法，不套布局到Mac；可接收将来合法提供的Windows索引。
本地packages/*/*.pamt清点仅0017含28317 paair/24424 pareflect，未找到padxil/pars；
本轮未清点dlc子树，也没有Windows样本，**没有完成真实跨平台配对**。

最终报告`build/cd-paair-container-compare-v3-20261111/report.json`：1480条分层确定性
paair样本（其中237条无MTLB）+全部24424反射，零解析异常。所有pareflect均符合
`u32 header_bytes = 8 + 16 * u32_count`，其后count个16B块，再在header_bytes偏移
读u32，均等于`文件长度-header_bytes`。count分布0:10、1:9726、2:14196、3:409、
4:82、5:1；count0的10条都是33B、内容相同。16B块只叫候选digest/标识，算法和
归属未确认，不能因长得像hash就定为DXIL HASH或MD5。初轮只试24B头仅98/256匹配，
随后按多块公式修正并全量验证，旧v1/v2保留历史，不作最终布局证据。
256条反射样本按u32长度前缀定位资源名（251条命中），可见常量buffer/采样器/纹理
重复名；目前只是名字定位，不是已解析完整binding记录/记录条数。全量计算16B候选
与body MD5/截断SHA的简单假设，未据此宣布校验算法。文件名直接stem无一匹配；
两种明确hash列组合尝试仅一列90匹配/28080，不足建立通用paair→pareflect映射。
1243条含7字段文件名的paair样本第三字段均匹配头type；type5/offset24抽样256条
头+8/+12/+16的三整数乘积与既有AIR max_work_group_size 256/256吻合、零冲突。
可称“候选线程组三维”，尚未独立证明各轴、实际dispatch或所有变体适用。
237条无MTLB的type2语义、其它type尾部及反射资源记录仍未知，没有被上述公式解开。
11项HStool shader/新增容器测试通过（Windows仅owned synthetic fixture），不运行
社区代码、不改资产/生产包/插件、不启动或附加游戏；后续优先追16B块与库内部身份
关联及名字后的固定记录，不凭少数文件名重合强配shader。

**登录后GitHub代码检索补充（2026-11-12）**：用户完成gh登录后只读执行代码搜索，
没有改账号配置/发布内容。`".paair"`、`paair Crimson`、`paair metal`及限定CDMW的
paair/pareflect均无结果；裸paair主要为无关单词命中。pareflect找到新相关资料：
NattKh/mod-workbench的`mod-workbench/FILE_FORMAT_CATALOG.md`（提交
f3acf462cf5b50bef985f6f2a84a1c8a7e82c11b）标为Reflection probe baked data，列Mac
链接地址0x103440FA4但称graphics/out of scope；exodiaprivate-eng/dmm-parser的
`docs/MOD_AUTHOR_GUIDE.md`（60b81a256385e74793581f061735ba8fd8ccbffc）也标reflection
probe/cubemap metadata；NattKh旧GUI文件只有扩展名标签。**三处都不是已核实的
shader反射记录解析器**，且其“环境反射探针”解释与本地shadercache__/metal/osx/reflect
样本中明确的SceneConstantBuffer/采样器/纹理绑定名字不一致，不能据标签改判本地
数据语义。地址版本/函数归属未验证，不直接套用。检索限制由未登录改为GitHub索引
自身覆盖边界；仍未找到专门paair格式代码，不能称穷尽所有公开研究。未下载执行
社区代码或修改工具/生产部署；后续可把所给地址当待核线索，不当权威结论。

**游戏读取函数离线初定位（2026-11-12，用户要求CPU多核）**：当前游戏SHA仍
f3071a...。REA open成功，但首search_strings导致Ghidra导入/分析达到900000ms启动
预算返回provider_timeout，未取得字符串Evidence；按错误指引把下一次启动预算调为
1800000ms并close_binary释放会话，本轮没有再次整库导入。改为HStool
`binary trace-shader-readers <Mach-O> --out OUT --jobs 8`，实现
trace_shader_readers.py：mmap只读__text、8个spawn进程分区扫ARM64 ADRP+附近ADD，
0.521s完成轻量引用筛选（非Ghidra全分析加速对比）。2项synthetic扫描测试通过。
产物`build/cd-paair-readers-20261112/references.json` pin游戏SHA；__text与llvm-mc
object仅为离线反汇编中间件，保留原低12位页对齐，地址基准见disassembly-base.json。

找到cstring `paair`=0x107dc3345、`.pareflect`=0x107dacad6；后者ADRP/ADD引用为
0x103ef1038/0x103ef103c。但局部代码看起来是初始化/注册（随后传入字符串及标志），
**不是已确认的反射字节读取函数**。paair没有被该局部ADRP+ADD模式命中，不能说无引用。
原始8字节指针搜索也未命中，未覆盖链式fixup/间接表/完整寄存器传播。
符号表发现真实命名ShaderCacheBlobLoader：loadFromResourceLoader=0x102d52b10，
loadFromFileLoader=0x102d52e48，findCache=0x102d52e1c，findCacheWithPostfixedName=
0x102d52c54，另有分布式/Metal转换命名入口。resource路径先虚调用+0x78做检查，
再创建24B MemoryBlock包装并虚调用+0x48取数据；file路径走文件加载辅助函数。
这些是“取得整个blob”的入口，尚未确认其下游type分派、长度推进及反射记录解析。
局部反汇编保存在ShaderCacheBlobLoader.txt和reflect-reference.txt。社区旧地址
0x103440fa4在本版本落入字节数组复制/增长相关片段，不能据旧地址直接命名反射loader。
**本轮尚未确认type、尾部、16B块的实际读取语义**；后续应追blob返回消费者及
Metal库创建的上游，而非把扩展名注册函数当parser。未启动/附加游戏，无GPU工作、
未改生产部署/系统文件。只在HStool增加只读工具，交接仅本AGENTS。

**blob消费者追踪补充（2026-11-12）**：新增HStool `binary trace-blob-calls`
（trace_blob_calls.py），8进程mmap扫描__text的直接B/BL，目标
0x102d52b10/0x102d52e48/0x102d52e1c均零直接调用（blob-callers.json）。这只否定
直接调用路径，不证明函数未用，可能内联/虚调用/间接表；没有凭最近符号给消费者命名。
扩展原字符串扫描`--needle`，8进程约0.449s找到newLibraryWithData:error:字符串
0x107d9348b及引用0x103ebe2dc/0x103ebe2e0；反汇编显示这里只是选择子注册，
返回值存入0x108fe0378，不是Metal库调用本体。附近候选反汇编保留
metal-library-selector.txt、cache-path-builder.txt、metal-parser-region.txt。
针对该槽的局部ADRP+LDR扫描未命中（另作最长64指令宽窗仍零），尚未覆盖LDP/
结构基址传播等，所以不能叫“没有消费者”。没有从这些结果确定实际type跳转、
游标读长度、尾部或16B块读取。后续需结构基址/间接表数据流，或受控重新配置的
深度反编译；不再把命名blob入口当作已闭合的parser。3项ARM64合成测试通过，
含BL/B与间接BLR排除；未启动/附加游戏、未改生产库/设置、未新capture。

**结构基址传播突破到实际type读取（2026-11-12）**：新增HStool `binary trace-dataflow`
（trace_arm64_dataflow.py），8进程只读mmap，支持ADR/ADRP→ADD→MOV→LDR/LDP及已映射
raw pointer槽；调用清caller-saved、分支和未知指令清事实，不猜chained fixup、不作
完整CFG合并。扫描1502个raw pointer槽供候选传播。5项synthetic测试通过，含结构
ADD、LDP第二槽、调用clobber、未知/分支失效及原始指针间接加载。
本次命中newLibrary选择子槽0x108fe0378的3个加载点0x103e7e11c/0x103e7e2b0/
0x103e7e3a0；实际是ADRP x25→ADD x25,#0x378→LDR x1,[x25]，旧ADRP+单次LDR
匹配遗漏中间ADD，不能把此前零命中当作该槽真无引用。后续同一函数更多加载重用
x25，保守分支清事实会漏报，反汇编已人工跟踪，扫描数量不是调用总数。

真正头读取函数0x103e7d75c：先调用0x100eb1a94从流读4B到输出对象起始type，
对0/1/2/3/5/7/8有明确分支，其余经默认路径；不能凭0..8全存在称每种都已解释。
type5在type之后再读4B到对象+8，然后依次4B到对象+c/+10/+14；总消耗20B，
和实物24B主MTLB前缀最后4B为库长相符。对象偏移不是文件偏移，勿直接混写。
该函数由0x103e7e020消费者调用：输入x4所指结构的[+0]指针、[+8]u32大小初始化流，
然后头解析。其后读4B库长，取当前位置指针喂dispatch data创建，再通过已定位的
newLibraryWithData:error:选择子调用Metal库创建，最终将流位置设为原位置+库长；
后续还有多个可选长度前缀库分支。这里已是数据消费链，不是字符串注册推断。
消费者还检查另一对象+0x4c==6分支（不可叫blob type6），不能把它和头type混淆。
关键反汇编metal-library-consumers.txt、blob-header-dispatch.txt、stream-primitives.txt，
精确地址ledger在reader-ledger.json，均位于build/cd-paair-readers-20261112。
流对象布局由代码确认：+0x20=源指针、+0x28=u32总长、+0x2c=u32位置；
0x100eb18bc取位置、0x100eb18c4设位置、0x100eb18d4返回源指针+位置；
0x100eb1a94设置read长度4并跳vtable+0x30，0x100eb19d4长度1。
流构造所设vtable+0x30槽0x108197778原值0x20000000eb1858，与
0x100eb1858的边界检查/逐字节复制/游标推进实现吻合；这里记录特定槽的编码候选，
没有把mask+imagebase普遍当完整chained-fixup解码器。
**仍缺**：通用ShaderCacheBlobLoader到该消费函数的完整对象链、type2无MTLB的具体
意义、尾部资源表、pareflect头16B块的消费分支，未宣称全部parser完成。游戏SHA仍
f3071a...，没有系统API调用改写、游戏启动/附加/部署或GPU工作。交接仅本AGENTS。

**237条具名paair已分离为根绑定记录并完成无修改往返（2026-11-12）**：用户要求
按实际读取分支单独解析、先逐字节重建再谈写回。关键纠正：这237条无MTLB具名文件
不能套0x103e7d75c的hashed shader-stage type2头；两类首u32恰同为2但读取路径不同。
真实残留符号`onProcessingBindPrecompiledRootSignature`入口0x102e621a0为尾跳
0x1029c4a84，再调用0x102d56e4c，取loader对象虚表+0x10；对象创建分支
0x102d56cf8→0x103e7db18设置虚表0x108674ce8，其+0x10槽
0x108674cf8原编码0x10000003e7dc0c，对应0x103e7dc0c读取器。
该读取器通过资源exists/load虚调用取得MemoryBlock，初始化stream后读两个u32，
依次调用0x103e7d168、0x103e7d488、0x103e7d678，分别为参数数组、52B记录数组、
u64数组。根签名绑定路径提供语义归属，不再仅凭名字/尾部猜“缺失shader”。
局部证据新增bind-precompiled-root.txt、root-cache-loader.txt、root-loader-object.txt、
root-binding-stubs.txt、metal-reflect-arrays.txt，位于既有cd-paair-readers-20261112。

HStool新增paair_root.py及`shader paair-root <具名.paair或PAMT> --out <全新JSON>
--jobs 8`。结构：两个raw u32（首值只支持2，第二数值不强命名flags）、参数数量，
每参数kind/visibility_raw；kind0读range数量及每range六u32，kind1读三u32，
其它已知kind2/3/4读三u32（现有样本仅0/1/2）；随后数量+每条13个32bit字、
数量+每条u64。52B记录中的浮点保持原始bit，不经float格式化；枚举/单位未全确认，
结构符合根签名参数/静态采样器布局但不借D3D12名字强认每字段。所有数量受剩余
字节/65536项和16MiB总长限制，截断、未知kind/header、尾随字节均拒绝。
PAMT模式只选择无下划线的具名.paair这一已观测类，不吞入哈希命名的28条stage type2。
参数数组读取器来自明确kind分支；不是仅把剩余字节当opaque保存来冒充解析闭合。
reconstruct仅从解析字段重新struct.pack，要求结果SHA等于原始SHA，修改字段拒绝；
无编辑参数、资产输出、部署或写回接口，CLI仅可写全新JSON分析报告。

8进程全量结果`build/cd-paair-root-20261112/report.json`：237/237严格闭合，
237/237字段重编码与原文逐字节相同，146种不同载荷；kind0参数3019、kind1 235、
kind2 372，237条尾部均N+1个u64且0,8,...,8N。尾部“参数索引到8B槽位”的解释
仍需消费代码进一步证明，不能把步长观察直接叫资源地址。第一u32=2也不擅称版本2，
只明确它在根绑定载荷而非shader stage header语境中读取。
6项新测试（全部截断边界、未知头/kind/数量、尾随、拒绝修改重编码、浮点NaN/
signed-zero位保持）及7项HStool CLI回归通过。未改pamt/paz、保存明文shader包或
写入真实资产；未启动/附加游戏/新capture，生产dylib SHA仍dc1fc2...。
结论：237条是已确认走预编译根签名绑定路径的结构化记录，不是待拼接的MTLB；
无修改重建已通过，但**不授权或证明修改后的游戏接受性**，暂不制作通用写入器。

**优先研究修改后封装/游戏接受性（2026-11-12，用户要求）**：新增实验性
HStool paair_repack.py，统一`shader paair-repack <副本.paair> --library <metallib>
--source-sha256 <原SHA> --out <全新离线目录>`。只支持已追代码的type5：保留前20B、
校验原/新MTLB magic及自身u64长度、重写offset20的u32库长、替换MTLB并原样保留尾部；
未知尾部只保留不宣称已验证其语义/校验和。CLI pin原SHA、拒绝已有输出/Steam安装
路径，仅生成candidate.paair与报告；不写PAMT/PAZ、不部署，不是通用PA封装写入器。
原样往返测试是字段pack+区段拼接，未声称已解析整个MTLB内部/尾部。

实际离线候选`build/cd-paair-repack-research-20261112`：原包路径
`shadercache__/metal/osx/0d0eaf0a_85889432_5_9d8a70c0_3_deba1dcd_deba1dcd.paair`，
原MTLB 22c23ae...（BloomExtractCS），换既有fast库a5483c...（本轮未重新改写shader）；
原paair SHA7bee0e27...、5552B，新SHA39a1ec0a...、4816B，头[5,1,16,16,1]和4B
尾部保留，原样重建字节一致。原PAMT登记LZ4存储4703B/展开5552B，新LZ4 HC1/3/6/
9/12为4138/4130/4127/4126/4126B，因此**不能直接写原PAZ且保持PAMT尺寸**。
本轮未补零、修改PAMT/认证链、截断/伪造库长或尝试安装。4项新合成测试通过；
候选内fast库独立Metal加载/compute PSO成功，但**只是库有效，不是paair游戏接受性**。
HStool仍只制作离线候选；要真正验证封装必须在游戏package resource loader层投喂
完整paair并让原parser消费（需另做运行期工具/单文件可回退测试），不能拿现有
newLibraryWithData哈希替换当成封装验收。该投喂实现目前未完成；未启动/附加游戏，
未改生产包/插件/用户设置，未做新capture。当前结论是离线重封装可构造，投递/
原parser接受/画面验收尚缺，不宣称修改后的包已被游戏接受。交接仅本AGENTS。

**全类型无修改往返审计（2026-11-12，用户要求）**：新增HStool
`shader paair-roundtrip <0017/0.pamt> --out <全新目录> --jobs 8`，实现
paair_roundtrip.py，使用0x103e7d75c顺序读取宽度重编码头字段（保留float原始bit），
验证主MTLB内外长度，重写库长后拼接主库及原样尾部。**普通shader的MTLB内部和
尾部仍是原字节保留，此层往返不得冒称完整语义解析或修改接受验证**；具名根绑定
单独调用既有逐字段parser/reconstructor，不混为hashed stage type2。
报告`build/cd-paair-all-roundtrip-20261112/report.json`：PAMT SHA仍23da94e...，
28317/28317逐字节一致、0异常，type0..8均覆盖，数量分别7520/27/265/196/11089/
8996/97/91/36。其中type2包括237根绑定完整已观测grammar和28个shader envelope；
其余共28080条均明确标envelope-only。主MTLB偏移逐类25/61/33/37/8/24/8/40/28。
type0未知尾部合计984604B、type6合计2969076B，是后续多库/尾部解析的重点；其余
类型尾部合计均每条4B，本轮没有仅据长度就命名其用途。只审计已指定0017索引，
不扩大为所有DLC/版本/系统shader。新增4项全类型/坏长度/opaque深度/根绑定分离测试，
与既有root/repack共14项通过。未导出重建资产、未写PAZ/PAMT、未启动游戏/部署；
“全量通过”仅指上述无修改往返层级，完整尾部语义及修改后游戏验收仍待完成。

**完整paair原parser单次启动测试受阻（2026-11-12，用户授权制作并启动一次）**：新增
独立LLDB模式tools/cd_plugin/test_paair_live.py，未修改生产插件/run.sh。只在SHA
f3071a...游戏0x103e7e020入口、原blob长度5552且SHA7bee0e27...完全匹配时，使用
SBProcess.AllocateMemory/WriteMemory配置8192B进程寿命测试缓冲，将入口x4暂指向
完整4816B候选及ptr/u32-size view；候选SHA39a1ec0a...再次pin，不调用inferior
函数或表达式函数。仅一次匹配，不写原blob，不改PAZ/PAMT；这属于“原consumer入口
投递”，不是已实现package-worker路径重定向。观察header完成时stream SHA/总长/
游标，Metal库返回非nil、尾部后游标是否闭合及consumer返回值；不把它冒称PSO/
画面验收。观察最多90秒后清断点detach，候选内存保留到进程退出，避免悬空指针。
保持auto修复/Bloom/HiDPI/FI及90限速组合，关闭capture/完整探针，不自动读档/保存。
3项离线门控/候选view/错误停止测试通过，6处断点file地址绑定均为1，未启游戏dry-run。

随后按授权**仅执行一次**xcrun lldb启动：SBTarget.Launch返回
`process exited with status -1 (attach failed (attached to process, but could not pause execution; attach failed))`。
日志build/cd-paair-live-20261112/parser-215626-107150.jsonl仅launch_error，游戏stdout/
stderr均空；检查无CrimsonDesert_Steam进程、DiagnosticReports无对应游戏报告。
尚未安装parser探针/投喂候选，**不是候选被parser拒绝，也不能宣称游戏接受通过**。
没有重试/另开游戏/热附加，没有改用户配置或生产部署；后续需用户授权新的测试会话，
可考虑普通启动后限时附加或诊断debugserver暂停失败，不继续重复相同启动。

**普通启动后附加本轮未获parser结果（2026-11-12，用户重新授权）**：独立测试脚本
增加normal_launch=True，用subprocess普通exec后只AttachToProcessWithID同一PID，
不写run.sh/生产插件。原3项离线门控测试仍通过。仅执行一次该流程，正常启动
PID36771并附加成功（22:01:44），但工具120秒超时SIGTERM终止LLDB；最新日志
build/cd-paair-live-20261112/parser-220142-805665.jsonl仅normal_launch_once及
launched_once，没有substituted/header/library/consumer_return/summary/detached事件。
因此未取得候选投喂证据，不能声称原parser接受或拒绝；也未记录正常detach成功。
检查pgrep无lldb/debugserver，游戏36771仍在，ps状态U而非T，stderr在22:03:46继续
输出HUD初始化。没有重启或第二次附加，没有用户读档/保存操作、GPU捕获或磁盘包改动。
**纠正计时边界**：脚本90秒定时器原位于探针安装后，不覆盖安装阶段，本次总耗时
超过限时，不能称“严格90秒附加上限”。后续离线改为slide+绝对地址设断点、增加
每步安装日志避免隐式符号/函数解析；尚未再次运行验证是否解决安装阻塞。下次测试
需重新授权，对当前已运行PID可只附加、不重复启动，先解决setup deadline与可靠清理。

**LLDB测试可靠性整改完成、仅隔离宿主验证（2026-11-12，用户要求）**：承认旧90秒
未覆盖安装阶段属于实现缺陷，本轮不再启动/附加游戏。test_paair_live.py取消全部
启动分支，强制由run_paair_test.py --pid <明确PID> --seconds 5..90 --out <新目录>
外部监督入口调用；无监督token/deadline拒绝执行。用户环境/生产插件/run.sh均不改。
lldb_test_guard.py用父进程monotonic deadline覆盖LLDB初始化、附加、安装及观察，
不是目标Continue后才计时；到期只向自己创建的LLDB发送SIGINT，2秒后SIGTERM，再
2秒后SIGKILL，再等2秒，**工作期限之外最多6秒清理宽限**，不向目标发送信号。
显式target.detach-on-error=true、detach-keeps-stopped=false让debugserver失联时
分离而非杀目标；强制退出不冒称正常finally/detach成功，supervisor默认cleanup
verified=false。正常清理逐个尝试删所有断点，单次删除异常也继续并最终尝试detach。

地址定位改为模块slide+绝对指令地址，关闭preload-symbols、skip-prologue、nearest
code、external symbol lookup，memory-module-load-level=minimal。安装不再编译
断点条件表达式，在Python回调先筛长度/SHA。每阶段/每断点安装前后实时flush JSON，
带monotonic时间；核对磁盘Mach-O __text映射并在每处安装前验证内存4B指令与pin的
游戏SHA对应字节一致，未知地址/不一致拒绝。断点一创建就登记ID，配置中途异常仍
可清理。result.json只有header SHA、完整流闭合、非nil库、consumer返回1、无错误
且正常清理/分离均记录时才parser_checks_passed，超时/缺日志/LLDB退出0不算验收；
仍不代表完整PSO/画面/玩法接受性。外部强制清理后原候选分配保留至目标退出，
避免已切入候选后释放导致悬空。

真实可丢弃C宿主test_lldb_guard_host.c及故障worker/test脚本6种路径全部通过：
正常、安装异常、附加前挂起、附加后挂起、断点安装后挂起、Continue期间超时。
后4种工作期限6秒，SIGINT+SIGTERM后总约8.003–8.004秒退出LLDB；正常/安装异常
约0.181/0.171秒完成显式删除和detach。每例均用宿主自己读取断点所在指令的
原始word以及恢复后递增心跳确认仍活着、代码恢复，不仅用进程存在推断。
故障样本无worker finally日志时如实记fallback，实际恢复证据来自宿主；这验证当前
环境的隔离目标，不宣称任意系统/游戏永久不会卡住。6项Python门控/指令映射/
异常仍detach测试通过。结果build/cd-lldb-guard-20261112/results.json。
仅编译/启动自有fixture，不触碰真实游戏进程、shader dispatch、设置或存档；
生产dylib SHA仍99ecf38d...。完整paair候选游戏接受性仍待下一次获授权的受保护测试。

**战斗掉帧后授权附加：断点安装成功但无投喂记录（2026-11-12）**：用户报告激烈
战斗掉帧，要求继续paair实验并明确授权附加当前游戏。仅运行一次run_paair_test.py
--pid 36771 --seconds 30 --out build/cd-paair-guarded-live-20261112-a。create_target
约6.37秒、attach约3.76秒；slide=0x4cbc000，6处内存指令与pin源码全部核对，
断点安装约3ms完成，随后Continue。观察窗日志无substituted/header/library/return，
缺summary，不能据此计数所有实际入口调用，也不能当候选parser拒绝/接受证据。
外部监督30秒到期，SIGINT+SIGTERM后32.129秒退出LLDB，无正常detach日志；检查无
lldb/debugserver，游戏36771仍在，ps U而非T，保留为外部fallback而非显式清理通过。
没有重启、重复附加、读档/保存/UI操作、GPU捕获、真实包或生产部署修改。

本轮phase日志发现内部remaining约67654秒错误：系统python与LLDB内嵌Python的
monotonic epoch不同，旧跨进程绝对monotonic deadline不能相减。外部父进程自身
monotonic截止本轮正常有效，内部日志错误不影响其30秒监督。随后仅离线修改guard
为传Unix ns到期点及预算，子解释器转换为自身monotonic，remaining限制0..预算；
父进程monotonic仍为权威，不依赖墙钟变化。Continue前另加到期前1秒best-effort
Stop以争取正常finally，native阻塞仍由外部监督清理。新增不同epoch/过期/墙钟
回退clamp测试，原门控/指令映射/清理共7项通过，未再次现场执行。
本轮只证明定位/安装不再卡住，未验证完整候选或战斗性能；当前warm游戏可能不重载
这份启动期shader只是待核原因，不据无命中作确定结论。后续需受保护的冷启动覆盖
或真实会重载候选的场景（另获授权），不能无期限附加等待或声称实验已提速。

**再授权冷启动：未匹配候选但正常清理已闭合（2026-11-12）**：用户明确说已正常
退出游戏并允许继续投喂；检查无游戏后，新增显式--launch-once互斥于--pid，在
LLDB目标创建完成后才普通Popen一次再立即附加，无调试器挂起启动/自动读档。
仍须外部guard及SHA门控。保持原auto/Bloom/fastmath/HiDPI/FI/90组合，不执行
配置修复或修改磁盘包。7项原离线门控回归通过后，仅执行一次--launch-once
--seconds 60 --out build/cd-paair-guarded-cold-20261112-a，PID37673。
22:29:13普通启动后约83ms附加成功；60秒监督到期发送SIGINT，约60.054秒LLDB退出0，
worker日志明确断点删除/Detach success=true及cleanup_complete success=true。
summary calls_examined=11341、substituted=false、consumer_return_observed=false，
故仍无完整候选投喂，不是parser接受/拒绝，也不能据此假定该候选必在当前启动加载。
插件日志见约11000次原有fast库替换，这是生产路径，不算本候选验收。
后检查PID37673已无、无lldb/debugserver；stdout只有启动版本信息，stderr无
DeviceRemove/Terminating/abort，DiagnosticReports未见游戏崩溃报告。**游戏退出原因
未确认**，已询问用户是否手动关闭；未主动终止、再次启动或附加，不冒称正常一直在跑。
后续仅离线补入口size histogram、同尺寸SHA计数和冷启动child退出状态日志，避免
继续盲猜无命中原因，未现场重跑；回归7项仍通过。生产插件/PAZ/PAMT不变。

**非预期退出调查（2026-11-12，用户确认不是手动关闭）**：用户明确否认手动结束，
撤回此前把退出原因推给用户的措辞；该事实作为前提，不再追问。仅只读系统统一日志、
Steam日志、测试日志，无游戏启动/附加。已保存本次debugserver/游戏系统记录为
build/cd-paair-guarded-cold-20261112-a/exit-unified-log.ndjson与exit-neighborhood.ndjson，
精简证据exit-evidence.json。时间链：22:30:08.392635 debugserver收到D packet，
08.392639禁用break/watchpoint并detach，08.393957报
`ptrace PT_THUPDATE pid=0x9329 tid=0x2a03 signal=-1 Invalid argument(22)`，
08.394077 debugserver退出，worker 08.418215报告Detach success，系统WindowServer
08.448记录游戏37673进程死亡，LaunchServices 08.463记录exitStatus=0。
因此游戏死亡与detach约相隔55ms，与本次超时清理重合；**正常Detach返回不能证明
游戏存活/测试安全**，将该轮判为非预期退出的失败测试，未投喂候选。
Steam 22:30:10报ThreadGetProcessExitCode no such process及exit code -1，这只是
未取得状态，不能将-1解释为具体信号。没找到DeviceRemove/abort/OOM/游戏崩溃报告，
也没找到debugserver kill(k packet)日志；日志缺失不单独排除这些可能。
公开llvm-project/main的MachProcess::Detach源码本就使用thread_action.signal=-1
并ReplyToAllExceptions后PT_DETACH；RNBRemote区分D与k。该源码非本机Apple build
逐字节实现证据，**不能只凭PT_THUPDATE -1报错就宣布确定根因**。
[INFERENCE]首查内部Stop/父进程SIGINT/Detach期间待处理信号及游戏退出处理，而非
归因于未投喂的候选；目前尚无准确终止信号、waitpid状态或游戏exit调用栈，具体
writer/trigger未闭合。保留全部日志，暂停真实游戏调试测试，不以fixture恢复推断
本游戏安全；后续仅可先在隔离宿主检查启动父子关系/信号清理差异，不擅自重试游戏。

**中断/分离信号链隔离调查（2026-11-12，用户要求）**：新增仅自有fixture的
test_signal_chain_host.c（记录INT/HUP/TERM/CONT/USR1，INT时可exit(0)模拟敏感程序）、
test_signal_chain_worker.py及test_signal_chain.py；不执行/附加游戏、不修改生产插件。
比较外部父进程启动与LLDB内Python Popen启动，直接停态detach、Timer Stop、显式
suppress INT、父监督SIGINT等共7例。7例宿主均存活、信号日志为空，LLDB当前默认
SIGINT stop=true/notify=true/pass=false；不能据此声称父SIGINT必然传给游戏。
本机统一日志显示**这7例也报PT_THUPDATE signal=-1 EINVAL但宿主不死**，反证
该报错不是退出的充分条件。保存debugserver-detach.ndjson及各例gdb-remote packets。
“由LLDB内Popen启动后父退出”单独未复现致死，也不能直接归因为父子生命周期。

发现明确测试链缺陷：同步SetAsync(False)+process.Continue期间，Timer设1秒却无
stop_begin/stop_end事件，6秒外部截止后仍须SIGINT+SIGTERM，约8.006–8.016秒退出；
显式suppress INT不改善。证据证明Timer未运行到Stop，不证明卡在Stop内部。
[INFERENCE]与嵌入Python在同步SBProcess.Continue调用中的线程/GIL调度限制有关，
尚无解释器锁栈证明，不擅自把GIL作为已确定实现根因。
只在fixture另试SetAsync(True)+主线程SBListener事件循环、到期主线程Stop：两种
父关系均1.316/1.286秒完成stop_end success、detach success、cleanup success，无
外部信号、无宿主SIGNAL记录，宿主仍在。结果results.json/async-results.json位于
build/cd-signal-chain-20261112。此结果验证可替代的控制方式，不是游戏接受或
游戏退出根因已闭合；paair实测脚本尚未切入该异步回调流程，真实游戏测试继续暂停。
目前真实37673退出仍只定位到detach时间窗，准确退出调用栈/信号未获；不称已修复。

**异步控制接入与回调流程验证（2026-11-12，用户要求）**：test_paair_live.py已移除
threading.Timer与同步Continue，使用lldb_test_guard.observe_async：SetAsync(True)、
SBListener主线程事件循环、截止主线程Stop，保留父监督硬截止；观察在总预算前4秒
结束，给停止/删断点/detach留宽限。Attach/setup仍同步但受外部监督，不声称全部
native调用可被Python中断。现有SHA/地址指令校验、单份候选、无磁盘包改动边界保留。

初版直接SetScriptCallbackFunction的异步宿主测试失败：日志两次entry/redirect，
在fixture_consume+40（实际在header调用之后、library调用之前）把777判作最终返回，
没有期望的header/library/stream序列；该失败结果仍留normal-1794494875920296000。
[INFERENCE]涉及自动回调期SBFrame/寄存器状态时序，不将其解释为Apple实现已确诊。
因此取消native Python script callback注册：异步停止事件settle后，在主控制线程
从SBThread stop reason中的breakpoint-ID/location-ID取拥有的断点，手动调用同一
callback函数；返回False才异步Continue，True才结束，未知断点/信号按unexpected-stop
处理，不盲目继续。动态返回断点同样走事件分派，避免跨线程共享观察状态。

新增自有C ABI宿主test_async_callbacks_host.c及worker/runner，真实LLDB回归5组通过：
normal、3次不匹配自动继续后第4次匹配、entry回调错误、已替换后的phase回调错误、
无命中截止。共同使用生产实验的observe_async/dispatch_breakpoints/cleanup；成功
例真实AllocateMemory/WriteMemory、改x4、动态线程限定返回断点，宿主计算777+2+1=
780并记录header→library→stream→return。各例均正常删断点/detach、无父监督信号、
宿主分离后继续输出原结果13与恢复后的入口指令word；无命中例约2.274秒主线程Stop
完成，非等待外部SIGINT。结果build/cd-async-callbacks-20261112/results.json。
这验证ABI/事件控制而不是游戏parser；另8项Python单元通过，包括对实际paair callback
的mock完整入口→header SHA/位置→非nil库→流闭合→返回1流程、nil库/不闭合拒绝，
以及门控/指令映射/清理/跨解释器时钟。共5组真实fixture+8项单元，不冒称游戏验收。
本轮未启动/附加真实游戏、shader dispatch或GPU捕获，生产dylib仍99ecf38d...，
真实游戏退出原因尚未闭合，不以本次fixture成功冒称对游戏中断/分离风险已消除。

**用户授权异步冷启动：无外部信号仍分离后退出（2026-11-12）**：用户要求“启动
游戏做测试”，先确认无游戏，唯一执行run_paair_test.py --launch-once --seconds 60
--out build/cd-paair-async-cold-20261112-a。PID40041普通启动后约78ms附加，约56.19秒
整轮结束；外部supervisor timed_out=false/signals=[]，主线程Stop success、删断点/
Detach success、cleanup success均明确记录。入口7081次，其中size5552只有1次，
SHA82d55e4d...不是候选原SHA7bee0e27...，所以substituted=false，未做任何候选写入。
该实际输入SHA已离线匹配全量语料中的具名路径（report保存same-size-corpus-match），
对应type5头[5,1,64,1,1]、MTLB 82ad698d...；证明门控面对真实包体，但不是指定Bloom。
没有把同尺寸不同SHA误替换，未据原生产fastmath日志冒称投喂通过。

检查时game PID与lldb/debugserver均已无。系统exit-check.ndjson明确：
23:35:55.152706 debugserver D packet detach，55.152725仍报PT_THUPDATE signal=-1
EINVAL，55.232858 WindowServer记录40041死亡，55.256004 LaunchServices exitStatus=0。
worker Detach后立即child.poll()为None，只说明当时尚未wait到退出，不能据此声称
后续存活。**异步主线程Stop/Detach且无父监督信号时仍非预期退出**，由此否定
“这次退出必须依赖外部SIGINT”的解释，也不能把异步控制测试通过当作游戏退出已修复。
候选未投喂，接受性未验证；未主动停止/重启游戏、读档/保存/UI操作、GPU捕获或
修改PAZ/PAMT/生产插件。已向用户明确报告再次非预期退出，暂停进一步真实游戏实验。
下一步优先离线/隔离排查主线程Stop/Detach与游戏退出处理，不反复启动等待同一候选。

**REA离线Stop/Detach调查（2026-11-12至13）**：只读打开游戏，SHA仍f3071a...；
inspect_macho的导入证据确认signal/sigaction/exit/_exit/abort/sysctl等入口存在，
导入存在不证明实际信号注册/退出调用，更不证明反调试。Ghidra整库再次达到当前
900000ms启动预算，未取得游戏过程/交叉引用；按错误指引将下一次启动预算改为
1800000ms，导出Evidence后关闭，未重跑游戏整库。轻量Rizin路线因未安装rizin而
不可用，未安装工具或改MCP配置。补充nm未找到具名signal handler或AppKit终止delegate，
不能据符号缺失排除这些逻辑。游戏Evidence在build/cd-stop-detach-rea-20261112-game-evidence.json。

转查本机Xcode LLDB.framework/Resources/debugserver，SHA
e6dfc3263a4f5244453f8f7be063add8cb476ad41b77626d3376c7f51bafe22a，REA/Ghidra成功
分析，以下为本机产物的反编译证据而非仅上游源码：Interrupt=0x10006d79c，调用
Signal(17)；Signal=0x10006d8b8调用kill(pid,signal)。SDK sys/signal.h确认17为SIGSTOP，
不是SIGINT；故不能把主线程Stop直接叫“发送SIGINT给游戏”。Detach=0x10006db6c
先DoSIGSTOP(true,true)，为选中线程生成signal=-1的resume action、其它默认0，
ReplyToAllExceptions后关闭异常线程，再ptrace(PT_DETACH,pid,1,0)、Resume/Clear。
ReplyToAllExceptions=0x10006dd40把action信号交给Message::Reply=0x1000671c4；后者
对匹配任务的Unix信号异常调用PT_THUPDATE，随后继续mach_msg回复，其返回状态覆盖
此前ptrace错误。Detach的PT_DETACH错误也只记录，尾部仍返回1。因此既有Detach success
不足以证明每步底层操作成功，尤其不能证明目标持续存活；没有据此断言当次PT_DETACH
一定失败。SDK sys/ptrace.h核对PT_DETACH=11、PT_THUPDATE=13及参数签名。
D包处理0x10004bb5c走DNBProcessDetach并回OK；k包0x10004bc80另走DNBProcessKill，
不能把D包本身解释为kill。上述调用链解释本机signal=-1日志来源，但结合存活fixture，
该错误仍不是游戏退出的充分条件，也未证明具体退出触发/最终信号或AppKit路径。
Evidence（5记录）导出build/cd-stop-detach-rea-20261113-debugserver-evidence.json，
REA会话均关闭。未启动/附加/中断任何游戏或fixture，未改生产插件/设置/资产；
游戏端handler→退出消费者仍缺，后续应定点离线恢复而非再次盲跑整库或真实启动。

**定点离线退出链（2026-11-13，用户要求，不再启动测试）**：按LC_SYMTAB/
LC_DYSYMTAB间接符号表解析真实ARM64导入stub，再用既有HStool trace_blob_calls
8进程扫描__text。直接B/BL结果：sigaction8、signal1、raise1、sysctl7、C exit1、
C _exit1、abort55；只统计这7个已指定stub，不覆盖间接调用/内联或其它镜像。
LC_FUNCTION_STARTS确定目标函数边界，15个原文切片逐字节核对原文件SHA f3071a...，
原有disassemble.o的源text.bin亦与当前__text逐字节核对。小切片保留原链接地址送REA
raw-binary/Ghidra，未再次整库导入；外部代码/数据和类型缺失，反编译有ABI/控制流
警告时以原文汇编为准。部分短ObjC IMP未自动成函数，保留失败Evidence，不冒称全过。
结果在build/cd-stop-detach-targeted-20261113/，含slice-manifest/imports-and-bounds/
findings.json、原文汇编及3份REA Evidence；4份多核调用清单另在同前缀JSON。

已定位的0x1027e4a10信号处理器来自明确内嵌SentryCrashMonitor_Signal.c路径；其
注册表0x107490474为[6,10,8,4,13,11,12,5,15]，不含SIGINT2或SIGSTOP17。处理末尾
调用raise(原信号)，不是直接跳C exit/_exit；不能扩大为整个游戏没有其它信号处理。
0x1027af0c8来自SentryCrashDebug.c：MIB=[CTL_KERN1,KERN_PROC14,KERN_PROC_PID1,
getpid()]，读取返回结构+0x20处flags的0x800位；SDK proc.h确认P_TRACED。直接消费者
0x1027a9cb0在监视器掩码逻辑、0x10281740c位于SentryHangTrackerIntegration相关区域，
0x102836558是小包装；dyld_info -objc另标明SentryCrashWrapper isBeingTraced入口。
这组诊断代码不等于已找到反调试退出，尚未发现该检查到已定位C退出stub的闭合链。

dyld_info -objc（离线、理解chained metadata）补齐nm遗漏的真实方法：
+[OSXCallbackObserver terminateApp:]=0x100005bfc，
-[OSXWindowDelegate windowShouldClose:]=0x10000b5f4，以及Swift应用delegate的
applicationShouldTerminate:=0x10000db28。三条均可写应用对象+0x16c=1；windowShouldClose
返回0，applicationShouldTerminate经0x10000b3c8设置标志后返回2。SDK NSApplication.h
确认2=NSTerminateLater，不能误称立即批准退出。applicationShouldTerminateAfterLastWindowClosed:
0x10000dbac直接返回0。主循环0x1000097c8在0x10000987c读+0x16c，调用0x104076ef0
并清标志；该消费者仍有引擎对象/状态分派，**未证明置位就立即退出，也未证明历史分离
触发过这些AppKit入口**。循环另检查应用+0x168 bit0、经0x1035ce66c读引擎对象+0xe8
bit0，条件成立才返回0结束外层循环；0x1035ce674是+0xe8置1的短setter，但直接B/BL
扫描零命中，不因此称它未用或已穷尽所有writer。

C exit封装0x100eab9a4传原状态到exit；另一封装0x100eab9b0调用3个辅助函数后
显式C _exit(0)，后者直接调用点0x10000b3ac（外层循环清理后）、0x104075a1c、
0x1047101fc。这使“退出状态0且无崩溃报告”有真实静态候选，但不是历史命中证明。
没有把该封装、Sentry检查或AppKit标志当作已确诊原因；仍缺实际最终退出分支/调用栈。
下步离线重点是引擎+0xe8、应用+0x168的对象归属和间接writer，以及0x104076ef0下游；
不为捕获调用栈擅自重启/附加。源文件前后SHA及15切片复检一致，REA会话全部关闭；
本轮未改工具源码/实验控制/生产插件/设置/存档/资产，没有游戏或fixture执行/GPU工作。

**退出标志间接writer及CloseGame下游（2026-11-13，继续纯离线）**：结果在
build/cd-exit-writers-20261113/。沿用8进程HStool调用/地址扫描，另作整数及部分SIMD
STR/STUR/STP偏移候选筛选；候选含大量栈/其它类字段，不因同偏移认作同对象，也不称
覆盖全部原子/寄存器偏移/调整基址/内联memcpy写入。未改HStool源码。7份原文切片
pin并复检游戏SHA f3071a...及字节映射，REA仅分析小切片；3份Evidence已导出、会话关闭。

dyld_info -fixups实际解码确认：0x1085b6b68是构造器0x1035ccf40设置的虚表，RTTI
名字0x1075a7164为pa::PearlAbyssEngine；其0x1085b6c78（虚表+0x110）指向
0x1035ce674，后者在0x1035ce678写byte[this+0xe8]=1。故此前直接B/BL零命中不能否定
使用。构造器0x1035cd000写half[this+0xe8]=0x100，即小端e8=0/e9=1，不是退出置1。
局部LDR +0x110→同寄存器BLR/BR扫描得到283个语法候选，不把它们全部当引擎调用；
其中0x104075b94和0x1040771b0都先经0x1040951a0取得[context+0x18]再调虚槽+0x110。
这是与引擎setter对应的静态接口路径，**没有观察live receiver，不声称283条均命中
此具体虚表，也未闭合每个context的构造/同一实例身份**。

0x104075a48为退出更新路径：就绪谓词组合满足或累计float达到5.0后调上述虚槽，
随后日志原文Terminate 완료.；float单位本轮未独立核定。其入口0x1040759a0先记录
Terminate 시작.，查询SafeLaunchDummyTest及@@@NO_SVC_COMMAND_141两个字面键；两次
结果均为假时直接调用0x100eab9b0→C _exit(0)，不能把后面的等待逻辑说成所有正常
会话必经。0x104077088则处理phase转换失败：先尝试回退状态，失败/不可回退分支
使用原文“페이즈 전환 실패! 강제 종료 처리합니다.”并调虚槽+0x110。
REA反编译及原文汇编互证这些分支；raw缺外部目标使部分尾跳显示bad instruction，
这是切片/分析限制，不是已证明游戏含损坏指令。没有据静态phase失败分支判定本次
调试暂停造成了phase失败，亦未把Sentry/反调试牵进已确诊原因。

0x104076ef0的门控实际callee是**0x10407b374**（汇编显示4078374须加
0x100003000），它读传入对象+0x269是否非零。通过后root=[context]、table=[root+0x28]、
owner=[table+0x1fc8]、event=[owner+0xb88]，尾跳0x103fc58c4。注册代码
0x1047a5290/94取明确CloseGame字符串，0x1047a52a8/b0给同一owner+0xb88事件写ID，
因此不是只凭通用函数邻近/名字猜事件。event+0x1a==1时调用0x100ea3ae4遍历
event+0x40的delegate记录（callback/context）；否则更新计数，并可在锁内把
(event,index)加入队列。闭合的是请求→门控→已命名事件→回调/队列，不是立即exit。
实际订阅者到退出phase的注册链尚未独立闭合；具名CloseGame UI残留符号仅作线索。

应用+0x168仍仅确认初始化清零：0x100005e04取app+0x160，0x100005e0c的
STUR xzr,[x24,#5]覆盖app+0x165..0x16c。**尚未确认非初始化的+0x168 writer**；
已知AppKit请求写的是+0x16c，不能混成+0x168。全库候选和已覆盖全局app加载点不能
排除其它基址别名/通用写入。历史两轮parser stdout/stderr中没检到上述Terminate/
phase失败文本，但这些流不保证覆盖引擎日志目的地，不据此排除路径。具体历史退出
分支仍未证明。生产/实验控制/配置/存档/游戏资产均未改，未执行/附加游戏或fixture，
未新capture；后续仍优先离线补context身份、CloseGame订阅及+0x168别名writer。

**1080p空主菜单单次GPU捕获成功（2026-11-13，用户授权）**：用户报告关闭
CD_DISABLE_HIDPI后近3天contentsScale仍1.0；不能继续把该开关算作当前已验证收益。
用户另明确此前分辨率对照始终MetalFX超级性能33%：1080p约640×360输入、4K约
1280×720输入；FI关闭时1080p触及90上限、4K持续约47基础FPS，是用户读数，未由
助手测量。故差异不以FI为必要条件，不能说只提高UI分辨率或已排除输入端成本。

首次检查PID45563运行但gpucapture list无目标，未执行start；用户自行重启并确认
进入1080p空主菜单后，新PID46372可捕获。重新读man及boundaries，Layer2=
CAMetalLayer: PAMetalLayer；唯一执行gpucapture start --pid 46372 --boundary 2
--count 1 --output /LOCAL/previous-workspace/build/cd-empty-menu-1080p-20261113.gputrace。
退出0、capture finished、耗3.8秒，实存6130471621B（5.709GiB）；CLI日志另存
build/cd-empty-menu-1080p-20261113-capture.log。随后ps确认PID46372仍在，状态S+；
仅证明检查时存活，不保证后续状态。1次Layer present区间不擅称完整基础帧，CLI资源
计数/下载量不等于draw数/常驻显存/本帧有效工作。尚未分析trace、导出截图或取得
可靠pass耗时，不能据体积判断空菜单在画什么。未重试/二次capture、LLDB、配置/
画质/FI修改、读档/保存或启停游戏，生产包/插件不改。后续只分析这份已有trace。

**4K空主菜单单次GPU捕获成功（2026-11-13，用户另行授权）**：用户自行切至4K并
要求捕获一次；确认仍为PID46372及Layer2 PAMetalLayer，重新读man后仅执行一次
gpucapture start --pid 46372 --boundary 2 --count 1 --output
/LOCAL/previous-workspace/build/cd-empty-menu-4k-20261113.gputrace。
退出0、capture finished、耗3.5秒，实存7282555246B（6.782GiB）；CLI日志为
build/cd-empty-menu-4k-20261113-capture.log。捕获后ps确认PID46372仍在，状态U+，
不据此保证后续存活或完全无卡顿。1080p样本未覆盖；两份均是一次Layer呈现区间，
尚未确认完整基础帧/FI覆盖、实际资源尺寸或取得可归因pass耗时。boundaries显示
Layer21.06ms、Device2.05ms等属于工具当时各自口径，不混为完整GPU帧时间或瓶颈证明。
未重试/额外capture、LLDB、设置/FI/分辨率修改、读档/保存或启停游戏；没有改生产
部署。后续只分析这两份现有trace，不自动追加捕获。

**1080p/4K菜单trace首轮对照（2026-11-13）**：按gpudebug skill/man非交互创建
session9（1080p）及12（4K），顺序使用以免同时驻留两份大回放；均已terminate。
输出build/cd-menu-compare-20261113/，comparison.json及两份command-inventory/API/
resource-evidence JSON、4张PNG、4份间接参数buffer及profile观察保留，不改原trace。
索引：1080p为11CB/76encoder/137draw/424dispatch/16ICB，4K为11/77/226/412/16；
API2991/3276条全量读取。它们是一段Layer区间的工具索引统计，不保证语义完整基础帧。

**重要对照限制**：已导出并查看最终drawable，1080p为黑底标题菜单且设置面板关闭，
4K为同标题背景上打开显示设置。4K截图实为3840×2160，可见MetalFX超级性能、FI不使用、
Denoising关、vsync关，UI计数47.58FPS/CPU1.46ms/GPU19.10ms只是截图当时显示值。
不能声称两张是完全相同UI的严格A/B，也不能将137→226 draw全归于分辨率；PSMain
调用19→108，与额外设置UI同时出现，具体逐draw归属尚未全部核定。没有为此自动补抓。

两份在RenderPostProcess输出后/UI前导出的纹理均为近黑暗角背景，最终叠加标题/UI；
但命令链包括光树构建排序、粒子、海面频谱/波纹/浅水、深度金字塔/阴影/贴花、
漫反射与镜面GI/ManyLights、大气云/体积雾、超分、Bloom/模糊/MotionBlur及UI合成，
不是只有清黑屏。名字/调用存在不等于所有间接任务非零或高成本；特取两项验证：
cb9/ce0的EvaluateSpecularRadianceCS offset384和RenderDiffuseTiledCS offset624
的indirectBuffer，回放对应命令读回线程组分别1080p=(232,1,1)/(2192,1,1)，
4K=(776,1,1)/(7296,1,1)，threadgroup均8×8×1，至少这两项不是零线程组提交。
回放读回不是live时间测量，不据此宣称所有工作对最终黑背景无用或可安全删除。

资源/调度配对：PrepareUpscaleCS输出绑定RGBA16Float为640×360→1280×720，
threadgroups40×23→80×45；MetalFX setter的motionScale同为640/-360→1280/-720，
明确encodeToCommandBuffer调用各一次，4K scaler颜色1280×720、输出3840×2160
RGBA16Float（资源info核验）。最终drawable1920×1080→3840×2160 BGRA8。
GI绑定纹理320×180→640×360，froxel体积40×22×56→80×45×56，resolve组5×3×7→
10×6×7。**并非所有pass都4倍**：所见BloomAndLumaExtractCS绑定两份均960×540
RG11B10Float、组60×34×1。未在两份已记录API中看到FI执行入口，不扩大为其它会话
没有FI；4K截图本身为关闭状态。MTL4ArgumentTable/ICB与未命名pipeline使绑定/入口
覆盖存在限制，不凭空补全缺失函数名。

两份无embedded profiling。只对现有4K回放执行一次profile run --gpu-state default
--exec overlapping（没有embed、不改游戏GPU设置）；工具报collected success，但
frame begin/end/duration为0、77个encoder时间全0、command/shader排名空，只有
aggregate GPU36.0012ms。该结果不能用来给pass排耗时或当现场47FPS的帧时间，
没有拿不完整profile做瓶颈结论，也未继续反复采样。仍缺可靠per-pass成本；当前已证
空菜单有大量实际场景链及分辨率相关工作，但**尚未定位4K最贵pass/确认可跳过范围**。
下一步可基于现有trace检查UI前各输出/ICB有效工作及可用计时导出，不先改shader或
盲丢dispatch。本轮仅回放既有trace，无新capture/LLDB/游戏UI操作或配置/生产变更。

**菜单数据去向首轮（2026-11-13，用户要求先追数据）**：仅重新打开1080p已有trace，
gpudebug session15已terminate，无新capture/live LLDB/游戏UI/配置/生产改动或high采样。
输出build/cd-menu-dataflow-20261113/，findings/chain-observations/image-statistics/
1080p-late-bindings JSON、6张中间PNG及少量buffer留证。导出cb8/9/10共261个
compute/fragment stage绑定。原有AIR库仅8线程读取每份fast IR前128KiB作名称筛选，
找到44个RenderPostProcessPS变体，**没有只凭同名把某个变体当trace实际shader**。

重要新增像素证据：cb9/re20/draw0 MotionBlurPS输出tex6137，以及re22/draw0
psPostProcessCompositeMaterial输出tex6133，在回放PNG中清晰可见天空、水面和
地形状结构；后者RGB均值约89.96/130.86/147.98。re23/draw0 RenderPostProcessPS
输出tex7711才变近黑暗角，RGB均值均11.9067、最大15（8bit导出域），随后re25/re27
UI也写tex7711，cb10/re0的fsCopyTexture fragment tex[0]明确读取tex7711拷至
drawable tex7757。最终post输出为DontCare/Store、blendEnabled=no、一个3索引triangle。
因此已将“场景状中间颜色→近黑UI底图”的消失边界缩到最终RenderPostProcess附近，
**尚未证明该draw确实采样tex6133再乘零，也未确定fade/mask/替换输入或GI像素贡献**。
这些是回放资源内容，未称为live隐藏世界的完整加载证明；扭曲地形可能受回放/资源/
转换限制，不能冒称真实游戏本身出现这幅损坏画面。PNG不是raw HDR数值或耗时。

关键覆盖纠正：不同shader（包括ResetCounter等）stage列表会持续带同一个tex[0]；
**保留的绑定槽不证明当前shader实际读/写它**。此前GI绑定tex5678的320×180等只
能作为binding尺寸，不得升级为已定位GI输出。此次diffuse-bound-tex0 PNG呈现白色
地形状mask也不因此命名为GI光照；PrepareUpscale绑定tex7798导出全黑同样不直接
证明其实际输出全黑。MTL4ArgumentTable/bindless还未完整解码，read/write图不闭合。
RenderPostProcess的library8506无sourceFiles，未取得内容SHA以匹配44变体，未拿
代表IR宣布某个淡出参数就是元凶。命名为final-post-constants/composite-constants
的buf[1]实际显示保留的vertex buffer数据，名字暂定、不能作已解码shader常量。
精确API核对root buf7020 offset15584/15744，GPU指针表落在buf1内；保存原文但未
把未经完整验证的descriptor字段强命名。下一步应认证活动库并解bindless资源/参数，
再判是采样场景后遮黑还是绕过/改用另一输入；不能据此直接丢GI/模拟dispatch。

**目标资源生产者/生命周期离线核查（2026-11-13）**：仅1080p已有trace，
gpudebug session18已terminate。结果build/cd-menu-lifecycle-20261113/，包含
resource-families/attachment-uses/api-lifetime-matches/producer-pass-details/
ordering-api/findings JSON及若干回放PNG。SDK MTLTexture.h确认parentTexture为
view来源；MTLResource.h确认heapOffset/makeAliasable语义，仅阅读未调用私有或系统
控制接口。对tex6130..6143族逐项info，确认MotionBlur目标tex6137是tex6134的view，
allocationID2327101/heap388，RGBA16Float1920×1080；cb9/re20/draw0 api2793，
pipeline4170 MotionBlurPS，DontCare→Store、blend=no、RGBA mask、3索引triangle。
后续合成目标tex6133是tex6130的view，allocationID2327100/heap387，格式尺寸相同；
已记录writer为re18/draw0 api2688（pipeline446，Clear→Store）及re22/draw0 api2823
（pipeline456，Load→Store），均psPostProcessCompositeMaterial但不同pipeline变体。
最终近黑底图tex7711则是独立allocationID2323786、BGRA8 1920×1080，re23 api2836
RenderPostProcessPS写入、之后re25/re27共19次UI draw继续写，cb10明确绑定tex7711
供fsCopyTexture读后写drawable7757。**不能再把图像变化简写为“同一张场景纹理
被刷黑”**：至少这3个目标分配不同，最终shader到底读哪张源仍待bindless解析。

同族还发现tex6138（RGBA16Float根）及tex6142（RG11B10Float根）共享
allocationID2327102/heap389，说明资源别名不能只按parent或编号分组。工具未返回
精确heapOffset/全部生命周期，未恢复全库别名。导出scope为该Layer区间，创建/释放/
跨帧复用不完整；无makeAliasable记录不能证明没有placement alias。编码顺序可见
re20 wait29/update30、re22 wait28/29/30/31/update32、re23 wait32/update33，仅为
已记录局部依赖，不冒称完整跨队列happens-before或可直接插CPU读回的完成证明。

本轮尝试围绕go不同命令fetch @texN作前后对照，但全局resource fetch返回的是
resource-catalog URL，man未规定它继承当前命令快照；因此所有*-early/before/later
这类全局导出**不作为时间点证据**，不据它们宣称“draw之前已有景色”。经指定draw
color0导出的PNG仍是该pass关联的回放证据，不独立保证现场像素正确或全屏覆盖。
实际创建/销毁retain生命周期、隐藏bindless消费者、所有别名和之后可能的compute
writer仍缺；当前只完成trace内生产者/资源族/观察区间，未声称现场读回方案已安全。
没有启动/附加/操作游戏、捕获/计时/high状态采样或改生产文件；后续先补活动shader
与资源读取关系，不将本轮视为已授权现场插桩/读回。

**隐藏资源绑定解码首轮（2026-11-13）**：仅1080p已有trace，session21已关闭，
输出build/cd-menu-hidden-bindings-20261113/，含findings/decoded-descriptors/
texture-properties/constant-buffer-snapshots与原始解码器汇编。按MSC skill核对TLAB
slot2、绝对GPUVA与24B descriptor（gpuVA/textureViewID/metadata），SDK MTLTexture.h
确认gpuResourceID是argument-buffer句柄。不能拿回放inspector的resourceIndex与
捕获descriptor裸整数直接比对：7807纹理info逐项读出后，捕获句柄1aa4并不等于
inspector index3815；命名空间/重放句柄不同，拒绝直接套编号。

原始device-resources-0x775336c000按size/event记录严格走到文件末尾548020条，
只取精确56B且signature=Cuw的receiver/value。**事件语义有本机二进制依据**：
GPUToolsDebugService slice（SHA be8e08a0...）GTTraceFbufToFunc中0x1000b4798调用
具名DYTraceDecode_MTLTexture_allocationID，0x1000b480c发出-10204=ffffd824；
0x1000b515c调用DYTraceDecode_MTLTexture_gpuResourceID，0x1000b51d0发出
-10164=ffffd84c。因此不是把“看似ID”的数值随意命名，保留这两段汇编并以既有
HStool8进程扫描核对直接调用。得到7770个captured texture handle→receiver→
allocationID，结合工具info的分配族映射；同allocation不擅自压成同一个view。

最终draw的api2834明确setAddress buf7020 offset15744 atIndex2。该TLAB+48为
0x100022f6880，落在buf1（GPUVA10001820000）offset0xad6880。有界查看前143个
descriptor（只是窗口，不称真实table count），其中槽22原文[0,1aa4,0]，句柄
1aa4→捕获receiver76d1146a80→allocation2327100，正是tex6130..6133的
1920×1080 RGBA16Float合成目标族；不依赖仅凭尺寸/相邻shader名字配对。槽67的
[0,186d,0]→allocation2326990，这个分配族同时含640×360深度/模板及480×270
颜色别名，故未给它强认具体view用途。前一合成TLAB offset15584也解同窗口，
两表共222个纹理descriptor成功连到捕获分配；不是222个已证明实际被shader读的资源。

TLAB+8还解到GPUVA1009eabc100，原捕获buffer GPUVA记录ffffd80c及邻近snapshot
记录连到receiver777989ddc0、base1009eab8000、MTLBuffer-78212-* offset4100；
11个快照首256B逐字节同SHA60e97366...，保留256B副本。它是候选参数payload，
**没有凭其中0/1浮点值强叫fade/opacity或宣称参数语义已解析**。
活动RenderPostProcess库身份仍缺：有界扫描1259个hex命名文件中1197个原始MTLB，
未命中所选corpus fast/control SHA或目标入口名；这不证明capture没有对应库，
只是这一存放形式的覆盖限制。44个同名IR候选并未强配成活动shader。
当前结论升级为“最终参数表确有指向场景合成分配的隐藏descriptor”，**仍未证明
活动shader读槽22/执行采样分支或把场景乘零**。下一步活动库认证/分支消费，不因
绑定存在就断定现场遮黑根因。未启停/附加游戏、无新capture/profile/high或生产改动。

**1080p最终活动shader内容认证闭合（2026-11-13）**：用户要求认证变体。全程只读
原trace与本地corpus，无新gpudebug会话/回放/GPU工作、live游戏或生产变更。
关键纠正前轮查找范围：目标MTLB不在独立hex文件，而在store0的连续zlib流内。
有界128MiB/块、2GiB总解码预算，实际11828块/约54.8MiB，逐块eof/消耗量到文件尾；
目标RenderPostProcessPS仅一块有效MTLB，压缩offset9912671、7058B，展开10096B，
SHA837498d18ec7f1fd8ac17b287d0e6c7a19dd454b7081abd224f3f64e8f7ad70d。
但不是仅靠“唯一同名库”认证，以下原始引用链已闭合，证据在
build/cd-active-shader-20261113/authentication.json及原始record/decoder汇编/MTLB/AIR。

capture offset42e0a0的setRenderPipelineState事件ffffc54a绑定原pipeline777906d000，
后续参数表地址10099c5bd80（buf7020+15744）/10099c5be18（+15896）及索引draw
ffffc530，和既有API2834..2836及cb9/re23/draw0对上。该pipeline创建记录在
device-resources offset236084c，事件ffffc4e6，返回同指针，描述key1CC2D48CC17DA74E。
index解码后该key展开为2560B descriptor，内library-function记录+340是library
76d16f5500、+348为RenderPostProcessPS；本机具名MakeDYMTL4LibraryFunctionDescriptor
反汇编确认先get64u读取library再ReadDynamicBufferString读取函数名，不仅是邻近整数猜测。
该library的原始内容记录offset14159a8用key29E08E335064898B返回同library指针。
index该key恰映射上述store0压缩offset9912671/7058B/展开10096B，MTLB自身u64长度亦
闭合。因此draw→pipeline→descriptor→library引用→捕获MTLB字节身份已认证。

本机解码器具名函数及发出event ID交叉核对：compiler decoder1000d6ef8调用
MTL4Compiler_newRenderPipelineStateWithDescriptor_compilerTaskOptions_error，
1000d6f70发出-15130=ffffc4e6；bind decoder1000c830c调用MTL4RenderCommandEncoder
setRenderPipelineState、1000c8380发出-15030=ffffc54a。原始内容记录ffffc04e仅按
字节key/返回指针引用使用，不擅自把它称作另一canonical newLibrary event。
index采用当前xdic v0结构，有序56152个唯一key及字符串区逐字节闭合；52284个
flag1条目的压缩offset/size/展开size与独立store0流清点全部匹配，不声称这是任意
系统版本的通用格式，flag2未用于抽目标库。完整原始流SHA留认证报告。

HStool shader inspect对抽出库仅离线解码，1模块成功；bc SHA
fcd10d09d357f38bb26f9f98b08a079937c1253a1b68da5574eba1c1cef94542，与保留corpus
cd-all-air-20261110/entries/915fc053.../837498d1...-0.bc逐字节一致。对应重建目录
build/cd-all-air-rebuild-20261110/837498d1...；control库SHA0ed460d0...、fast库
1384da92...均与本次捕获字节不同，后续应分析认证的原始IR，不拿fast/control变体替代。
这只陈述capture中的内容身份，不据此独立判断live hook是否有效。
认证IR明确取TLAB+48表的槽22/67，并存在对应sample_texture调用（本次解码IR
槽22调用行162/171/207/213、槽67行278）。因此“活动库身份未知”已补齐；
**执行了哪个采样分支、参数意义、是否把场景遮黑仍需计算控制流，不能因存在sample
指令就称现场每像素实际采样或根因已定**。认证仅限这份1080p最终draw，不外推4K/
其它会话，不证明live像素或性能，也不授权跳过任何场景工作。

**1080p菜单遮黑机制：捕获参数与认证IR计算闭合（2026-11-13）**：用户要求继续仅用
已有捕获确认机制。新增一次性离线审计脚本及结果
build/cd-active-shader-20261113/evaluate_black_mechanism.py、black-mechanism.json；
8个CPU进程检查65541个有限标量输入，未做GPU dispatch/回放/新capture或live操作。
再次pin原始AIR SHA fcd10d09...、TLAB15744+8=1009eabc100，以及此前原始记录关联的
MTLBuffer-78212-* offset4100；11个snapshot首256B逐字节相同，SHA60e97366...。
该参数块+124的raw000080bf=float32(-1)，不是根据0/1猜fade名字。认证IR398..409
从此offset读取a，再明确计算C_after=(1-abs(a))*C_before+saturate(a)。代入-1，
系数0、加项0，有限场景RGB在此归零。可按数学行为称完整淡出到黑，不冒称已取得
原游戏字段名或CPU写入来源。IR其后不再读场景RGB；alpha仍从场景样本保留，已知
该draw blend disabled，不能把RGB消失误解成alpha混合或目标Clear。

真实路径：+24=0使IR75走120，在171按原UV采样槽22；+12≈0.17使195进137，
207/213再采槽22用于红/蓝偏移；+156=0跳过噪声倍率。槽67在278仍被采样，其值
决定是否进入邻域锐化（298/306/314/322读槽22），逐像素分支尚未求出，但两条均
在归零表达式之前汇合，不绕过该表达式。因此闭合的是“先有场景采样路径，后以
捕获参数消除其有限RGB贡献”，不是“完全没读场景/未绑定输入”的猜测；未认证最终
GPU ISA，不承诺驱动实际保留全部纹理指令，也未证明输入没有NaN/Inf。

近黑而非纯黑的后续运算：+76=0跳过反色，+128=0、+132≈-0.01在439..458把
归零颜色经对比度公式重新抬为RGB≈0.004999995（色彩矩阵之前）；+108=0跳过
投影相关衰减，+0≈0.35使587..601保留径向倍率saturate(1-0.35*((2u-1)^2+
(2v-1)^2))，中心1、角落约0.3，符合已有近黑暗角观察。descriptor43的3×3矩阵
只定位GPUVA1002492bd00/48B，未完成对应快照身份；全局上下边框参数也未解完，
**不宣称全屏精确像素重建已闭合**。[INFERENCE]若矩阵行和1且PNG采用线性转sRGB，
代入+140≈-0.02的指数后中心约15.08/255，与既有PNG最大15相符；此条件计算不
冒充已认证矩阵/导出色彩变换。报告显式列出这些未解项。

结论限于认证的1080p最终draw：场景有限RGB为何消失已有明确参数/代码机制，
不是GI或模拟“没有运行”的证据；不能据此授权跳过上游、判定各pass无用或声称
已取得FPS收益。4K活动库/参数尚未按同样链认证。用户另外确认实机1716MHz平均、
1735MHz82%、active99.79%、P13请求100%、GPU11.607W数据属于4K空菜单约47FPS，
保留为用户现场旁证，不混作本1080p捕获时同步仪器数据，也不把P13等同CLI high=3。
本轮未改工具包/生产shader/插件/配置/存档/系统，未启动或附加游戏。

**末端候选依赖首轮验证（2026-11-13，用户要求优先验证）**：仅离线读1080p已有
trace，8进程解码/检查，结果build/cd-late-candidate-audit-20261113/，auth/dependency/
extended-contract及raw-TLAB-draw-anchors四份JSON留证；一次性脚本分别在该目录及
cd-active-shader-20261113/audit_late_candidates.py。全流73个原始pipeline绑定与
API73条顺序闭合，并逐目标核对下一次raw TLAB地址及indexed draw，不只按附近名字。
5个fragment及各自vertex均完成pipeline→descriptor→library内容身份认证：
re18 rps446 psPostProcessCompositeMaterial原库79ce7775...；re20 rps4170 MotionBlurPS
2e9277c2...；re21 rps380 psPostProcessMaterial d279f397...；re22 rps456同名Composite
1e4b5e13...；re23 rps4171 RenderPostProcessPS837498d1...。前三个社区/同名变体不
替代原始捕获库。index flag2在此只接受精确key同名独立原MTLB及登记长度，不强解其
余字段；flag1沿既有zlib/index链。10个stage的显式store全部追到本地alloca/返回
结构，call中无storage texture写/atomic或外部不明写函数；这只闭合这些stage自身
没有UAV/history写，不证明其附件没人跨帧读取，也不排除固定功能深度/模板/query。

35个固定texture槽通过原始handle→allocation身份关联；新增链：re18 allocation
2327100→re20槽22；re20 allocation2327101→re21槽22及re22槽22；re21的
allocation2327102→re22槽66；re22 allocation2327100→re23槽22。这里是分配族
关联及认证IR里的读取指令，不冒称每个分支实际执行或所有view/subresource身份闭合。
re18/re21/re22分别还存在15/12/13个动态descriptor读取点，不能据35个固定槽宣布
全消费者图已完整；MotionBlur256B payload在11个snapshot间有差异，不强行选单份
作整帧uniform证明。re22的256B则11份相同，TLAB+8=1009eabc000→既有buffer78212
offset4000，+116均1.0。原IR5129走整数纹理槽57读取，输出alpha=(R&127)+0.5
（5136/5145/5667），不是常量1；最终post在620保留样本alpha，RGB遮黑不消除它。
因此最终Composite不能无写入跳过或任意RGBA clear；若研究轻量替代须保留这条alpha
逻辑及有效输入，尚未制作/部署替代shader。

保存的实际附件合同还显示re21是Load/Store且shader存在discard，re22是Load/Store、
复用re18分配，不能当成必然全屏覆盖/省略后自动全零。各候选updateFence有后续wait，
不能直接删除encoder使依赖不再满足；Stencil ref=27不等于模板写已启用，完整
depth/stencil及query enable尚缺。保存的pipeline另明确最终post格式BGRA8Unorm_sRGB，
而root texture catalog是BGRA8Unorm，补齐此前只看root格式的覆盖不足；不因此宣称
所有PNG色彩变换或调色矩阵已解。ce19中还混有ClearHistogram、ExtractAdaptationTintColor、
BloomAndLuma等命名工作，尚未认证这组compute实际输出/更新，不把整组叫纯Bloom可删。
当前结论：MotionBlur与re21仍是有条件颜色候选；re22必须保留alpha或先证明等价
轻量路径；re18/Bloom-Luma留依赖待核。**本轮已证明可直接整pass删除的数量仍0**。
后续优先补所有消费者/动态槽与别名、固定功能状态，再考虑受控替代；没有FPS收益
测量，无GPU回放/dispatch/profile/capture，无游戏启动/附加/设置/生产/存档修改。

**保alpha轻量合成离线候选及依赖补核（2026-11-13，用户要求）**：未部署或运行GPU。
build/cd-alpha-only-validation-20261113/alpha-only.metallib（SHA0452bd84dc5bbc2722f8a2a74a691211f7f8eb9c69882c73b1d9ac56bf3cb91b）
只替换re22 Composite RGB为有限0，保留原函数名/typed ABI/fragment metadata、
TLAB+8载荷+116==1分支、TLAB+48槽57整数纹理、position.xy→u32坐标、LOD0/sample0、
(R&127)+0.5及否则alpha1。源bc pin fdefc936...；从Apple-native IR生成，不拿
Homebrew升级opaque指针文本直接组装。Apple metal/metallib离线编译链接通过，
重解码仅1个integer texture read，无scene/color/dynamic采样；CPU8进程检查
65541个原始整数×5个开关（含NaN比较false）共327705项，alpha及RGBA16Float精确
表示均一致。低7位仅128种结果，全部可精确表示；**不是整个原shader等价**：RGB
改变只在下游fade=-1、有限/定义良好的运算、无其它消费者等前提下才可能无可见影响。
未加载库/建graphics PSO/GPU输出比较或游戏验收，不宣称性能收益。还须保留原
vertex/coverage、目标view、Load/Store、RGBA写入与fence；不能把本候选直接作为
全场景替换。源码build/cd-late-candidate-audit-20261113/build_alpha_only.py及
候选report.json保存，未生成生产manifest/更改启动器。

动态绑定补核：新增resolve_dynamic.py，原始buffer GPUVA/length、直接snapshot、
heap placement buffer offset及heap snapshot→字节读取器；snapshot既可能独立
文件也可能是index/store0压缩项。初版强求所有snapshot同字节导致动态参数全部
unknown，保留dynamic-resolution.json，不当“无法定位”。随后显式采用capture流中
目标bind之前最后一条全范围snapshot记录的状态模型，选出的TLAB与此前导出root
逐字节一致；不是任意选择最大文件后缀。每次读保留原始record/source key/offset，
每项128MiB、缓存256MiB有界。递归SSA仅传播captured uniform、已知select/整数/
GEP/load；shuffle仅当源标量先证明uniform才传播，per-pixel/不同phi/未知内存拒绝。
修正binary第二操作数无重复类型的解析后，v3报告
build/cd-late-candidate-audit-20261113/dynamic-resolution-stream-model-v3.json：
re18/re21/re22分别124/31/124个动态descriptor地址计算（含metadata等重复字段，
**不是279个不同纹理**）全部解析；对应此前15/12/13个动态纹理读取点均可连到
捕获handle。5个fragment合计187个静态纹理读取调用点全部关联到原handle/object/
allocation，**不是187次已观察实际GPU读取**。前v1/v2仅历史失败/中间阶段。
此模型不独立证明原CPU/GPU完成时序或所有分支执行，不宣称整个游戏/未来帧/后续UI
与未知compute消费者均穷尽。6个新增CPU测试通过：uniform shuffle/guard、lane
拒绝、phi拒绝、坏内存拒绝、NaN equality和fade非-1不得宣称RGB等价。

深度/模板：从5个目标bind向前定位原始MTL4 render-pass创建key，按本机具名
DecodeDYMTL4RenderPassDescriptor及color/depth/stencil辅助解码器顺序核对，限定
v225单color payload520B逐字节闭合；五份depth/stencil源及resolve texture均0。
附件load/store与既有inspector相符（re18 Clear、re20 DontCare、re21/re22 Load、
re23 DontCare，均Store）。SDK已读MTL4RenderCommandEncoder/MTLRenderPass/
MTLDepthStencil，不能把ref27当模板写启用；此处用显式无附件排除这些pass的
深度/模板附件写入，不靠猜默认state。API2678以后无setDepthStencilState或
setVisibilityResultMode；query完整默认/内部外层指针语义尚未全部认证，不把缺调用
单独当全局query不存在证明。pass-alias-audit.json及两份本机decoder汇编留证。

别名补核：MotionBlur先读allocation2327102，re21随后才写其另一view；不能把该
早期读取倒因果地称作读取未来re21输出。原eventffffc0bc由本机具名texture-view
decoder→发出-16196认证，SDK核对newTextureViewWithPixelFormat:textureType:
levels:slices:及格式枚举。精确120B记录的receiver在+52（初算+56偏4B，已对原始
hex纠正并复检后才使用）：MotionBlur句柄1c95→view76d3891b80、parent76d3891900、
RG11B10Float92；re22槽66句柄1aac→view76d1150000、parent76d1147c00、RGBA16Float115；
均level0/count1、slice0/count1，尺寸族960×540。exact-alias-views.json与原始hex/
decoder留证。这是不同parent/格式的同分配复用，不是可一并删除的独立“re21资源”。
所有纹理heap byte offset/extent和完整跨队列生命周期仍未恢复，未知compute及UI/
跨帧消费者仍缺，故整pass删除可证明数量仍0。后续应优先闭合re22输出在其它消费者
的用途，再做获授权的独立GPU对照；不能因离线编译成功直接部署游戏。
本轮无游戏启动/附加/新capture/回放/profile/GPU dispatch，未改生产或用户设置/
存档/系统；生产dylib SHA复检仍99ecf38d...。交接只更新本AGENTS。

**环境变量运行时菜单draw跳过已实现（2026-11-13）**：用户明确目标为运行期删上游
pass，并确认读档前均为菜单。新增tools/cd_plugin/menu_skip.h，接入原library-data
hook与延迟class scanner；不删除encoder/资源/fence，仅省略SHA及函数名双认证的
MotionBlur/re21直接indexed三角draw，re22则绑定保alpha替代PSO。原输入SHA识别
在既有fast-math替换之后登记返回library，保留原fast/Bloom/auto链。只覆盖实测的
同步MTL4Compiler入口及8参数direct indexed draw；其它入口原样放行，不称全覆盖。
替代PSO真实创建成功才开放跳过，补丁SHA0452bd84...；构建失败锁定本进程回退。
未实现自动读档检测，也未实时读取fade，不能称自动菜单安全优化。门控为用户显式
短租约：CD_MENU_SKIP_PASSES=motionblur|material|motionblur,material，默认0；
CD_MENU_SKIP_CONTROL绝对路径，文件内容menu换行、属当前用户、单硬链接、非符号
链接、不可被其它用户写且mtime不超过30秒。每个command buffer锁存模式，结束重置，
避免同CB中跳过上游却恢复原合成；离开菜单/读档前必须撤销租约。

新增menu_skip_control.py --path <绝对路径> --seconds 1..60，默认10秒，每0.2秒
刷新，Ctrl-C/TERM/到期仅删除自己独占创建且inode未变的租约；已有文件拒绝覆盖。
run.sh显式上述环境变量时自动选build/cd-alpha-only-validation-20261113/
cd_plugin-menu-skip.dylib；CD_PLUGIN_LIBRARY可另指定绝对路径，缺失拒绝而不静默
构建生产插件。默认生产dylib仍99ecf38d...，实验dylib SHA
1c486675e0bb69c8f16c24193fca96e2a0d3e944e878b1eb3b44b6e46ad0832b，签名校验通过。
SDK已逐项核对compiler/descriptor/library、command buffer/encoder/draw与Foundation
bytes/copy/retain/release；未新链Foundation/Metal至插件。测试包括真实header的
ObjC mock省略/原路/alpha绑定/CB锁存/缺补丁/非法租约，以及独立Metal4 graphics
PSO。完整候选dylib注入独立PSO宿主日志确认真实AGX draw hook安装、原库SHA命中及
alpha pipeline ready，无GPU command提交、无游戏启动/附加。结果
build/cd-menu-skip-runtime-tests-20261113/runtime-tests.json的8步骤通过；后补启动器
3项测试，当前30项stub测试通过，租约3项通过。原结果中的27项为补测试前历史。
未声称游戏命中、像素/性能/4K验证或完整依赖安全；没有自动启停游戏或改真实设置/
存档/生产shader。fast/Bloom manifest SHA复检仍7bd8e4.../f6abf292...。

**异步编译三项契约独立宿主补测（2026-11-14）**：用户要求超时回退、同步调用有效
对象及FI未就绪基础帧路径。新增async_ticket_fixture.h/test_async_ticket_contract.m/
test_async_hosts.py，修改test_async_render_pso.m。仅独立宿主：真实MTL4异步PSO成功；
错误类型descriptor的原生调用此前30秒无回调，本轮250ms截止后进入TimedOut，
不在未结束原生任务上重复同步请求，也不声称取消/清理了Metal任务。ticket用锁及
retain管理状态/资源，回调和调度端都检查deadline，迟到/重复回调不重新激活。
ticket是宿主调度器的真实对象，不是id<MTLRenderPipelineState>兼容代理；绝不能
不适配游戏便把ticket塞给Metal。FI契约只用NSObject身份验证：pending/failed/
timeout选当前基础帧，ready且有generated才选双帧，缺base不呈现；**尚未编码或
实际present任何drawable，不称FI基础帧呈现实现已完成**。最终5个构建/测试步骤
全过，报告build/cd-async-contracts-20261114/report.json，包含原始stdout及源码SHA。
此前missing-function负向例意外成功、错误descriptor无回调均保留在
build/cd-async-host-20261114-results.json，不把它们冒称失败回调通过。尚缺不改调用
者时的完整PSO元数据/协议适配，以及游戏实际FI呈现/事件链接管；没有修改生产
dylib、启动器、游戏配置/存档，未启动或附加游戏、未提交GPU command。

**PSO缓存消费者及属性查询定点进展（2026-11-14）**：继续纯离线，8进程恢复1698个
精确5指令selector注册模式，pin游戏f3071a...；不将附近残留函数名当真实归属。
结果build/cd-async-game-adapter-20261114/selector-cache-audit.json、
pso-property-consumers.json、cache-consumer-findings.json及原文汇编。0x1034059e4
为原始指针cache helper，24B条目+8 key/+16 value，新插入0x103405c8c，已有替换
0x103405aa4，0x103405ca0/ca4返回value槽地址；helper未见值retain/release，不能
自行改变所有权。另一调用者0x1033ffc98保存到holder+258，先在0x1033ffc94 release
旧值；不能后台无锁修改这些引擎槽位。
重要额外消费者：0x1033fe3fc将holder+258传给真实selector槽108fe0418
newRenderPipelineStateBySpecializationWithDescriptor:pipeline:error:。故仅拦编译/
draw不够，pending基础PSO的特化依赖也须处理。实际encoder绑定0x102e1b834，selector
槽108fe1408=setRenderPipelineState:，前面比较encoder wrapper+208与待绑定指针，
绑定后缓存同指针。异步ticket身份稳定时必须在draw处重新解析ready状态/实际PSO，
否则可能因相同ticket而永不重绑或沿用旧PSO。
gpuResourceID候选0x102e1c7a0下游已确认setTexture:atIndex:，它是纹理路径，明确
排除为PSO属性证据；不能根据同名getter命中宣称PSO元数据查询全覆盖。SDK
MTLRenderPipeline.h已读取协议，gpuResourceID/线程宽度/MTLSize不能在pending时编造。
完整属性receiver归属、兼容代理及游戏hook仍未实现；本轮只闭合上述静态约束，不
冒称生产适配完成。无启动/附加/系统或生产修改，未提交GPU命令。

**PSO兼容代理原型实践（2026-11-14）**：新增tools/cd_plugin/async_render_proxy.h/.m、
test_async_render_proxy.m及test_async_proxy.py，独立ARC构建，不接入原MRC生产dylib。
NSProxy保留稳定缓存身份，pending仅device/label来自原device/描述符快照；ready时
按真实方法签名转发给retained PSO，包括MTLResourceID结构返回。pending未知属性
抛CDPendingPipelineProperty诊断，**这不是任意游戏调用者兼容方案，禁止直接注入**；
需要完成调用者准入/适配才可生产启用。CDRenderProxyBinding每draw重新解析真实PSO，
相同缓存proxy指针从pending到ready仍触发首次真实绑定。它是adapter callback，
尚未挂实际Metal encoder。父PSO特化等待父ready，仅向compiler传解包后的真实PSO；
父失败传播child失败、不提交native特化，child已超时不再提交。SDK核对async
specialization selector及NSProxy/Invocation/方法签名。状态由锁保护，调度/回调
均检查单调deadline，迟到/重复回调拒收，不后台改引擎cache原槽。
独立真实Metal4异步创建通过，实际PSO的gpuResourceID、supportIndirectCommandBuffers、
maxTotalThreadsPerMeshThreadgroup和imageblockMemoryLengthForDimensions转发数值
一致；另验证cache身份、label快照、pending拒绝、就绪重绑、父失败与timeout。
特化依赖只用受控mock compiler验证传入真实父PSO，**未运行native特化**；未提交
任何GPU draw或FI呈现。报告build/cd-async-proxy-20261114/report.json及stdout/
stderr、源码SHA保留；生产dylib仍99ecf38d...，无游戏启动/附加/部署或真实设置修改。

**代理接入启动链：仅shadow准入（2026-11-14）**：用户要求接入游戏启动链；遵守
pending未知属性不兼容的边界，本轮接入默认关闭的CD_ASYNC_PIPELINES=shadow，
**不将其宣传为已启用异步或游戏接收代理**。新增async_proxy_launch.m（MRC IMP
wrapper保持原new入口+1返回）、build_async_proxy.sh，ARC代理单独编译后链接为
build/cd-async-proxy-20261114/runtime/cd_async_proxy.dylib。延迟线程按Metal/AGX镜像
枚举类，hook同步MTL4 render compiler；原同步完成后创建ready影子代理，检查device/
label/gpuResourceID及binding解析，销毁影子并返回原PSO，无额外native编译。避免
将proxy关联到它强持有的原PSO造成循环；未知/mesh/tile descriptor放行，异常不
改变返回值。日志async-proxy-<pid>.log含original_returned=1 async_enabled=0。
run.sh显式shadow时追加独立dylib到DYLD_INSERT_LIBRARIES，保留原插件及配置；
CD_ASYNC_PROXY_LIBRARY可指定绝对路径，缺库拒绝；CD_ASYNC_PIPELINES=1等未支持
pending模式明确拒绝启动，不静默降级。无变量默认链不变，未覆盖生产dylib。
独立真实PSO宿主注入通过，确见AGXG18GFamilyCompiler hook与checks=pass；启动器
新增3项stub测试，当前33项全过。负向测试发现错误echo的变量紧邻中文分号会被bash
误识别变量名，已改${ASYNC_PROXY}并复测。测试报告
build/cd-async-proxy-launch-20261114/report.json保存host/stdout/sidecar日志和SHA。
本工具环境uid0的NSHomeDirectory实际/var/root，与HOME=/Users/LOCAL_USER
读取实际账户日志路径，不冒称玩家日志归属改变。未启动/附加游戏、未提交GPU命令、
未改变FI呈现或宣称异步收益；生产插件仍99ecf38d...。尚未完成pending游戏调用者
准入及FI真实fallback，不能把shadow验证当这两项已交付。

**HStool同步2.05本机实物核验（2026-11-14，用户要求）**：官方
https://crimsondesert.pearlabyss.com/en-US/News/Notice/Detail?_boardNo=157
于11-13发布2.05.00，Steam Mac已推送并新增Mac DLC购买/下载支持；未据此假定本机
DLC已安装。本机Steam build26636972、bundle1.0.35/466，主程序SHA已变为
8b1ecedb4bb4c5a8f728acfbd6c8e6e3d1c4b67c5fc82a35bdaa0f4b7148068e；此前所有
f3071a...地址/原始指令门控均是旧构建证据，不能移除SHA保护硬套新版本。本机root
仍仅app/packages，无dlc子树，34个PAMT。旧doctor原文全部通过，非格式破坏。
新增HStool compatibility.py和doctor --report <全新JSON> --jobs8：8进程验证索引
CRC/布局/PAZ存在性、pathc闭合/升序/唯一/头/冲突名、PAPGT重拼/CRC链，记录主程序/
索引SHA、Steam build、bundle及覆盖边界；拒绝覆盖报告、写packages/app，未新增
归档写入/部署接口。报告build/cd-hstool-205-compatibility-final-20261114.json：
34PAMT正常，pathc311717条/666头/16冲突，compact PAPGT39组/34CRC吻合/5组未装。
没有将营销补丁号由bundle硬猜或将PAPGT结构通过冒称签名已验证。

首次shader往返29332错误均为当前Python环境缺lz4，非资产损坏；旧失败报告
cd-paair-roundtrip-205-20261114保留，不作格式错误证据。新建隔离
build/hstool-205-venv（Python3.14、lz44.4.5、cryptography50.0.2），未改全局Python。
补HStool requirements.txt、Python3.10+明确门控；paz.require_entry_dependencies在
shader analyze/paair-roundtrip起worker前检查实际需要的LZ4/ChaCha依赖，缺包直接
环境错误，不生成伪全库坏资产报告。6个新增兼容/保护/真实spawn2/依赖测试，与
shader/root/repack/roundtrip共27项通过；存档/数量/挑战/表/容器合成回归50项通过。
初用模块式测试因既有测试相对import路径失败，改PYTHONPATH=tests:.后50项通过，
未顺手重构旧测试；未读取玩家存档。

0017索引新SHA2a7b5382cc43544e0f2f71aa06c77f3f5bf95b2d1286de4a3b086b44e00a8984。
8进程完整paair审计29579/29579逐字节一致、0异常（旧28317），具名root238（旧237），
普通shader29341仍明确envelope-only，MTLB内部/尾部语义不冒称完整；结果
build/cd-paair-roundtrip-205-verified-20261114/report.json。8进程shader analyze
build/cd-hstool-205-shaders-20261114：29341主库条目/10715去重库/238无独立库，零
清点失败；8个分层样本AIR解码成功（6fragment/1vertex/1kernel），不外推全库数学/
精度/运行期覆盖。不需要改PAMT/VFS/paair结构解析，无“仅改版本号”的伪升级。
使用说明tools/HStool/COMPATIBILITY.md。后续用新索引重新清点/新输出，旧checkpoint
身份不混用。未启动/附加/操作游戏、无GPU工作，未改生产shader/插件/启动配置/
真实资产/玩家存档；本轮仅HStool、合成测试及交接改动。旧原神工作线不受影响。

**gpudebug high GPU状态只读研究（2026-11-13）**：没有执行high采样/锁频/设备
condition。复制本机/usr/bin/gpudebug与GPUToolsDebugService的arm64e slice离线REA
分析，未改原系统文件；universal直接导入因多架构provider限制拒绝后才显式lipo。
客户端SHA40524698...、slice0143a396...；服务slice be8e08a0...，完整身份与Evidence
保存在build/gpudebug-high-research-20261113/。客户端解析0x1000041e4确认
default=0/low=1/medium=2/high=3，放入GTDebugProfileRunRequest，经profileRun: XPC。
本机服务GPUDBServiceImpl profileRun:=0x1001887d8，异步worker0x10018896c把
request.gpuState原值装NSNumber，写字典GPUState，归档到GTReplayProfileTimeline的
profileData，再交回放profile:。这证明high是实传的性能状态请求，不是画质或显示标签。

Apple官方Optimizing GPU performance及WWDC21/10157明确：GPU性能状态由OS根据
温度/系统设置/利用率等管理，Metal工具可诱导指定状态，但仅在设备可维持时；Xcode
Metal Debugger默认使用捕获时的性能状态。**纠正此前将default宽泛理解为普通自动
调频的倾向**：本CLI只确认enum0，尚未追回放backend证明它与Xcode UI默认完全同义。
不能把high叫超频、温控绕过、固定某MHz或玩家永久高性能开关。服务含
kDYFEMTLDevice_newPerformanceStateAssertion_error字符串只是线索，未闭合该私有
方法的调用/lifetime。GPUToolsReplay链接目标无独立磁盘镜像、位于shared-cache路线，
本轮未整库提取。仍未知实际MHz、具体驱动落实/释放以及并行游戏的影响；不得因
请求用途是回放就保证对全局硬件零影响。保存官方JSON和URL、2份REA Evidence后
close_binary，未启动/附加游戏、未新回放/捕获、未改生产/系统设置。

**Safari MCP核查CDUMM补丁实现（2026-11-12，用户要求）**：只读浏览
faisalkindi/CrimsonDesert-UltimateModsManager的master页面（首页显示最新提交4d5a0f8、
v3.17.19），查看src/cdumm/engine/{apply_engine,delta_engine}.py与
src/cdumm/archive/{overlay_builder,papgt_manager}.py，未下载执行其程序。
delta_engine按同尺寸稀疏差异生成SPRS，其他情况用bsdiff4/FULL；ENTR存解压内容和
条目元数据。它不是“差分就能绕过认证”。overlay_builder将修改后内容压缩/按需
ChaCha20重加密，写新PAZ、记录新的offset/comp_size/decomp_size并构造新PAMT；
apply_engine生成overlay目录、事务暂存，再调用PapgtManager.rebuild更新组表及
PAMT哈希。其2.04防护是主动拒绝：Apply/Revert先查game_uses_signed_index，
识别compact PAPGT或base compact PAMT后直接返回错误；rebuild自身也拒绝4B头+
64B尾的compact PAPGT，没有重生成签名/保留认证绕过或Mac资源投喂实现证据。
README明确称2.04不能安装mod；原生macOS GUI支持不等于当前归档写入可用。
结论：其新overlay+重建PAPGT路线不能解决本机.paair改尺寸投递；事务/差分缓存
可作工程参考，不能据此恢复文件层改PAMT路线。未修改HStool、运行期插件或游戏。

**Safari MCP读取CDUMM #458（2026-11-12）**：查看issue正文及当前可见维护者/
AgentKush评论，页面仍Open；时间线有折叠活动，点击Load more后仍有remaining提示，
不声称穷尽隐藏项。正文记录3.17.13误读2.04索引，PAMT零keys却报Apply成功，
将735B原PAPGT重写为50B、仅0041/0042；并存在Rescan误删0036–0040语音包的问题。
维护者明确3.17.14修复读取/保护，未解决安装；3.17.17合入每build只读表布局，
最新可见维护者评论仍称issue为“way in”和2.04 writer locators保持开放。
AgentKush报告2.04.08 base137表313535记录、DLC76表33889记录严格tiling，
但明确非写入/游戏验收。WantedInfo示例两种字段顺序都字节闭合，错误顺序却读出
256×价格，说明闭合/原样往返不独立证明字段语义；可作为我们paair解析边界的提醒。
该issue无可确认的.paair写入器、PAPGT认证突破或Mac投喂实现。来源
https://github.com/faisalkindi/CrimsonDesert-UltimateModsManager/issues/458 。

**独立只读存档工具（2026-11-12，用户授权）**：新增`tools/HStool/save.py`及统一
`save inspect <file>`、`save check <file>`。参考SaveUltimate提交3836771d的格式规则，
未移植/嵌入其项目；参考来源和许可边界见模块头及SAVE_READONLY.md。支持SAVE v2
128B头、原始ChaCha20计数布局、解密后压缩数据HMAC-SHA256、raw LZ4及PARC schema/
0–7类字段完整递归遍历，验证块闭合、对象指针/长度、标记和遗漏指针。128MiB输入/
展开上限、64层深度；未知版本/尾随数据/类型及损坏记录明确失败，不容错修复mission行。
不导出值/名字/schema字符串，不自动读取相邻lobby，不写存档/备份/明文，无编辑接口。
inspect仅结构计数，check仅通过状态；成功0、失败1；通过不保证游戏加载或玩法语义正确。
本机7槽的save+lobby共14文件全部通过完整遍历，前后SHA不变，无上传/落盘明文。
合成测试覆盖全部字段、容器/记录篡改、未知布局/深度、ChaCha RFC与跨字进位、CLI隐私/
无写入；原HStool shader/CLI 7测试通过。未启动/附加游戏、未改设置/部署。

**副本重编码往返（2026-11-12，用户授权）**：新增`save_roundtrip.py`及
`save roundtrip <隔离副本目录> --out <全新目录>`，强制save.save/lobby.save成对输入，
拒绝真实Mac存档根及子目录、符号链接路径、硬链接输入、嵌套输入/输出和已有输出。
无替换payload参数，不改值/编号，不自动部署。先认证/完整遍历两文件，再LZ4 HC9
重压、随机nonce、HMAC/ChaCha重封装，保留其它原头字节；内存解码比对及落盘重新
读取均逐字节比较解压内容并复检PARC。输出目录0700、文件0600；失败只清理自己
新建的输出，不覆盖源文件。路径保护面向正常本机使用，不宣称抵御恶意并发目录替换。
16项合成测试全过，含原只读8项与新增副本/权限/隐私/篡改/失败清理/路径保护8项。
真实数据验证仅只读复制7槽14文件到批准的临时目录，对副本重编码；14份落盘重解码
内容完全一致、真实源文件前后SHA不变，临时加密副本/输出退出时已清理，未保存明文。
没有修改真实槽位/配置、启动或附加游戏；通过不保证游戏接受重编码或原pair语义一致。

**首项存档编辑：副本阿比斯神器数量（2026-11-12，用户授权）**：新增
`tools/HStool/save_artifacts.py`及`save set-artifacts <完整槽位副本目录>
--quantity N --out <全新目录>`。参考SaveUltimate 3836771d物品目录与Skills.cs确认
普通Abyss_Artifact物品键75001（非封印/褪色神器），仅支持InventorySaveData下
背包2、已有且唯一的ItemSaveData堆叠。按schema路径和字段类型/宽度定位，不扫裸字节；
未知布局/缺失/多堆叠/目标编号重复均拒绝，不插入物品。只替换_stackCount的8B，
其余解压字节、编号、技能点保持不变，lobby原加密文件逐字节复制、不改计数器。
Parc新增可选内部visitor采集字段边界，inspect/check默认仍不输出任何值/名字。
N必须显式传入1..999999999（工具输入边界，不是已验证游戏安全数量），无默认数量。
拒绝真实Mac槽位输入/输出、链接、硬链接、已有输出及输入输出嵌套；输出backup/
为整个输入槽位副本的逐字节备份（含额外文件/空目录），edited/为完整修改副本。
先写验备份再写修改文件；输出目录0700/文件0600，解码落盘重读比对和PARC/目标复检，
检测输入树变化；失败仅清理自己新建输出，不覆盖源。最多256MiB槽位、4096文件/
目录、目录深32，单文件仍128MiB；普通本机路径防护，不宣称抗恶意并发目录替换。
11项新增合成测试覆盖定点修改/边界/空背包/歧义/类型/完整备份/权限/失败清理/链接/
并发变化/CLI隐私；与原存档16项及shader/CLI7项共34项。真实slot0仅只读确认目标布局，
原save+lobby前后SHA不变，没有生成真实存档修改产物。用户尚未指定槽位/目标数量，
没有擅自选择数量、部署、启动或附加游戏；结构验证不保证读档/玩法安全。直接真实
槽位写入仍未实现，必须另获流程及授权。说明见HStool/SAVE_READONLY.md编辑章节。

**用户授权新槽位slot102测试（2026-11-12记录）**：用户明确指定用最新slot0制作
副本、阿比斯神器加111并写入新slot102。执行前确认游戏未运行、slot102不存在；
slot0当前205，候选316。先在`~/Library/Application Support/HStool/save-tests/
slot0-to-slot102-20261111T181644060093Z/`保存完整source-slot0及result/backup，
用既有copy-only编辑器生成result/edited并验证，随后一次性独占新建真实slot102，
写save.save和原样lobby.save；没有覆盖原槽位或修改编辑器的真实路径禁令。
落盘重读HMAC/LZ4/PARC及数量316验证通过，唯一解压改动限定为原数量8B；lobby
原加密文件逐字节一致，所有原槽位文件前后SHA不变。备份及report.json保留在上述
受限权限目录，无明文落盘。时间目录20261111T181644...来自本机UTC时钟实读，不
伪称当天目录为12日。未启动游戏、未验证菜单识别/读档/显示数量或Steam云同步；
不能宣称游戏内接受已通过。此授权仅限新slot102，不扩大为任意真实槽位写入许可。

**slot102用户验收补齐**：用户随后确认新档在游戏中出现、能读取且数量为316，
记录为本次普通神器+111编辑被游戏接受；助手未另启动游戏，不扩大为其它编辑安全。

**普通/褪色神器数量成为HStool标准功能（2026-11-12，用户授权）**：既有
`save set-artifacts`新增`--kind normal|faded`，normal=75001、faded=75002，省略
默认normal兼容旧CLI；`edit_copy`/`artifact_stack`等Python入口新增keyword-only
item_key默认75001，仅允许这两个物品键，拒绝封印/任意ID。每次仅修改所选种类
已有唯一bag2堆叠的8B数量，不影响另一种、编号/技能/任务；不插入物品、不隐式换种。
沿用完整输入槽位backup/、edited/、新目录不可覆盖、lobby字节不变及真实路径禁令。
严格核对列表布局、目标编号不与其它库存物品重复；空背包的合法缺席列表不误判损坏。
新增tests/test_hstool_artifact_quantities.py的14项合成测试，覆盖两类互不串改、旧CLI/
API兼容、上下限/缺席/歧义/身份/未知类型、完整备份/权限/隐私、链接/真实路径/
并发变化/失败清理。原只读8+roundtrip8+shader/CLI7与新增14共37项全通过。
帮助及SAVE_READONLY.md更新。未读取/修改真实槽位或生成个人存档输出、未启动/
附加游戏。普通slot102的用户验收是既有事实，褪色仅本次合成测试通过，尚未游戏
读档验收；“标准功能”不扩大为任意数量/所有版本安全或授权写入真实槽位。

**帮助入口补齐（同日用户要求）**：HStool入口/`save`/`save set-artifacts`帮助列出
两类神器用法及副本/备份/目标数量/不可写真实槽位边界，新增`-help`等价于`--help`
（保留原`-h`，不转换`--`后的字面参数）；新增帮助等价/无编辑调用测试，总38项通过。

**副本挑战目标/完成编辑（2026-11-12，用户授权实现）**：新增save_challenges.py，
统一`save complete-challenges <完整槽位副本> --catalog <离线JSON> --completion
<离线JSON> --root KEY [--root KEY...] [--checkpoint LEAF...] --out <新目录>`。
独立实现参考SaveUltimate 3836771d Challenges.cs的行为，不嵌入上游项目/游戏目录。
两份规则须显式提供且clientSources/sourceSha256非空相等、根及后代均有完成模板；
这些是用户指定的可信离线规则，不冒称签名验证。根重复/循环/共享后代/未知布局/
缺模板/未知状态拒绝，checkpoint仅单根下的叶；不支持任意state或回退未完成。
完整挑战写根/后代并按模板更新所属quest，单目标只改选中叶；已完成mission幂等。
使用已有最大有效任务时间，不伪造墙钟；state5配套模板count/ui/branch及usedTags，
保留旧标签并仅合入参考已知标签，清延迟字段。可新增缺失任务行，按schema生成
mask/缺席数组标记/绝对指针/长度；原列表必须先逐字节往返。结构变长后重定位所有
已验证对象指针/size、块目录/总长；新任务表逐字段与计划相等，范围外只容许已知
重定位元数据差异。不改物品/奖励/技能，lobby加密原文不变。不执行原item-use触发。
沿用隔离路径/禁止覆盖/链接限制与完整backup/edited，先验备份再写候选、输入树
变化和落盘重新认证/解码/PARC复检；失败仅清自己新输出，无自动部署。
7项新合成测试涵盖叶/完整/缺行/幂等/时间状态/标签/嵌套及后续块重定位/备份/失败
清理等，与既有HStool38项共45项全部通过。用既有source-slot0隔离副本（非真实槽位）
及固定提交离线规则，目标4294966792完成1行、根1000905完成4行均通过完整落盘复检，
临时输出退出清理，输入pair逐字节不变。未读取/写入真实槽位、未启停/附加游戏。
游戏接受/奖励或事件后效未验证，不能因结构通过宣称游戏完成可用。说明与-h/-help
入口已补。普通神器slot102的既有游戏验收不扩展到本功能。

**170种封印神器只读研究（2026-11-12）**：只读查询SaveUltimate固定提交3836771d
的item_names/item_details/challenge_catalog/dlc_content与ChallengeCatalogBuilder.cs。
170条同名Sealed Abyss Artifact具唯一物品键，150条内部编号0001..0150连续、20条
0201..0220_Ocean（键1006397..1006416全部列于其DLC items）。全部maxStack=1、
groupKey=18315；161条有详情，描述相同、图标同为4095318812，0142..0150的9条无
详情，不能凭缺失认定废弃。Challenge_SealedArtifact_前缀有141个带children的根，
含单手剑/盾/弓/狩猎/坐骑/生活/犯罪等；Ocean的航海8+游泳10条也有获得→目标→
使用的子任务链，尚不能将170物品完整一一配对。明确字符串映射仅找到0091：
物品1002019→根mission1000905(Harmonious Hooves IX)，获得子mission4294966793
显式引用Sealed_Abyss_Artifact_0091，目标4294966792为夜间骑马Delesyia到Pailune，
使用子mission1003344。特别注意catalog objectiveEdit.artifact字段是“使用”子
mission键（builder L117..126明确生成），不是物品键；数值相同也不能跨表配对。
本轮没解析原游戏item-use触发/奖励/消费表，不宣称所有170均活跃、任意复制可重复
领奖或已知每项奖励。75002详情明确是返还投入属性/技能的力量用途，不能把褪色神器
当封印神器用完的残骸。未改工具、游戏、存档或部署，只更新本交接。

**封印神器原包使用条件/任务逐项映射（2026-11-12，用户要求）**：新增独立只读
HStool `data sealed-artifacts <packages/0008/0.pamt> --reference-items <离线目录JSON>
--reference-challenges <离线挑战JSON> --out <全新目录>`，research_sealed_artifacts.py
及static_info.py。离线参考固定SaveUltimate 3836771d，只下载JSON不执行社区代码；
运行工具本身不联网。索引扫描覆盖本机34个PAMT，仅0008含binarystaticinfo；本机
游戏根只有app/packages，无DLC子树。逐表严格验证uint16/uint32数量的name-before-key
目录、记录边界/身份和PAMT CRC，condition名字允许实际出现的CR/LF/TAB，不因此宽放
其它表。ItemInfo的payload+47根键由使用条件中的二进制/完整文本双重核对，不凭
同名/整数碰撞强配；参考挑战标题只是历史注释，关系来自原游戏表。

最终报告`build/cd-sealed-artifacts-mapping-final-20261112/{report.json,mapping.csv}`：
0008 PAMT SHA256=35cb2c2816c5f8dd136b2987bbefbd9aff572c9f1c22dacbc9264f3a87906312。
170参考条目中本机141条全部mapped-static，29条明确absent-in-supplied-local-tables，
零unresolved；缺失为0142..0150的9条及0201..0220_Ocean的20条，不能据此断言废弃。
原ItemInfo7069/ItemUseInfo10203/ConditionInfo10830/MissionInfo6872；141条均stack1。
ItemInfo在已顺序读取的第三可选数组中引用各自两个ItemUseInfo（type_raw15/18）；
15的有界条件数组指向ConditionInfo，描述符为cd_seq_use_sealedartifact_0001及
quest/stagechart_common2，剩余38B尾部保留为opaque SHA，不宣称完整use grammar。
ConditionInfo解析raw opcode1组合及predicate74(root,subindex)，重编码表达式必须
与完整文本CompleteSubMission(...)及显示名前缀吻合（部分长显示名确实截断）。
121条单条件，20条AND多条件：2项3条/3项8条/4项5条/5项3条/7项1条，共193叶；
141/141的条件索引恰等于根任务children[1:-1]的索引，输出对应子任务键供查证，
不冒称已追到运行时索引函数实现。根任务的owner和children同属原QuestInfo，
本机mission/quest头体4份SHA与参考catalog的sourceSha256全部相同。

例0091：物品1002019→use1009491/1009492→条件1000468→根mission1000905
(Vehicle_IX)→quest1000035，获得4294966793/目标4294966792/使用1003344；
必须区分ConditionInfo键1000468与同数字的其它表条目，不能混为mission键。
例0001物品1000822→根1000594(Sharpened Spear II)，0011物品1000812→根
1001048(Greymane's Vow)，需目标1..4全部AND。原序列在0014存在paseq/paseqc/
pastage，局部字符串只见动画/效果等，未解析完整序列或奖励；nm名字筛选无命名
CompleteSubMission入口，不把零命中当功能不存在。type18也只记录raw/SHA未命名。
因此闭合的是静态物品→使用条件→挑战根/目标/所属任务，不是奖励/消耗/可重复性或
运行分支执行。旧v1报告121映射/20复合条件未解析、v2报告已141映射都保留历史，
以final为当前含索引对应及源码签名的结果。补完缺失20需对应DLC原表，缺失9需
实际含这些记录的版本；不从参考编号捏造原包关系。

8项独立合成测试通过（双count目录/身份/坏长度/UTF8/条件AST/不同表同键排除/
引用冲突/标签不改关系/新输出CLI），既有HStool38项回归通过。没有读写玩家存档、
改游戏资产/设置/生产插件、启动/附加游戏或新capture；仅新增离线研究工具及报告。

`doctor` 的判据（2026-11-07 实测：34 个 PAMT + pathc + papgt 全 ✓、6.3 s）：每个 pamt 的 `header_crc == pa_checksum(body[12:])`、布局消耗字节数 == 文件大小、PAZ 文件齐备、pathc 布局闭合且 checksum 严格升序、papgt 重拼与原文逐字节相同且每组 `pamt_crc` 等于对应 pamt 头。任一项失败返回码非零。负向测试已验证：篡改 pamt 一个字节 → 报「头 CRC 不匹配」并退出 1。

实测：`0.pamt` 211,743 条 / ~30 GB；pathc 311,658 条、pamt 0 的 29,514 个 .dds checksum 100% 命中。

`paz.py` 的 `decompress_partial` 承接 compression_type=1 的引擎自定义 LZ（首字节 0x01/0x02）——原实现来自已删除的 C# 工程 `CrimsonDesertTools`（2026-10-03 那版，含打包逻辑），该工程在 2026-11-07 单包化时删除；打包路线本身已因 papgt 认证失效（§9.4），故未保留。

### 9.4 格式要点（DLC 后的 PAMT v2，别再用旧版资料）

- **权威来源**：`Ratty123/CDMW-Full`（MIT，持续更新）的 `cdmw/core/archive_format.py` / `pathc_format.py`；旧版 `lazorr410/crimson-desert-unpacker` 的格式已被 DLC 打破，只有 crypto 部分仍有效。GitHub 直连被墙，用 `https://ghfast.top/https://raw.githubusercontent.com/...` 代理拉源码。
- **只读解包器的现状（2026-11-08）**：lazorr410 原版已被 DLC 打破；社区有维护分支 Nexus `mods/3916`「Unofficial Crimson Desert Unpacker Updated」，但它自己就推荐改用 CDMW。轻量替代是 Nexus `mods/3210`「**CDMW Archive Lite**」（v1.2.0，156 MB，只做归档浏览/预览/导出）。三者在我们的定位：**原版=历史源头，Updated=过渡，CDMW(Full/Lite)=现行权威**；全部 Windows 程序，但 CDMW 是 Python 栈，代码可读可复用。
- PAMT v2 布局：`[crc u32][paz_count u32][unk u32]` → PAZ 表(paz_count×12B: id/size/sep) → 目录块 → 文件名块 → folder 表(count×16B) → file 表(count×16B `<IIIIHH>`) → 可选扩展名表。file 表的 `paz_index` 直接对应 `<N>.paz` 文件名。
- VFS 名字块两态：有扩展名表 ⇒ **compact**（varint 父距离 + u8 名长，parent=self-distance，0⇒root）；无 ⇒ 旧式 `[parent u32][len u8][name]`（0xFFFFFFFF=root）。路径 = folder 前缀 + 相对名 + `extensions[flags>>8]`。
- **flags 语义**（`<IIIIHH>` 末尾的 u16）：`compression = flags & 0xF`（0=none 1=partial-DDS 2=LZ4 3=zlib 4=quicklz），`encryption = (flags>>4) & 0xF`（3=ChaCha20）。**不要按扩展名猜加密**——大量非 XML 条目也加密。
- 解密：ChaCha20，key/IV 由条目 basename（小写）经 lookup3 hashlittle（initval `0x000C5EDE`）派生；`comp_size != orig_size` ⇒ LZ4 block，**先解密后解压**。
- `0.pathc`：游戏按 `pa_checksum("/"+path)` 查 DDS 头/mip 大小，**不在表里的纹理画占位图**。checksum 是 lookup3 变体（初值 `0xDEBA1DCD`、尾部零填充不掩码），与 key 派生的 hashlittle 不同。布局 28B 头 → 共享 DDS 头 × header_size → checksum 升序表 → 条目 ×20B → 冲突表 ×24B → 文件名区。
- `0.papgt`：两种布局，靠头部判定。**legacy** = 12B 头（`u32 unknown` + `u32 body_crc == pa_checksum(data[12:])` + `u8 count` + `u16` + `u8`）+ count×12B 记录 + 名字块；**compact**（2026-10 之后的构建，本机即此）= 4B 头，其中 **count 在 byte[2]、版本 2 在 byte[3]** + count×12B 记录 + 名字块 + **64B 不透明认证标签**。记录 `<III>` = `[flags][name_offset][pamt_crc]`，`flags` 高 16 位是语言位（全语言 `0x007FFF00`），`pamt_crc` 必须等于该组 `0.pamt` 的 `header_crc`。
- **papgt 在 compact 布局下不可写**：游戏认证那 64B 标签——多挂一个目录、标签沿用原字节，游戏报 `PAPGT 파일 로드 실패` 并且一个组都不挂载（CDMW 在 2.04.02 实测）。这直接判死了"新加 `NNNN/` 组 + 回填 papgt"的装 mod 路线（2026-10-03 那版 C# 工具就是这么做的，现在失效）。可行方向只剩**在既有组内做等长/等 CRC 的原地替换**。
- `0.paver` / `0.papk` 都以 `pa_checksum(前 n-4 字节)` 收尾（已逐一验证）；`0.paver` 内含 ASCII `dlc_01`。
- 未支持：compression 3/4（当前包 0 条）、partial-DDS 的 mip 重建（裸写已是合法 DDS）、papgt 写入（见上）。

### 9.5 已知事实

- **文件层 mod 可行（2026-11-07 真机验证）**：改 `0012/4.paz` 里 `cursor.xml` 的 `SizeX="32px"`→`"48px"`（等长、pamt 与 papgt 全不碰），游戏正常启动、12/12 数据加载、读档成功、**光标明显变大**。`pamt` 的 PAZ 表里那条 `pa_checksum(整 .paz)` 已故意失效，游戏照常运行且 Steam 的"库完整性验证"（`added_count: 0`）没有回滚文件。
  → **结论：`paz` 内容校验和在启动/挂载时不强制校验；`papgt` 的 64B 认证只约束组表本身，不约束组内数据。** 只要改完条目的 `comp_size`/`orig_size` 不变，`paz → pamt → papgt` 整条链不受影响。工具：`tools/HStool/inplace_probe.py`（`patch` / `status` / `restore`）。
- LZ4 压缩条目也能等长改：**不重压缩**，只改 LZ4 流里对应的字面量字节并重新解压自校验；若目标字节被编码成匹配段、或是别处的复制源，工具会拒绝（`paconfig.txt` 就是这种几乎全去重的文件）。
- 本包统计（0000/0.pamt）：compression/encryption 分布 = (0,0) 37,652 / (0,3) 22,454 / (1,0) 73,580 / (2,0) 51,831 / (2,3) 26,226 —— 加密不限于 XML，约占 1/4。
- **改 pamt 必然被拦（2026-11-07 实测）**：把 `0016/0.pamt` 的 paz 内容 CRC 翻 1 bit 并重算头部 CRC（papgt 不动），启动即报
  `packMeta Crc가 틀립니다. file(…) papgt(…) pamt(…)` → `Group(0016)의 PAMT파일 로드 실패!` → `리소스 로더를 초기화하는데 실패했습니다`。
  `file(…)` 是游戏自行重算的 pamt CRC，逐组与 papgt 登记值比对。**结论：任何改变 pamt body 的操作（改条目尺寸/偏移/增删条目）都不可行，即"缩体积"类 mod 在文件层被彻底封死。**
- `pathc` 可写：无自校验、papgt 也不引用它；改完布局仍闭合、游戏正常启动。但**它不是纹理格式的来源**（把某条目的 header_index 指到 DXT1 头，渲染无变化）。
- **UI 图集不是标准 DXT 块**：`ui/texture/cd_common_00.dds` 的 `orig_size - 128 == 1024×1024`（1 字节/像素），而 pathc 头标称 DXT5（应 2 MB）。这些是引擎私有的 partial 预览表示，运行时重建后再上传。四次实验（DXT1 数据、DXT1+改条目头、DXT5 块、0xFF 全填）视觉表现完全一致且与改动前相同 —— 该图集上的像素改动**未被采样**，此前看到的"透明划块+彩点"是游戏既有渲染表现。
- **显存口径**：DXT/BC 是 GPU 原生采样格式，压缩数据直传不展开，所以换格式**会**同时省显存（DXT5 8bpp → DXT1 4bpp，减半）；但省显存最有效的是**降分辨率**（边长减半 = 显存 1/4）。前提是引擎直传 BC 数据；对上面那种 partial 表示，档案里省字节不等于显存省字节。
- papgt 记 39 组，其中 34 组有实存 `0.pamt`（CRC 全吻合），5 组（0036-0040）目录为空、无 pamt —— 是未安装的 DLC 占位。
- 全库条目约 180 万（34 个 pamt 之和），`0009` 45 个 paz / `0015` 57 个 paz 是最碎的组。
- pamt 0 只覆盖 pathc 的 311,658 条中 29,514 条；全量对照要把 0000-0026 的所有 pamt 都传给 `--pamt`。
- pathc 的 665 个共享 DDS 头是去重后的纹理形状（1024² DXT1 mips=11、512² DXT5 …）；16 条 collision 带显式文件名。

### 9.6 运行时注入路线（纹理显存，2026-11-07 定方向）

**为什么必须走运行时**：文件层所有"改体积/改尺寸"的操作都要动 pamt，而 pamt 的 CRC 被 papgt 逐组校验（§9.5 实测日志），改则整组拒绝加载。等长替换又只能改"同格式同尺寸"的字节，而 UI 图集还是引擎私有 partial 表示、像素改动未被采样。结论：想降显存/换格式，只能在**纹理创建时刻**动手。

**第一步：先量（不做任何优化）**

hook Metal 的纹理创建路径，把 descriptor 全量记录下来，按 `format × 宽 × 高 × mip 数 × storageMode` 聚合出"显存当量"排行，先看清谁是大户。

要点（容易漏的地方）：

- 真正的创建入口在 **device** 上，不是 `MTLTextureDescriptor`：`newTextureWithDescriptor:`、`newTextureWithDescriptor:iosurface:plane:`、`newTextureWithDescriptor:offset:bytesPerRow:`（+ `…bytesPerImage:`）、`MTLHeap` 的 `newTextureWithDescriptor:` / `…offset:`、以及 `MTLBuffer` 的 `newTextureWithDescriptor:offset:bytesPerRow:`。只 hook 第一个会漏掉大量纹理（原文写的 `…heap:offset:` 不存在，实际是 buffer 变体）。
- 这些是协议方法，实际类由 Metal 内部提供；swizzle 要打在运行时查到的具体类上（遍历 `objc_getClassList` 找实现了该 selector 的类），不能假设类名。
- 记录字段至少要 `pixelFormat / width / height / mipmapLevelCount / sampleCount / usage / storageMode / textureType`。
- 日志落到 `~/Library/Application Support/Pearl Abyss/` 之外的固定路径（游戏会自己往那写日志，别混）。

**S1 已落地（2026-11-07）：`tools/cd_plugin/`**

```
cd_plugin.m   探针 dylib（hookkit + texprobe；bypass 留空位，S3 再做）
build.sh      clang -dynamiclib -fblocks + adhoc 签名（只链 libobjc/libSystem，不链 Metal/Foundation）
run.sh        CD_TEXPROBE=1 校验 + DYLD_INSERT_LIBRARIES 启动（拒绝重复实例；补 SteamAppId=3321460）
```

运行：`CD_TEXPROBE=1 ./run.sh`，日志 `~/Library/Logs/cd-plugin/texprobe-<pid>.log`（30s 一次 `snapshot` 报告 + 退出 `destructor` 报告，防 SIGKILL 丢数据）。

三个踩过的坑（下次照此实现，不要回退）：

- **绝对不要用 `objc_getClassList`**：它内部 `realizeAllClasses()`，在 dyld 初始化阶段把全进程（AppKit / Swift / SceneKit）的类全部 realize，触发 `+[NSView initialize]` → `NSViewDebugInitializeMetricsOverlayDebugging` → 递归 13 万层栈溢出 SIGSEGV（2026-11-07 真机首跑即崩，冒烟用的命令行工具不暴露）。改成按镜像枚举：`_dyld_image_count` / `_dyld_get_image_name` 挑出路径含 `Metal.framework` / `MetalTools` / `AGX` 的镜像，再 `objc_copyClassNamesForImage` + `objc_lookUpClass`（两者都是纯元数据，不 realize、不触发 +initialize）。
- **`objc_copyClassNamesForImage` 返回的名字串不能逐个 `free()`**（当前运行期把整块一起分配），否则 `pointer being freed was not allocated` 直接 SIGABRT。只 free 外层数组。
- **真机设备类 `AGXG18GFamilyDevice`（含 `FamilyHeap` / `FamilyBuffer` / `FamilySparseHeap`）要等 `MTLCreateSystemDefaultDevice()` 之后才随 AGX 驱动 bundle 加载**，ctor 里扫一遍只能拿到 `MTLTools*`（那套只在开 Metal 调试层时才用）。所以必须轮询补挂：首扫推迟 300ms（避开 dyld 初始化阶段），之后 10ms×60 → 50ms×40 → 500ms×200，共覆盖约 100s；轮询靠「镜像数量没变就直接返回」降到几乎零成本。另外**不要在 ctor 里做扫描**，那时 AppKit 还没准备好。

测量口径：字节数按 block 尺寸算全 mip 链（BC1/BC4 = 8B/4×4，BC2/3/5/6/7 = 16B/4×4，非 BC 按 pixelFormat 位宽），再乘 `arrayLength` / cube×6 / 3D depth / sampleCount；未知格式按 4B/px 估并单独告警。`heap_used` 是 `MTLHeap.usedSize` 实测增量（与估算值互为校验）。

**三种「显存」口径不可混用（2026-11-08 实测，工具 `build/gpu-mem-accounting/`）**

| 口径 | 怎么取 | 语义 | 实测（本机 8192² RGBA8 = 256 MB/张） |
| --- | --- | --- | --- |
| 分配（探针） | 本探针按 descriptor 估算 | 每条创建都累加，**含未填充**、含 churn | 建 3 张即记 768 MB |
| 驻留（footprint） | `footprint <pid>` / `task_vm_info.phys_footprint` | **只有真正写入数据才计账** | 只创建 private tex 时 +0.0 MB、shared +2 MB（元数据）；`replaceRegion` 写满 +256 MB；private 用 render pass clear 写满 +256 MB |
| GPU 驱动侧 | `ioreg -r -c AGXAccelerator -d 1` → `PerformanceStatistics` 里的 `Alloc system memory` / `In use system memory` / `In use system memory (driver)` / `Allocated PB Size` | **系统级**（所有进程合计），`Alloc` 跟随分配、`In use` 不跟随本次填充 | 建 768 MB 时 `Alloc` +841 MB，`In use` 仅 +40 MB |

→ 所以「统一内存下 Metal 分配直接进 phys_footprint」只说对一半：**分配只占虚拟地址空间，写满才计入 phys_footprint**。对账时：探针给归属与分配量，`footprint` 增量给真实驻留（滞后于分配），`ioreg Alloc` 只能当全局旁证。`In use system memory` 目前看不出跟随单进程填充的规律，别用。这三个键同时是 IOReport 通道（`IOReportLegend` 里可见），程序内采样待验证权限。

**注意这是「创建累计」不是常驻显存**：每条创建都累加，销毁不扣。对 drawable / IOSurface 这类反复重建的对象会严重高估（真机主菜单 30s：`device-iosurface` 234 条 = 7285 MB，单条约 31.6 MB ≈ 3840×2160 BGRA，实际常驻只有轮转的那几张）。要区分「活着的」必须再加 dealloc 侧计数（S3 或 S1.5）。

冒烟验证（`build/cd-plugin-smoke/`，`./smoke.sh`，不启游戏）：宿主是**真机形态**而不是命令行工具 —— AppKit GUI 应用（NSApplication + NSWindow + NSView 真画一次）+ ObjC/Swift 混装（`marker.swift`）+ 用 `DYLD_INSERT_LIBRARIES` 在 dyld 初始化阶段注入，与游戏完全一致的加载时序。三个用例、七条断言：

| 用例 | 断言 |
| --- | --- |
| 1. `CD_TEXPROBE=1` | E4 排行输出、驻留集（`SmokeResidencySet allocs=3 bytes=101.3MB`）、tensor（`dtype=16 rank=2 [256x256] 0.12MB`）、pipeline 计时（`sync≥1`）、**MetalFX 曝光埋点**（`exposureTexture set≥1`） |
| 3. `CD_TEXPROBE=1 CD_FX_EXPOSURE=1.0` | 不崩（回归 `[texture device]` / `newTextureWithDescriptor:error:` 两个坑）、覆盖开关生效、覆盖后仍正常绑定曝光纹理 |
| 2. 只注入不给 `CD_TEXPROBE` | 退出码 0、零日志（E2） |

MetalFX 那段是**真起一个 Metal 4 的 temporal scaler**：`MTL4CompilerDescriptor` → `newCompilerWithDescriptor:error:` → `[fd newTemporalScalerWithDevice:dev compiler:comp]`（拿不到编译器退 Metal 3 路径），1×1 `R32Float` 曝光纹理 + `autoExposureEnabled=NO`。注意 MetalFX 是独立框架、用到才加载，所以建载体前要先 `[MTLFXTemporalScalerDescriptor class]` 强制加载并 `usleep(400ms)`，让探针的镜像扫描先挂上 hook。

**注意这个 harness 不能复现真机那次崩溃**：我单独写了一个「ctor 里只调 `objc_getClassList(NULL,0)`」的 dylib 注入进去，进程正常跑完 —— 真机崩溃还需要游戏自身的因素（其栈里是 `__CFAllocatorCustomMalloc` 与 malloc zone 反复重入，PA 引擎很可能自挂了分配器）。所以「不要在 ctor 阶段 realize 全进程类」是设计约束，不能指望冒烟挡住；唯一可靠的验收仍是真机启动一次。

**E4 判据已改（2026-11-07，真机数据否决了原阈值）**：原规则「`total < 10000` 即 SELFCHECK FAIL 并拒绝排行」在本作上会把完全有效的采样判死 —— 真机主菜单只有约 5 条/秒（120s 才 600 条，5 分钟约 1500）。改成按**覆盖率**判定：`hit_entries < 2` 或 `total < 500` 才 FAIL 拒绝排行；`500 ≤ total < 10000` 照常输出排行并加一行 `[warn] 样本偏少`。报告头固定打印 `hit=n/7 hooked=n/7`。

**S1 真机实测（2026-11-07，原始日志 `build/cd-texprobe-20261107/menu-200s.log`）**

- 两次会话：用户那次 120s（`total=600`，读档 SaveSlot100 → SaveSlot0 后正常 Terminate）；我这次 200s 停在主菜单（`total=872`）。**全程无崩溃**。
- 入口分布：只有 `device-desc`（164 条 / 403 MB）和 `device-iosurface`（708 条 / 22.3 GB 累计）。`device-offset` / `device-offset-img` / `heap-desc` / `heap-offset` / `buffer-offset` **真机命中全为 0** —— 尽管这几类都已挂上（`hooked=4/7`）。结论：**这套引擎不使用 MTLHeap 批量分配，也不用缓冲区视图纹理**，`MTLDevice` 直建 + IOSurface 两条路覆盖全部。
- 排行第 1 是纯 churn：`BGRA8Unorm 3840×2160 ×702 = 22.2 GB 累计`，就是 CAMetalLayer 的 drawable 轮转（`use=0x0`），常驻只有 3 张 ≈ 95 MB。**「创建累计」口径的典型陷阱，不能当显存读**。
- 剔除 churn 后主菜单真实占用全是渲染中间件，**没有任何 BC 压缩游戏贴图**（世界贴图还没流式加载）：`RGBA16Float 1920²×6 = 95 MB`、`BGRA8 3840² rt×2 = 63 MB`、`BGRA8 1920² rt×4 = 95 MB`、`RGBA16Float 960²×6 = 24 MB`、`R16Float 960²×20 = 20 MB`，合计约 350 MB。
- **结论**：主菜单只能拿到渲染目标/中间件占用；要回答「世界贴图谁是显存大户」必须进游戏跑图。另外游戏正常退出时不一定会跑 dylib 的 destructor（`Terminate` 那次就没有 destructor 报告），最终报告以最后一次 30s `snapshot` 为准。

**已知未知**：这套引擎是否把所有纹理都走 `MTLDevice` 创建（若走 MTLHeap 批量分配，hook 面要扩大到 heap）；partial 表示在运行时如何重建（重建点可能就是注入的最佳挂点）。这两个问题都靠第一步的日志回答。

**S1.5：Metal 4 的另外两条显存路径（2026-11-08 已补）**

这台机器的游戏是 **Metal 4** 后端（`API Backend : Metal4`，`GPUFamilyMetal4`=5002），二进制里查到的 Metal 4 符号证实它用了两样我们原先没覆盖的东西：

| 路径 | 二进制证据 | 影响 | 探针处理 |
| --- | --- | --- | --- |
| `MTLTensor` | `newTensorWithDescriptor`、`MTLTensorDescriptor`、`MTLTensor` | tensor 也分配显存，**纹理 hook 完全不覆盖** | hook `-[MTLDevice newTensorWithDescriptor:error:]`，报告里单列 `-- tensors --`；字节数直接读 `allocatedSize`（tensor 自己 conform `MTLAllocation`），不做估算 |
| `MTLResidencySet` | `newResidencySetWithDescriptor:error:`、`addAllocations:count:`、`requestResidency`/`endResidency`、`useResidencySet:`，且游戏自己命名了 `GraphicsResidencySet`/`RenderResidencySet`/`FramePacingResidencySet`/`DedicatedResidencySet` | 驻留由**游戏显式声明**，"创建量"与"常驻"差得更远 | hook `addAllocation:`/`addAllocations:count:` + 创建点，按 set 的 label 聚合 `allocs` 与各 allocation 的 `allocatedSize` 之和 |

两个坑（已踩过）：

- **真机类是 `AGXG18GFamilyResidencySet`，但它不声明 `MTLResidencySet` 协议** —— 只靠 `class_conformsToProtocol` 挂不上（`classes_hooked` 只有 MTLTools 那几个）。退路必须是「同时实现 `requestResidency` + `addAllocations:count:`」的元数据判定。
- **set 自己的 `label` 属性在真机返回 nil**，名字只在 `MTLResidencySetDescriptor.label` 上 —— 创建 hook 里要从 descriptor 取，否则全是 `<unnamed>`。

冒烟已覆盖（`smoke.sh` 三条断言）：`SmokeResidencySet allocs=3 bytes(added)=101.3MB`（BC7 5.33 + buffer 32 + heap 64）、`dtype=16 rank=2 [256x256] bytes=0.12MB`，均与手算一致。

### 9.7 着色器管线：MSC 只在打包阶段用，运行时是死依赖（2026-11-08 实证）

**结论：`libmetalirconverter.dylib`（MSC）是"链着但从不调用"的加载期依赖。** 三条独立证据：

1. `dyld_info -bind` 与 `-lazy_bind` 里 `_IR*` 符号数都是 **0**（nm 在 stripped 二进制上会漏，这两条才是权威）；
2. `nm -gU` 导出 116 个 `IR*` 入口，把**全部换成 `__builtin_trap()` 的 26 KB 空桩**装上后，游戏主菜单 50s + **进图（Load SaveSlot0/100）170s 全程不崩、无新崩溃报告**；
3. 但**删掉文件游戏就起不来** —— 它是硬依赖 `LC_LOAD_DYLIB`（不是 weak），dyld 在 `main` 之前就报 `Library not loaded`。所以"删了启动不了"不能当作"运行时会调用"的证据。

顺带：游戏带 `com.apple.security.cs.disable-library-validation` + `allow-dyld-environment-variables`，因此 MSC 被手工替换成 GTK 4.0b3 版本后照常运行，行为无任何变化（本机现状：`libmetalirconverter.dylib` = 60 MB 的 4.0b3，`.bak` = 57 MB 的 Pearl Abyss 原版，TeamIdentifier `57S64SYSTT`）。

**MSC 在打包阶段做什么**：把 DXIL/HLSL 转成 MSL→metallib，并生成 reflection。产物进包：

- 包 `0017` = **28,317 个 `.paair` + 24,424 个 `.pareflect`**，路径 `shadercache__/metal/osx/<hash>_<hash>_<n>_<hash>_deba1dcd_deba1dcd.paair`
- `.paair` 不能假设统一头长：2026-11-10 全量核查，type=5 的样本是 **24B 头 + 长度指定的 MTLB + 尾部数据**（此前20B记录错误）；其它类型的 MTLB 偏移还有8/25/28/33/37/40/61。必须同时校验前置长度字段和 MTLB 自身长度，不能直接切20B，也不能把所有尾部当库内容。部分条目无独立 MTLB，见 [本地shader清点](docs/cd-local-shaders-20261110.md)。
- 运行时统计（探针 `-- shader libraries --`）：**`newLibraryWithData:` 53,632 次 / 1.44 GB**，`newLibraryWithSource:` 仅 **3 次 / 11K 字符**，`binary-archive` **0 次**

→ 即"离线烘焙 metallib、运行时直接 `newLibraryWithData:` 喂给 Metal"。想省 60 MB 磁盘，用空桩顶替 MSC 完全等价（已验证）。

**已排除/未排除**：已排除主菜单 + 读档进图这一段出现运行时 MSC 调用；未排除"`.paair` 缺失的变体在极端设置组合下现编"（需改画质档位制造 miss 才能验，未做）。

**首次启动的"着色器编译加载画面"与 MSC 无关（2026-11-08 冷缓存实测）**：清掉 `$(getconf DARWIN_USER_CACHE_DIR)com.apple.metal` / `com.apple.metalfe`（备份在 `/tmp/metal-cache-backup.tgz`）后重跑，游戏的编译画面**只出现约 2 秒**，且那次装的仍是 trap 桩 —— **没崩、无崩溃报告**。同一次会话统计：`newLibraryWithData: 51,557 条 / 1.36 GB`，其中 **51,555 条耗时 <5 ms**（`-- library timing --`），`newLibraryWithSource:` 仍是 3 条 / 11K 字符。→ 2 秒不在 MSC、也不在 `MTLLibrary` 创建，而在**pipeline state 创建**（metallib/AIR → GPU ISA），量化结果见 §9.8。

**另外**：真机 `-- residency sets --` 显示引擎大量使用驻留集（一次会话 59 个，其中一个 17,622 条 allocation / 411 MB），且有具名的 `CAMetalLayer.residencySet`、`Bufferization Residency Set`。注意其中一个 set 的 `bytes(added)` 高达 24.6 GB —— 又是创建累计口径（同一批 allocation 被反复 add/remove），不能当常驻读。

### 9.8 管线编译与 MetalFX 曝光（2026-11-08 探针实测）

探针固定输出这两段，作为常规指标保留：`-- pipelines --` 与 `-- metalfx --`。

**管线编译全部是同步的（`mtl4-async=0`）**

| 场景 | sync 条数 | 合计 | 单条最大 | >10ms |
| --- | --- | --- | --- | --- |
| 启动（主菜单，75s 会话） | 5,289 | 1.20 s | **136 ms** | 8 |
| 读档（SaveSlot101） | 5,283 | 2.82 s | 22 ms | 9 |

- hook 点是 **`_MTL4Compiler`**（`MTL4Compiler` 协议），不是 `MTLDevice` —— 只挂 Device 会得到 `sync=24` 的假象。真机类名 `_MTL4Compiler` / `MTL4GPUDebugCompiler`。
- 二进制里 `newRenderPipelineStateWithDescriptor:compilerTaskOptions:completionHandler:` 这类异步接口**存在但一次没用**，全部走 `…:error:` 同步版本。这就是 Xcode Instruments 把读档过程标成 insights/hang 的根因（新变体在渲染线程上就地编译，而不是丢后台）。
- 这是可优化点：Metal 4 已经给了 `compilerTaskOptions` 异步任务，改成异步 + 占位 pipeline 能把卡顿换成人眼更容易接受的"物件晚出现"。

**MetalFX 曝光由引擎提供，不用 scaler 的自动曝光**

```
-- metalfx -- autoExposure off=20 on=0 | exposureTexture set=24358 nil=0 | setExposure=0
```

- `setAutoExposureEnabled:` 调用 20 次全部传 `NO`；`setExposureTexture:` 每帧绑定引擎自己的曝光纹理（75 s 共 24,358 次，从不为 nil）；标量 `setExposure:` 一次没调。
- 引擎自带完整曝光链（二进制可见 `_exposureAdaptationMode`、`_fixedExposureValue`、`_exposureLowPercent/_exposureHighPercent`、`_enablePreExposure`、`_additionalExposureCompensation`）。同时开 MetalFX 自动曝光会**双重适应**（直方图慢适应 + scaler 每帧估计）→ 亮度"呼吸"、时域抖动被放大。传自己的曝光是正确做法，不是 bug。
- 具体类：`_M4FXTemporalScalingEffectV4`（Metal 4 变体）、`_MFXTemporalScalingEffectV4`、`_MFXTemporalScalingEffectBBR` 等，都在 MetalFX 镜像里（扫描时要把 `MetalFX` 加进镜像过滤）。
- 曝光纹理形态实测：`pixelFormat=55 (R32Float) 1x1 storageMode=Private` —— GPU 写、CPU 读不到，所以只能用"替换"而不是"读出来再判断"。要读真实 EV 得加一次 1 Hz 的 blit 回读到 shared buffer（未做）。

**曝光可三档切换（默认不干预）：`CD_FX_EXPOSURE`**

| 取值 | 行为 | 实现位置 |
| --- | --- | --- |
| 不设 | 完全不介入，引擎原值 | — |
| `<正数>` | 把引擎的曝光纹理换成自建的 1×1 R32Float 常量纹理 | `setExposureTexture:` 里替换 `tex` |
| `auto` | 改用 **MetalFX 官方自动曝光**：不再传曝光纹理（传 nil），并把 `setAutoExposureEnabled:` 强制改成 `YES` | 描述符的 `setAutoExposureEnabled:` setter 里改写参数 |

**关键坑：`setAutoExposureEnabled:` 只存在于描述符类上，scaler 对象没有这个方法** —— 所以 `auto` 模式只能在描述符的 setter 里覆盖（引擎建 scaler 前会传 `NO`），不能写在每帧的 `setExposureTexture:` 里（第一版就这么错的，冒烟用例 4 直接照出来）。实测 auto 模式 60s：`autoExposure off=0 on=26`（引擎 26 次 NO 全被改写）、`exposureTexture set=0 nil=11070`，无崩溃。

另两个已踩的 crash 来源：`[texture device]`（真机纹理对象没有 `device` selector，改用 dlsym 取 `MTLCreateSystemDefaultDevice`）、`newTextureWithDescriptor:error:`（Metal 里根本没有这个 selector，只有 `newTextureWithDescriptor:`）。

冒烟 4 个用例覆盖：不设/常量/auto/不给 `CD_TEXPROBE`（E2），全部通过。注意 `auto` 与常量都只影响 MetalFX 这一侧；若引擎 tonemapper 用另一份曝光，两者会不一致 —— 观感问题只能 A/B 截图判断。

### 9.9 测量口径修正（读 `managing-metal4-resources/references` 之后，2026-11-08）

官方 skill 包补齐后（`vendor/gptk-skills`），核对出探针三个口径错误并已修正：

| # | 问题 | 修正 | 依据 |
| --- | --- | --- | --- |
| 1 | 字节只按 format×尺寸×mip 算，**忽略 storageMode** —— memoryless 的 depth/MSAA 被按满尺寸计入（4K depth 虚报 32MB） | `storageMode == 3` 时字节记 0，报告头加 `memless=N` 只报条数 | `references/storage-and-upload.md`：memoryless 只存在于 tile memory |
| 2 | residency 的 `bytes(added)` 是累计，无法区分常驻 | 增加 `now=` 列（快照时读 set 自己的 `allocatedSize`），并 retain 该 set 防止报告期 use-after-free | `references/residency.md`：`addAllocation` 只改用户态、`commit` 才同步；GPU 提交只快照"关联了哪些 set" |
| 3 | `RSS_CAP = 64` 装不下 | 提到 256（真机实测 64 个 set 就触发 1279 次 overflow） | 同上：队列级 32 / cmd buffer 级 32，引擎会超 |

**真机实测（主菜单 30s，修正后）**

```
total=318 memless=0 bytes_est=5218.5MB hit=2/18 hooked=12/18
CAMetalLayer.residencySet   allocs=5      added=   40.5MB  now=  40.5MB
<unnamed>                   allocs=1606   added=23045.8MB  now=2048.7MB   ← 11 倍虚高
<unnamed>                   allocs=16254  added=  386.2MB  now=   0.9MB   ← 429 倍虚高
```

`added` 与 `now` 差两个数量级这件事，是**正面证据**：驻留集被反复 add/remove 复用，累计值毫无意义，只有 `now` 能代表常驻。这条也解释了为什么"按创建累计"的纹理排行必须配合 `footprint` 增量做交叉验证。

`memless=0` 说明**主菜单不用 memoryless**；进图后是否出现未知，需要在跑图时再看一次。

另注：`st=managed` 大量出现在 `device-iosurface` 的 BGRA8 上 —— 这不是错误（IOSurface 支撑的纹理在 macOS 上走 Managed），但 Metal 4 已移除 `StorageModeManaged`，所以这些条目属于引擎的 IOSurface 互操作路径，不是可优化对象。

### 9.10 可选：强制关闭 HiDPI（`CD_DISABLE_HIDPI=1`，默认关）

实现：hook `CAMetalLayer` 的 `-setContentsScale:` / `-contentsScale`，一律钳到 `1.0`（getter 也返回 1.0，保证引擎按 1x 算尺寸）。镜像过滤里加了 `QuartzCore` 才能扫到 `CAMetalLayer`；判定用"同时实现 `setContentsScale:` + `contentsScale` + `nextDrawable`"这套纯元数据特征，不 realize。

**实测（真机，主菜单）**

```
[hidpi] 已强制 1x 渲染（class=CAMetalLayer）
[hidpi] contentsScale 2.00 -> 1.0
[hidpi] setDrawableSize layer=0x787a9d0240 -> 1920x1080     ← 未开时是 3840x2160
```

**踩过的两个坑**

1. **不要顺带钳 `drawableSize`**。contentsScale 生效后引擎自己就会请求 1920×1080；再按 scale 除一次会变成 960×540（双重缩小）。第一版按 `bounds` 钳还得到过 800×450 —— bounds 在那一刻不是呈现层的几何，不可信。
2. `setDrawableSize:` 目前只留了**只读日志**（前 8 次），因为它是判断"尺寸由谁决定"的关键证据。

**重要限制（已实测修正）**：这个开关只改变 **layer/drawable** 尺寸。引擎内部渲染尺寸由它自己的画质设置决定，与 drawable 解耦 —— 本机设置为「1080p 输出 + 超分性能模式」时，实测 `[metalfx] scaler 输入 960x540 -> 输出 1920x1080`（6 个实例全一致），即**渲染 540p、放大到 1080p**。所以关 HiDPI 对**显存几乎无收益**：它缩掉的是排行第 1 名那张 3840×2160 的 drawable 池（churn，常驻只有 2–3 张），省的是合成带宽而不是渲染成本。真降显存仍要走引擎分辨率设置或 S3 的纹理降采样。

### 9.11 两个 4K 私有 RT 与 drawable 池（2026-11-08 实测）

**结论：那两个 3840×2160 BGRA8 / Private / usage=0x7 的 RT 是 MetalFX 帧插值（帧生成）的输出缓冲。**

取证方式是给 `newTextureWithDescriptor:` 加大尺寸条件埋点 + `backtrace` + `dladdr` 符号化（只在 w≥2560 且 storage=Private 且含 RenderTarget 时触发，最多 4 次）：

```
[4krt] #1 3840x2160 usage=0x7 storage=2 label=- frames=14
   #5 CrimsonDesert_Steam + 0x3e7bd78
      pa::DelegateBase<...>::method_stub<pa::FrameInterpolationMetalFX,
        &pa::FrameInterpolationMetalFX::runFrameInterpolation(RenderingContext*, ICommandBuffer*)>
```

- 恰好 **2 张**（双缓冲），各 31.6 MB，合计 **63 MB**；`usage=0x7` = ShaderRead|ShaderWrite|RenderTarget。
- **为什么超分输出只有 1080p 而它却是 4K**：帧生成必须跑在**呈现分辨率**（面板 3840×2160），与超分目标解耦。二进制里 `FrameInterpolationOutput_%u` 就是这些缓冲的命名模板。
- 旁证：`newFrameInterpolatorWithDevice:` / `...:compiler:` 都在二进制里，说明帧插值确实启用。

**drawable 池实测**（给 `setDrawableSize:` 加只读埋点，读 `maximumDrawableCount`）：

```
[drawable] 1920x1080 count=3 pool=23.7MB
```

- CAMetalLayer 的 drawable 是 **1920×1080 × 3 = 23.7 MB**，远小于排行里那些 4K 条目。
- 排行第 1 名（3840×2160 BGRA、`device-iosurface`、累计 12.8 GB、n=405）**不是 drawable**，而是引擎自己导入的 4K IOSurface（Managed，可 CPU 访问），累计值仍是 churn，不能当常驻读。
- 结论：**drawable 池只有 24 MB，没有优化空间**；能动的只有帧插值那 63 MB 的 4K 输出，以及 4K 帧生成本身的带宽/算力成本（4K 帧生成比 1080p 贵约 4 倍），后者是性能问题而非显存问题。

### 9.12 帧生成（MetalFX Frame Interpolation）输出降分辨率：`CD_FX_FI`（默认关）

**最终输出90FPS限速候选（2026-11-12，用户要求）**：cd_plugin新增fps_limit.h，
`CD_FPS_LIMIT=90`显式启用，0/不设关闭，合法范围1..240，重启生效。目标为包含FI的
最终drawable节奏，不是把基础渲染锁90再翻倍。仅hook真实CAMetalLayer的nextDrawable，
子类继承覆盖、自己override/DisplayLink预获取等路径可能绕过；本轮未验证游戏最终
presented FPS，不能宣称物理显示已锁90。按layer关联NSMutableData保存时钟和mutex，
单调绝对相位+mach_wait_until，普通调度超时保留相位，落后完整interval重置相位防
追赶突发；不改GPU wait/signal、present时间戳、FI算法、vsync或游戏设置。不丢帧。
仅限速不能制造性能，90Hz不整除120Hz时可能显示不均，显示器刷新/VRR另需现场确认。
SDK核对CAMetalLayer nextDrawable、NSData mutableBytes/dataWithLength与mach_time头。
合成ObjC宿主test_fps_limit.m验证45个interval=0.500298s、46调用原返回值保持、
重复挂钩去重、独立layer、长停顿无追赶预算；不是完整游戏/FI显示验证。
27项启动器stub与8组auto归零GPU回归通过；未启动/附加/停止游戏、未capture。
签名后原子部署tools/cd_plugin/cd_plugin.dylib，SHA
99ecf38d63f48d9772bc0a7402a37e475140dcb2305e819e0db020ea42ea6b2f，旧dc1fc2...备份
build/cd-fps-limit-20261112/cd_plugin-before-fps.dylib。原auto/Bloom/fast包不改。
玩家原启动命令加CD_FPS_LIMIT=90即可；不擅自改为默认限速。启动日志应见
[fps-limit] installed，再由用户确认最终FPS，覆盖/精度不足时需继续追真实呈现路径。

**90 FPS限速用户现场验收通过（2026-11-12）**：用户明确反馈“90 FPS限速我手动
测试成功！”，记录为本次游戏中90 FPS限速功能的用户验收。此前“游戏最终FPS待验证”
是部署时历史状态，本次现场反馈已补齐；助手未另行读取HUD/日志，不编造测量工具、
帧时间分布、FI开关状态或物理面板扫描率。保持现有部署和CD_FPS_LIMIT显式启用方式，
不擅自改为默认90。该验收与完整paair原parser候选投喂是独立事项，后者仍未通过。

**前提（2026-11-08 实测，先看这条再谈收益）**：帧插值的输出尺寸**跟随当前呈现路径**，不是固定的 4K。

| 场景 | FI 输出实测 | 可缩空间 |
| --- | --- | --- |
| 窗口 1080p（1080p + 超分性能 = 960×540→1920×1080） | **1920×1080** | **无**（已经是目标尺寸） |
| 全屏 4K | 3840×2160（那两张 63 MB 私有 RT，见 §9.11） | **有**，可降到 1920×1080 |

因此 `CD_FX_FI=auto`（跟随 drawable）只在全屏 4K 下有实际作用；窗口模式下是空转。要缩就用显式值。

**用法**

```bash
CD_TEXPROBE=1 CD_FX_FI=1920x1080 /LOCAL/previous-workspace/tools/cd_plugin/run.sh   # 全屏 4K 时降到 1080p
CD_TEXPROBE=1 CD_FX_FI=auto      /LOCAL/previous-workspace/tools/cd_plugin/run.sh   # 跟随 drawable
# 不设 = 完全不介入
```

**实现（两处必须同步改，否则 MetalFX 尺寸校验失败）**

| 位置 | 动作 | 依据 |
| --- | --- | --- |
| `newFrameInterpolatorWithDevice:[compiler:]`（描述符） | 调原实现**之前**改写 `outputWidth/outputHeight` | `MTLFXFrameInterpolator.h`：descriptor 上 readwrite，实例上只读 |
| `newTextureWithDescriptor:` | 命中 FI 输出签名（尺寸 == 记录的原输出尺寸 且 `storage=Private` 且 `usage=0x7`）时同步改宽高 | 引擎自己按原尺寸建这两张 RT |

**验证（实测日志，两条必须成对出现）**

```
[fi] 描述符 output 1920x1080 -> 1280x720
[fi] 输出纹理 1920x1080 -> 1280x720
```

只出现一条 = 引擎另一侧用了独立数值，此时需要改成"先记录、再改写"的两阶段模式。

**踩过的两个坑（都会导致"完全截不到调用"）**

1. **帧插值描述符不实现 `setAutoExposureEnabled:` / `setExposureTexture:`**，所以不能挂在 MetalFX 超分那条判定分支里，必须单独用 `newFrameInterpolatorWithDevice:` 判定。主菜单 Metal HUD 显示 60→120（帧生成确实在跑）却一条日志都没有，原因就是这个。
2. **去重守卫必须按类**：Metal 4 的帧插值描述符是子类（`_M4FX...`），用全局布尔会把子类挡在门外。改成 `g_fi_cls[]` 按类查重后立刻截到。

**代价/收益**：FI 像素量按面积下降（4K→1080p 是 1/4），省 47 MB 显存 + 显著带宽；因 drawable 本身就是 1080p，4K 插值后还要缩回去，属白算，故画质几乎无损。

**运行时变更（改分辨率 / 切全屏）时的行为**

| 操作 | `CD_FX_FI` | `CD_DISABLE_HIDPI` |
| --- | --- | --- |
| 窗口 ↔ 全屏 | 新插值器重建 → `fi_patch_desc` 再次拦截改写 | 全屏会再调 `setContentsScale:` → 照样钳 1.0 |
| 改渲染分辨率 | 新输出尺寸被记录并改写 | 无关（与渲染分辨率解耦） |
| 换显示器 | 无关 | 新 layer 走同一套 hook，仍钳 1.0 |

**为此修掉的两个漏洞（都会让开关在运行中悄悄失效）**

1. **`auto` 会取到陈旧 drawable 尺寸**：`g_last_dw_w/h` 原先写在日志节流块里，凑满 8 种尺寸之后就不再更新，中途切全屏后 auto 仍按旧值算。现在每次调用**无条件更新**，只把日志留在节流里。
2. **多插值器互相干扰**：菜单与游戏可能同时存在输出尺寸不同的插值器（实测见过 4K 与 1080p 两种）。原先只记一个"原始尺寸"，后建的会覆盖先建的，导致纹理匹配失败 → MetalFX 尺寸校验不过。现在记录**最多 4 组原始尺寸**，纹理命中任意一组即改写。

**剩余边界**

- **只缩不放**：`目标 ≥ 原尺寸`直接跳过，避免把低分辨率硬拉高。
- **两阶段风险**：若某插值器在 hook 装上之前就已创建（启动极早期），它不会被改写；日志表现为该尺寸的 `[fi] 输出纹理` 从未出现。
- **`auto` 在全屏 4K 下等于不缩**（drawable 也是 4K），故运行时改分辨率后想要收益，仍应用显式值 `CD_FX_FI=1920x1080`。

**第二步：再改（默认关，用 env 开关）**
- 只对 `usage` 含 `ShaderRead` 且不在白名单的贴图动手；**排除**渲染目标、深度/模板、字体图集、UI 图集、`sampleCount > 1`。
- 手段优先级：**降分辨率**（边长减半 → 显存 1/4，需重新生成 mip 链）> 换 DXT1（2 倍，丢 alpha、有色带）。
- 任何一步失败（尺寸非 2 的幂、mip 链不整除、格式不支持）都必须回退原始 descriptor 并留一行日志，禁止静默降级。

**与其它工作线的关系**：这是 macOS 侧实现，可复用 `app/Compat/` 里既有的 swizzle 模式（`HiDPIDisable`/`GameModeAutoFullscreen` 都是同一套路），但与 iPad/原神那条线互不影响。

### 9.13 世界贴图不在 MTLTexture 上：显存账本要改成 buffer + heap（2026-11-08 实测）

**结论先说**：进图后角色站在场景里、草/水/角色都正常渲染，但探针在 `MTLDevice`（含 AGX 真机类）、`MTLHeap`、`MTLBuffer` 视图、`MTLTextureViewPool` 四条纹理创建路径上**全程零命中**。世界资源是**以 buffer / 堆内 buffer 承载**的。所以 S3 的"纹理降采样"必须先确认目标到底是不是纹理对象，否则会对着 52 种渲染中间件空转。

**测量口径修正（重要）**：Metal HUD 里的 `App 7–8 GB` 是**虚拟地址**，不是常驻。同一时刻 `ps -o rss` 只有 **2.4 GB**。以后报"显存"必须写清是 HUD 值、RSS 还是 `phys_footprint`。

**所有数字的前提（缺一不可）**：`Minimum` 画质 + 窗口 1080p（1920×1080）+ 超分 50%（渲染 960×540）+ **光追关闭**。
硬证据在 `~/Library/Application Support/Pearl Abyss/CD/save/user_engine_option_save.xml`：

```xml
<EngineOptionSave _selectPreset="Minimum">
  <_viewportSize _value="1920 1080"/>
  <_displayType _select="Windowed"/>
  <_upscaleResolution _select="50%"/>
```

游戏设置里也已人工确认光追为关。**换画质/开光追后这些数字不成立**：RT 会引入 `_enableRTAO`、`_enableRaytracedDirectionalLightShadows`、`_enablePathTracingDenoising`（FidelityFX compute 降噪）等额外 pass，buffer/heap 账本必须重测。另注：`Minimum` 是贴图最少的一档，所以"世界贴图零命中"这条证据的力度要打折——不排除换高档后部分贴图会以 `MTLTexture` 形式出现。

**RT 开/关对照（2026-11-08 实测，同机同窗口 1920×1080 + 超分 50%）**

结论先说：**Mac 版有光追**，游戏 UI 里可开，且太阳/月亮阴影是**独立子项**。

| 指标 | Minimum（RT 关） | Custom + RT + 太阳阴影 | 差值 |
| --- | --- | --- | --- |
| buffers | 9398 / 2219 MB | 10168 / **4874 MB** | +770 / **+2655 MB** |
| heaps | 708 / 2358 MB | 1040 / **4995 MB** | +332 / **+2637 MB** |
| 其中 heap-placement | 1660 / 798 MB | 2034 / **3607 MB** | +374 / **+2809 MB** |
| device-length | 8128→ / 1412 MB | 8128 / 1258 MB | −154 MB |
| shader libraries | 51557 / 1361 MB | 53586 / 1440 MB | +2029 / +79 MB |
| residency 纹理形状种类 | 5 | **40** | +35 |
| pipelines sync | 5285 / 1.33s | 6454 / 3.03s（max 792ms，慢 3 次） | +1169 |
| 驻留集 `RayTracingAccelerationStructure` | 无 | n=1 | 新增 |

**光追的代价几乎全部落在 heap placement（+2.8 GB 累计）**，而不是设备直建 buffer；纹理形状从 5 种暴涨到 40 种（`600x638` 17193 次 / 累计 26.8 GB、`2048x92` 669 次）。

**配置写法（已验证）**：不要手改 `_selectPreset`，直接在游戏 UI 里开，引擎会自己写成

```xml
<EngineOptionSave _selectPreset="Custom">
  <EngineOption Template="/OS_M_OSX::Default.engineoption">
    <EngineOptionGraphics Name="_graphicsOption" Template="/OS_M_OSX::Minimum.engineoptiongraphics">
      <OptionBool Name="_enableRaytracing" _value="True"/>
      <OptionBool Name="_enableRaytracedDirectionalLightShadows" _value="True"/>
```

两条实测结论：
- `_enableRaytracedDirectionalLightShadows` **手写也能被接受**（退出回写后仍在）
- `_enableNvidiaReflex` 同样被接受但**无实际作用**（Mac 无 NVAPI / AMD Anti-Lag 驱动层）

**测量警告**：RT 会话里驻留集出现 `sets=256 overflow=9799`（我们的表只有 256 槽），**9799 个驻留集未被统计**，所以上面的 residency 数字是**下限**。

**驻留集统计修正（2026-11-08 晚，哈希表 + live/peak 版本实测）**

把驻留集表从"256 槽线性查重"改成"4096 槽指针哈希 + 开放寻址"，并给每个集合加 `live`（add 计数、remove 递减）与全局 `peak` 高水位：

```
-- residency sets -- sets=4096 overflow=10528 live=97895 peak=97909
```

- `sets` 是**已用槽位**（4096 = 满表），不是集合总数；实际出现过的不同集合约 **1.46 万**（4096 + overflow）
- **overflow 仍以每次快照 +400~500 增长**，且表中大量条目 `allocs=0` —— 这些是每帧/每 command buffer 新建后就丢的空集。要如实统计必须把 `RSS_CAP` 提到 ≥16384，或改成"只给非空集合建条目 / LRU 复用"
- 新增的 `now=` 列（净驻留字节）才有意义；`bytes(added)` 是累计口径，同一批分配被反复 `addAllocation` 会膨胀成几十上百 GB（实测最大一条 added=154 GB，now 只有 2.8 GB）
- 真正有内容的集合只有 7 个：2,836 MB / 671 MB / 88.7 MB / 64.6 MB / 46.3 MB / 40.5 MB（`CAMetalLayer.residencySet`）/ 1.7 MB×5
- 全进程净驻留项 `live=97,895`，峰值 `peak=97,909`

**Tensor 来源已结案：是 MetalFX 超分器，不是游戏的 inline tensor ops（2026-11-08 晚实测）**

在驻留集 add 时按类名含 `Tensor` 打 `backtrace` + `dladdr`，四条命中（`AGXG18GFamilyTensor`，2.50 MB 与 1.47 MB 各两份）调用栈完全一致：

```
#2  -[_M4FXTemporalScalingEffectV4 initWithDevice:descriptor:compiler:history:]  (MetalFX)
#3  -[MTLFXTemporalScalerDescriptor newTemporalScalerWithDevice:compiler:]  (MetalFX)
```

游戏本体的栈帧（`#18` 起）只是普通渲染任务回调。结论：**本作没有使用 Metal 4 inline tensor operations，Tensor 分配全部由 MetalFX 时域超分器内部产生**。这与静态扫 28,317 个 `.paair` 的 0 命中互相印证，`newTensorWithDescriptor:error:` / `:offset:error:` 两个入口 `calls=0` 属正常，不是漏挂 hook，这条线不必再查。

同会话另一条旁证：MetalFX 输入 `960x540` → 输出 `1920x1080`（超分 50%，与 §9.13 前提一致）。

**三次真机会话的一致结果（主菜单 → 读档 → 进图）**

| 指标 | 主菜单（10s） | 进图后（190s） | 增量 |
| --- | --- | --- | --- |
| 纹理创建条数 | 184 | 915 | +731（全是同一批 RT/drawable churn） |
| 纹理形状种类 `distinct` | 52 | 52–54 | ≈0 |
| buffers 条数 / 字节 | 8161 / 1360 MB | 9398 / 2219 MB | +1237 / **+859 MB** |
| MTLHeap 个数 / 字节 | 475 / 1834 MB | 708 / 2358 MB | +233 / **+524 MB** |
| 进程 RSS | — | 2.4 GB | — |

**进图后纹理排行的真实内容（52 种形状的全部大头）**

```
BGRA8Unorm   3840x2160  n=3018   added=95.5 GB（累计）  ← CAMetalLayer drawable churn
RGBA8Unorm    600x456   n=20202  added=25.3 GB          ← 每帧重建，约 1 MB/张
BGRA8Unorm   1920x1080  n=21
RGBA16Float  1920x1080  n=6      ← 95 MB，主渲染中间件
R16Float      960x540   n=22
```

最大的一张**非 RT 纹理只有 512×512（mips=9，1.33 MB）**。世界贴图一张都不在。

**buffer 分账（新增两条探针后才看得见）**

```
device-length    n=7733   bytes=1412 MB   -[MTLDevice newBufferWithLength:options:]
heap-placement   n=1660   bytes= 798 MB   -[MTLHeap newBufferWithLength:options:offset:]  ← 以前完全没记账
device-nocopy    n=1      bytes=   1 MB   -[MTLDevice newBufferWithBytesNoCopy:length:options:deallocator:]
device-bytes     n=4      bytes=   8 MB   -[MTLDevice newBufferWithBytes:length:options:]
device-scratch   n=0                      -[MTLDevice newScratchBufferWithMinimumSize:]（私有 API，本机未实现）
```

最大的几个尺寸档：1 MB ×113、8 MB ×14、96 MB ×1、32 MB ×3、1.4 MB ×63。

**旁证**：驻留集里就有一个游戏自己命名的 **`Bufferization Residency Set`**，与上表互相印证。

**这几条路都已排除（不要重复试）**

| 路径 | 实测 | 结论 |
| --- | --- | --- |
| `newTextureViewWithPixelFormat:textureType:levels:slices:` | `calls=0` | 引擎不用这个视图 API |
| `MTLTextureViewPool` 的 `setTextureView(FromBuffer):descriptor:atIndex:` | `from_buffer=0 from_texture=0` | 不是 buffer-backed 纹理视图 |
| `MTLHeap newTextureWithDescriptor:[offset:]` | 0 | 堆里没有纹理 |
| `MTLBuffer newTextureWithDescriptor:offset:bytesPerRow:` | 0 | 没有 buffer 转纹理 |
| `MTLTensor` | 0 | 不参与 |
| `newBufferWithBytesNoCopy:` / `newBufferWithBytes:` | 1 条 / 4 条 | 可以忽略 |
| CoreVideo `CVMetalTextureCacheCreateTextureFromImage` 用 `__DATA,__interpose` 接管 | **SIGBUS 崩溃（exit 138）** | 见下方"踩坑" |

**踩坑：不要用 `__DATA,__interpose` 接管 CoreVideo**

本 dylib 只链 libobjc + libSystem，不链 CoreVideo，interpose 表的 replacee 只能靠 `-Wl,-U,_symbol` 悬空解析，拿到的不是可调用的原实现。游戏在 MetalFX 建完曝光纹理后立刻 **SIGBUS（exit 138）**。已回滚并删掉 `-U`。要观测这条路径必须先把 CoreVideo 加进链接再 interpose，或改用 `dlopen` + patch `__la_symbol_ptr`。

**顺带修掉的启动 bug（`run.sh`）**

原先 `export DYLD_INSERT_LIBRARIES` 会让进程替换里的 `grep`（系统 arm64e 二进制）继承该变量，dyld 直接报 `incompatible architecture (have 'arm64', need 'arm64e')` 并把 grep 打死，报 `Abort trap: 6`。**修法：绝不 export，只在 `exec` 游戏时用 `env DYLD_INSERT_LIBRARIES="$DY" "$BIN"` 传入。**

**另外新增的探针（都保留在 `tools/cd_plugin/`）**

- 纹理排行行尾加 `t=Xs`（该聚合桶首次出现，相对启动）——用于区分启动一次性加载与流式加载。**注意它按"尺寸桶"记，64 KB / 1 MB 这类常见尺寸永远显示 `t=2s`，新增实例落在已有桶里看不出来**；要看流式时序必须改成按时间窗计数。
- `-- residency allocation classes --`：按类名统计驻留集里的 `Buffer / Texture / Heap / Tensor / IndirectCommandBuffer`。
- `-- residency textures (by shape) --`：**不依赖创建路径**，直接读驻留纹理对象的 `width/height/pixelFormat`。这是"世界贴图到底存不存在"的权威口径。
- 快照间隔 30s → **10s**（50s 被杀时不再丢报告）。

**下一步（按优先级）**

1. dump 最大的几个 buffer（96 / 32 / 8 MB）的头部，判断是否 BC 块结构（4×4 压缩）或 DDS 风格头 —— 若是，说明世界贴图就是 buffer 里的压缩块，S3 必须在 buffer 层做。
2. 若确认是 buffer，则改走"上传路径"：hook `MTLBlitCommandEncoder copyFromBuffer:...toTexture:` / `copyFromTexture:` 看数据何时从 buffer 进纹理（如果根本不进，说明是 shader 直接从 buffer 采样）。
3. 换测"流式加载时序"：把 buffer 统计改成按 1s 窗口计数，回答"进图时到底分配了什么"。

### 9.14 DMM Field JSON v3.1：社区运行时改表格式（仅 Windows 可执行，Mac 需自研）

**来源**：Nexus「QoL Suite Modules V1.0」（`QoL 01–07`，作者 空白Zzz，依赖 **Definitive Mod Manager ≥ 4.7.4**）。zip 已拆在 `/tmp/qol/`（380 KB，6 个 JSON + README）。

**它做什么**：DMM 的运行时插件在**内存里**按"表 + 行 ID + 字段"改值，**不替换任何游戏文件**。所以 Steam 完整性校验不会回滚，也不会碰 pamt/papgt 那套 CRC。

**格式（`format: 3, format_minor: 1`）**

```json
{
  "modinfo": { "title": "...", "version": "3.9", "author": "..." },
  "format": 3, "format_minor": 1,
  "targets": [{
    "file": "iteminfo.pabgb",
    "intents": [{
      "entry": "Money_Copper",     // 行名（人类可读，仅注释用）
      "key": 1,                    // 行 ID ← 真正用来定位
      "field": "max_stack_count",  // 支持点号嵌套：drop_default_data.socket_valid_count
      "op": "set",
      "new": 999999
    }]
  }]
}
```

实测：六个模块的 `op` **全部是 `set`**，没有 add/mul/replace。

**六模块实测统计（2026-11-08 解包统计）**

| 模块 | 目标表 | intents | 字段 |
| --- | --- | --- | --- |
| QoL 01 Stacks 999 | `iteminfo.pabgb` | 1471 | `max_stack_count` |
| QoL 02 Money 999999 | `iteminfo.pabgb` | 1 | `max_stack_count` |
| QoL 03 Endurance 65535 | `iteminfo.pabgb` | 120 | `max_endurance` |
| QoL 04 Sockets 5 | `iteminfo.pabgb` | 637 | `drop_default_data.socket_valid_count` |
| QoL 05 Item Cooldown 1s | `iteminfo.pabgb` | 72 | `cooltime` |
| QoL 07 Mount Summon 1s | `characterinfo.pabgb` | 88 | `call_mercenary_cool_time` |

注意两个描述与实测的偏差：mod 页写"3038 件装备"，**实际有 socket 字段的只有 637 条**；模块编号从 05 直接跳到 07（无 06）。

**平台边界（2026-11-08 补充）**：DMM 除了 Windows 版，还出 **Linux 的 AppImage / flatpak（4.8.0）**，但那并不等于"支持 macOS"。Linux 用户跑的是**Proton/Wine 里的 Windows 版游戏**，mod 还要求手动加 `WINEDLLOVERRIDES="winmm=n,b" %command%`（否则 DMM 能挂载但游戏内不生效）——注入目标始终是 **Windows PE 二进制**。

我们的 Mac 版是原生 arm64 Mach-O（`Contents/MacOS/CrimsonDesert_Steam`），既没有 Wine 也不加载 DLL，所以 DMM / 字段 mod **全部不可用**。要复刻只能自研（见下）。

**若要自研 Mac 版，前提条件已核查（2026-11-08）**

| 条件 | 结果 |
| --- | --- |
| 表类是否可定位 | ✅ 符号齐全：`pa::ItemInfo`、`pa::ItemInfoManager`、`pa::CharacterInfo`、`pa::GameMeta_ClassTemplate<...>` |
| 字段名是否在代码里 | ❌ `max_stack_count` / `max_endurance` / `cooltime` / `call_mercenary_cool_time` 全部 **0 命中** |
| 结论 | 字段名与偏移只存在于 `pabgb` 文件自带的 schema 里，DMM 那个"类型化表格解析器"就是在解这份 schema |

复刻路线：解析 `iteminfo.pabgb` schema（社区有 Field JSON v3.1 规范）→ 用 `ItemInfoManager` 单例拿行数组 → 按 `key` 定位行、按 schema 算字段偏移 → 写内存。

**风险**

- `key` 是行 ID，**跨版本会变**；换版本必须重新导出，不能硬编码。
- 写错字段/偏移会直接坏存档。作者自己警告：**Abyss 槽位总数超过 18 个可能 corrupt save**。
- 这条线与 §9.5 的"文件层 mod"是两条完全独立的路线：文件层动 pamt 会被 papgt CRC 拦死，运行时改内存完全绕开它——但也不能改变**资产内容**（贴图/模型），只能改数值表。

### 9.15 CDKit（Crimson Desert Modkit）：社区侧的格式情报与"内存插包"路线

**来源**：`github.com/Moon-yungg/CDKit-Releases`（CC BY-NC-ND 4.0；wiki 是免费文档，读它没问题，但不能分发修改版）。
**平台**：Windows 10/11 + DX12 + `cdkit.asi`（ASI loader）——**Mac 原生版用不了**，但下面三条对我们有价值。

**1. 没有游戏内控制台。** repo README 与整个 wiki 目录都查过：CDKit 是"编辑器 + 运行时"，`Command line` 那页指的是外部 `cdkit-cli`（改项目、批量任务），不是游戏内按 `~` 的控制台。想要游戏内控制台仍只有 Nexus 的 `Developer Debug Console Enabler`（`xinput1_4.dll`，Windows）。

**2. 它的运行时不是"改文件"，而是往内存里的包列表插一个包**（`How-Mods-Work`）：

- 游戏从 `meta/0.papgt` 读包列表，**每个文件以最先出现的包为准**
- CDKit 把自己的 `0.pamt`+`0.paz` 插到列表**最前面**，磁盘文件一个字节不改
- 关键事实：**2026-10-29 更新后，`meta/0.papgt` 一旦被改游戏直接拒绝启动** → 所以它只在内存里插，不落盘

这比"文件读取重定向"更省事：只 hook 一处（包列表注册），且游戏自检仍然看到原文件。Mac 侧的对应做法是定位包列表数据结构后内存插一条——我们有 pamt/papgt 的完整解析能力（§9.4），缺的只是这个挂点。

**挂载流程细节（`Building-and-Installing`，2026-11-08 抓取）**

| 环节 | 事实 |
| --- | --- |
| 加载器 | ASI loader 放在 `bin64`，文件名可以是 `winmm.dll` 或 `dinput8.dll`；没有它游戏**永远不会加载** `cdkit.asi` |
| 运行时目录 | `bin64\CDKit\`：`mods\`（一个 `.cdpkg` 或一个项目文件夹）、`loadorder.txt`（顺序 + 启用状态 + 冲突选择）、`runtime\cdkit-redirect.log` |
| 构建时机 | **在游戏窗口出现之前**，运行时先起一个**自己的加载画面窗口**（显示当前步骤/百分比/各 mod 状态，不抢键盘焦点） |
| 缓存 | 无变化时直接走缓存，约 **2 秒**、不出加载画面；改过地形/关卡后首次构建约 **1.5 分钟** |
| 重建触发 | mod 内容、加载顺序、冲突选择、**游戏自身包变化**（按文件 size + mtime 判断，跳过整个 `bin64` 目录） |
| 构建失败 | 加载画面报错并给出日志路径，提供 `Continue without mods`；**10 秒后自动无 mod 启动** |
| 生成物 | 导航、世界地图、prefab/关卡索引、gimmick 图表、动画、开始画面——都是**跨所有启用的 mod 一起生成一次** |
| 多管理器共存 | 其它 mod manager 挂的组**保持挂载**；同一文件冲突时 CDKit 的 mod 胜 |
| 历史变化 | 旧版本会把 pack group **写进游戏目录**；这条路已删除（CLI 里只剩 `cdkit-cli project build` 当导出工具） |

对 Mac 复刻最重要的两条：① **构建必须在游戏读包列表之前完成**，所以挂点要在很早的初始化阶段；② 判断"游戏包变了"只靠 **size + mtime**，不读内容——我们的实现可以直接在内存里比较 pamt 头。

**3. 数据表 schema 的规模（`Data-Tables`）**

| 事实 | 数值 / 说明 |
| --- | --- |
| `iteminfo` 表 | **6,818 行 × 115 字段** |
| 可编辑表 | 基础表 + 带 compiled schema 的 DLC 表（70 张） |
| 无 schema 的 DLC 表 | 5 张（`factionmanagement`、`managementbuffinfo`、`managementneedssynergyinfo`、`npcfriendlyinfo`、`npcnameinfo`），字段只读 |
| 字段命名约定 | 以 `_` 开头的是**游戏自己的名字**（如 `_price`、`_dialogFlowList._dialogTextList._text`）；不带下划线的是社区从数据推出来的（如 `iteminfo`、`count`） |
| 值校验 | 改完必须"整行还能按游戏的方式解码"；key 不可改；负数进无符号字段会被拒绝 |

这解释了 §9.14 里那个谜题：**字段名为什么在二进制里 0 命中**——它们来自表的 compiled schema，不在代码里。

**4. 资产格式情报（`Game-Files`）**

- 全库 **200 万+ 文件**，按包合并后呈现；导出贴图得到普通 **`.dds`**
- 贴图工具链：Texture Workshop / Converter / Upscale / Recolor Variants（说明 DDS 内部格式可读写）
- 着色器是 **`.padxil`**，能看"所属 pass/pipeline、stage、输入输出资源"，还能看**反汇编**
- 模型 `.pam/.pamlod/.pac/.pat`；动画 `.paa` + `.paa_metabin`；动作表 `.paac`；粒子 `.pae`；关卡 `.palevel`
- DLC 的纹理头缓存是**独立一份** `dlc/<tag>/meta/0.pathc`，与基础版合并使用
- "Virtual drive"（Dokany）只是编辑器侧的便利功能，与运行时无关，可忽略

**对我们 S3 的意义**：世界贴图既然能被 CDKit 以 `.dds` 读写并替换，说明它们在资产层就是标准 DDS/BC（含 BC7）。§9.13 里"进图后一个 `MTLTexture` 都看不到"的谜团，更可能在**加载路径**（buffer 化 / 内存插包后的重定向）而不是格式本身——下一步应验证"包列表内存插包"这条，而不是继续在 `MTLDevice` 上加 hook。

**角色侧补充**：社区有两类捏体工具，机制不同但都印证同一件事——**引擎没有 morph target，只能整份网格替换**。

| 工具 | 形变方式 | 额外代价 |
| --- | --- | --- |
| Ultimate Female Body Editor | 顶点形变；"bone version"改成**骨骼 scale/length**，因此不必重拟合衣服 | 普通滑块版需迁移蒙皮权重 |
| Body Slider Pro | 两份**拓扑/UV 完全一致**的网格之间逐顶点 **LERP**（滑块 = blend 两个 mesh） | 只能换模型，**内衣是独立网格不受影响** |

导出物都是"替换 `.pac` 的 mod 文件夹"，仍要靠 DMM/CDKit 这类"投递员"挂载；皮肤是普通 DDS（可换到 8K）。两者均 **Windows-only**，对我们只是佐证，无可复用代码。

### 9.16 CDMW 研究档案：papgt 是真签名、路径级投喂才是可行挂载点（2026-11-08 摘录）

**来源**：`Ratty123/CDMW-Full`（MIT）的 `docs/crimson-desert-research.md`（Reviewed 20 Oct 2026，patch-day 复测 30–31 Oct 2026，游戏 `1.0.0.3446` / Steam build `26329202`）。这是我们目前找到的**最权威、带证据等级**的第三方格式文档，以下四条直接改变我们的判断。

**1. `meta/0.papgt` 是真签名，加组这条路彻底死**

> 新 PAPGT 是 4 字节头 + **64 字节不透明尾部**；body 的任何 hash 都不匹配尾部；两个 shipped trailer 的最后一个字节都 ≤ `0x10`，**与 Ed25519 签名一致（未证实）**。

他们做过的实验：用虚拟运行时喂一个"只多一个私有组"的列表（头尾保持原样）→ 游戏日志报 `mount list corrupted` + `resource loader uninitialized`，**一个索引都没打开**。

→ 与我们 §9.5 的实测完全一致，且把"64B 标签"从"未知认证"升级为"疑似 Ed25519"。

**2. 可行的是"路径级投喂"，不是"加包"**

> DMM's runtime instead serves **individual files inside the game's package resource loader**.

实测有效性（31 Oct，玩家在游戏内）：DMM runtime 投喂 5 把新剑的 ItemInfo/StoreInfo/ItemGroupInfo/StringInfo/MultiChangeInfo/prefab 表 + 名字，**12 个数据加载阶段全部通过**；随后 CDMW runtime 又投喂了一个**重写过的 `meta/0.pathc`**（剑的纹理注册），加载同样干净。买到的剑出现在商店、装备后模型正常显示，游戏按路径请求 `.pac`/`.pac_xml`/40 张纹理——这些路径**不在任何索引里**，全部由投喂者提供。

**挂点**：包装 package worker 的 `exists` / `load` 槽位（**通过 RTTI 找到**，转发调用不变）。37,440 次 exists 查询里有 **1,010 条路径不在任何索引中**（可选法线贴图、缺失 XML）——说明 worker 会被问索引里没有的路径，**逐路径投喂能新增文件**。

**3. `meta/0.pathc` 不参与认证** ← 对我们最关键

> the **texture registry is not authenticated**.

意思是：纹理注册表可以随便重写。配合第 2 条的路径级投喂，**"替换贴图"在原理上完全可行**，不需要动 papgt、也不需要世界贴图是 `MTLTexture`（§9.13 的死结可以用另一条路绕开）。

**4. 玩法表已不是 `.pabgb`**

> 自 31 Oct 构建起，玩法表不再以 `.pabgb`/`.pabgh` 形式发布：改为 **279 组 `binarystaticinfo__` 头/体对**，其中 212 组是 name-before-key 行目录，67 组是空表标记。

→ 修正 §9.14 的表述：DMM Field JSON 里的 `"file": "iteminfo.pabgb"` 现在只是**逻辑名**，实际读的是 `binarystaticinfo` 对。换版本时要重新确认映射。

**规模参照**：2,095,396 条索引条目（其中 307k 在 `dlc_01`）、73 个索引、99 种扩展名、1,155 个 PALOC 文本容器；全量解码无失败。

**5. 另可参考的 Python 实现：CrimsonForge**

`github.com/hzeemr/CrimsonForge`（MIT，Python 3.12+，可 `python main.py` 跑源码；Windows 另有 PyInstaller 版）。流水线完整：`ChaCha20 解密 → LZ4 解压 → 解析 → 修改 → 重压 → 重加密 → 更新 PAMT/PAPGT`。

可用之处：① **`core/pa_checksum.dll` 把 `pa_checksum` 单独抽成模块**，可与我们 HStool 里的 lookup3 变体交叉验证；② `.pac/.pam/.pamlod` 的 **OBJ/FBX 往返**（含拓扑变更）是网格编辑的参考实现；③ 纯 Python，在 macOS 上比 exe 类工具更可用。

**注意它的基线较旧**：宣称 1.4M 文件、且会"更新 PAPGT"，与本页第 1 条的签名结论冲突——按文件数推算它面向更早的构建，且很可能只做**同组等长/同 CRC 的原地替换**，不是加组。**不要拿它的"patch to game"当作现在可用的证据**，运行时仍以第 2 条的路径级投喂为准。

**维护状态（2026-11-08 用户确认）**：CrimsonForge **已过期、停止维护**。只把它当**历史参考**（尤其是 `pa_checksum` 的独立实现与 OBJ 往返的思路），不要作为当前格式依据；现行格式以本页引用 CDMW 的记录为准。

**对我们的直接结论**

- §9.13 的"世界贴图在 buffer 里"不必再纠结：**换路径投喂 + 重写 pathc** 就能换贴图，前提是先实现"路径级投喂"
- Mac 侧要复刻的就是那两个槽位（`exists`/`load`），RTTI 定位法比硬编码地址抗更新
- 这条路只改**读到的内容**，不改磁盘、不碰 papgt，符合 §0 的三条硬约束

### 9.17 室内光照：不是 bug，是"用自动曝光代替室内照明"（2026-11-09/10 实测 + 源码实证）

> **后续修正与实测（2026-11-10）**：见 [AIR / ANE 与 Instruments 清理记录](docs/cd-air-ane-research-20261110.md)。
> 低档光源品质下的曝光问题不能外推所有档位；MetalFX Denoising 会联动光追及最大光源品质。
> 仅时域超分 5s 观察到 273 条 ANE 活动，仅帧生成 5s 为 0（全系统对照，尚无直接 PID 归属）。
> **xctrace 成功或失败均可能遗留用户 T 目录的 `instruments*.ktrace` 巨型临时文件**：
> 本轮四份合计 12.89 GiB，已获授权、检查无占用后精确清理；以后录完必须检查，禁止清空 T/C 根目录。

**现象**：本作**所有室内场景**偏暗/发糊/亮度"呼吸"。用户侧已确认不是个别地图。

**测量口径（新能力：曝光回读）**

引擎每帧传给 MetalFX 的曝光纹理是 `R32Float 1×1 storageMode=Private`，CPU 读不到。插件现在用 `blitCommandEncoder copyFromTexture:...toBuffer:` 把它拷进 shared buffer，**1 Hz 采样**并打日志：

```
[metalfx] 曝光纹理 fmt=55 1x1 storage=2
[metalfx] exposure readback #12 = 8.274793 tex=0x7f...
```

- 实现：`fx_capture_exposure_tex()`（在 `setExposureTexture:` 里 retain 原纹理，**即使 `CD_FX_EXPOSURE` 在替换也先记录下来**）+ `fx_readback_exposure()` + 独立线程 `expo_sample_main()`（1 Hz）
- 日志行尾带 `tex=` 指针，用于判断是否在多个曝光纹理/scaler 之间切换
- 注意：HUD 的 `Exposure` 行与回读值**不是同一口径**；HUD 每帧刷新而我们 1 Hz，表观"对不上"是因为采样时刻不同，以 `readback` 为准

**基线（`Minimum` + 窗口 1080p + 超分 50%，XML 里无 `_exposure`）**

| 场景 | 曝光回读值 |
| --- | --- |
| 主界面 | 0.0137 ~ 0.0159 |
| 进世界瞬间 | 7.4 → 0.4 → 2.7 → 8.3 |
| 室内稳态 | **≈1343 ~ 1352** |
| 室内过冲峰值 | **3186**；玩家在 HUD 上看到过 **5826** |

同一个室内场景**一秒内可在 900–6000 之间摆动**，这就是"曝光疯了"的来源。

**结论：`_exposure` 不参与这条链**

- `EngineOptionVideo` 接受 `<OptionFloat Name="_exposure" _value="0.0"/>`（引擎回写时保留并规范化为 `0.000000`）
- 但写成 `1.0` 后引擎**把该行删掉了** → 说明 `1.0` 就是模板默认值，写法正确与否不能用"是否保留"判断
- 该字段走 `gv_image_userExposure`（图像校准链），与 MetalFX 曝光纹理 / `_exposure0.x` 不是同一条链

**RenoDX 源码实证（`OopyDoopy/renodx` 分支 `crimsondesert`）**

作者 Forge/Jon 把关键 shader 反编译后连分析文档一起开源，以下均为仓库内原文：

1. **`lighting/RenderDiffuseTiled_analysis.txt`**：延迟 tiled 光照主 pass 只合成 `IBL（天空探针）+ 方向光 BRDF + 大气散射 + 焦散`，**没有局部光，也没有局部光的反弹**。
2. **`local-direct-lighting/IntegrateManyLightsUpsample_*.hlsl`**：局部光是独立 pass，`[numthreads(16,16,1)]` + `g_tiledManyLightsMasks` tile 位掩码；每 tile 只有 4 个光索引槽（`g_tileIndex.xyzw`），**每像素每次只积分一盏**，且是降分辨率后上采样。
3. **`rt/pipeline-notes.txt` ISSUES #11（亮度钳制不一致）**：

   | 来源 | 钳制 |
   | --- | --- |
   | surfel 反弹（间接） | `exposure × 512` |
   | 环境光 | `exposure × 2048` |
   | 直接光 | `exposure × 4096` |

   作者原话：*"bright surfel bounces are suppressed **8x more aggressively** than direct hits, potentially **under-representing bounce light from bright emitters**."* —— 室内烛火/火盆/提灯恰好全属"bright emitters"，**反弹被压 8 倍**。
4. **`rt/pipeline-notes.txt` ISSUES #6/#8**：surfel 只覆盖 clipmap **level 0–5**（SDF 终止点只到 0–3），**每 voxel 只取 4 个 surfel**；作者点名 *"dense interiors"* 会欠采样；远处间接光基本为零，回退 `g_environmentColor` cubemap。
5. **`rt/pipeline-notes.txt` ISSUES #2/#3（作者标 CRITICAL）**：VoxelGI 双边重建（`BilateralReconstructDiffuseGITiled`）的结果**直接加进 `g_textureResultUAV`，完全不过 DLSS-RR 降噪**，且抖动范围 **±16 像素**、只有 4 个邻域采样 → *"This is the primary source of **indoor**/window shimmer and motion noise."*
6. **`postprocessing/AdaptExposure_*.hlsl`**：室内外判定靠 **`g_skyVisibilityVoxelsTexturesLikeUav`（天空可见度 3D 体素）**，目标亮度取 256-bin 直方图均值，再被 `_ae_min_lum` / `_ae_max_lum`（= `_exposureLowPercent` / `_exposureHighPercent`）夹住。作者注释承认原版 *"the raw histogram mean **jitters per frame temporally**"*，他加了对数域低通才压住。
7. **`grading/tonemap.hlsli`**：`_exposure0.x` = AdaptExposure 写出的最终曝光标量（**我们回读到的 1348 就是它**）；`_userImageAdjust.z` = 用户侧 `ColorGradeExposure`，叠在 AE 之上。

一句话：**室内没有足够的局部光与反弹，只能靠一个增益标量把画面乘上 1300 多倍**，噪点随之放大。这是渲染管线的架构选择，不是可热修的 bug。

**官方与社区侧证据**

- 官方 Patch 2.01.00：`[Mac] Fixed an issue where indoor areas appeared too dark on M5 devices due to a lighting-rendering error`——只点名 M5
- 我们扫过 2.04.08 主二进制：**ASCII/UTF-16 均无 `Apple M5` 字符串**，`default.metallib` 无 `M5`；`meta/0.pathc` 里 12 处 `M5` 全是二进制索引随机字节 → **不存在按机型名的 M5 分支**，更可能是按 Metal 能力（`supportsFamily:`）或通用渲染修复
- 官方 Known Issues（2026/09 修订，10 项）**不含室内光照**
- 官方 1.06 上线 **Night Tone Mode**（"整体色调变淡，较暗的阴影部分也会稍微变亮"）→ 官方给的是提亮开关，不是修光照
- NGA 多人（含 4070 Ti Super 全极高）"室内完完全全什么都看不见"；NeoGAF 多人开满光照 + RR 仍"indoor lighting breaks all the time / constant flickering"

**未验证的新线索：`_photoSensitiveMode`**

主二进制里有 `_photoSensitiveMode`（在 `EngineOptionVideo` 同组，紧邻 `_enableDepthOfField` / `_chromaticAberration`）与 shader 全局 `gv_scene_isPhotoSensitiveMode`。社区反馈"光敏性保护"会**关闭或削弱某些光源**，是室内变暗的常见元凶之一。默认值未知（不在我们的 XML 里），下一步优先测：

```xml
<OptionBool Name="_photoSensitiveMode" _value="False"/>
```

**目前的可执行方案（按性价比）**

1. `_photoSensitiveMode=False`（未测）
2. `_enableNightColorToneAdjustment=True`（官方提亮开关，未测）
3. 开 RT + 光线重建：让间接光走 surfel/ReSTIR，避开未降噪的 VoxelGI 双边路径
4. `CD_FX_EXPOSURE=<常量>`：把 1348 的增益钉死，消除 900–6000 的摆动（代码已就绪，未做 A/B）

**本轮工具改动**

- `tools/cd_plugin/cd_plugin.m`：驻留集 `RSS_CAP 4096 → 16384` + 空集不建条目 + 报告去掉 `bytes(added)` 改 `adds/live/now`；新增曝光回读与 1 Hz 采样线程（§9.13 的 Tensor 结论也来自本轮）
- `tools/cd_plugin/run.sh`：新增 `-h/--help/-help`；`CD_HUD_LOG=1` 打开 Metal HUD 指标日志（`MTL_HUD_ENABLED` + `MTL_HUD_LOG_ENABLED` + `MTL_HUD_LOG_METRICS_ENABLED`）
- **注意**：HUD 的 os_log 输出会把指标值打成 `<private>`，且本机 `log config` **不支持 `private_data` 模式**（可用 mode 只有 `level/persist/stream/signpost-*/oversize-enabled`）→ 拿 HUD 数据这条路在本机走不通，用我们的回读

### 9.18 后续性能研究任务与判断边界（2026-11-10，上下文交接）

**新问题：普通MetalFX设置重启变None**。用户报告Minimum/Low及Steam原生启动均复现；
手补`_upscaleModeSelect`失败。一次UI应用67%→正常退出→重启菜单关闭时文件SHA仍相同，
不是该时刻磁盘比例被删。只读旧备份发现旧为Windowed/1920×1080且无1600×900 cap，
当前省略displayType、viewport节点无选中值且新增cap=1600X900；方法字段旧新都省略、
XML版本相同。旧备份实际11月8日晚/9日凌晨，不可当成已确认“昨晚正常”快照。
差异只是线索，不定因；下一步候选窗口/视口与cap单变量实验尚未获确认/执行，勿整份
恢复旧Custom配置（含RT开启）。见`docs/cd-metalfx-settings-persistence-20261110.md`。

**上述现象后续修正**：窗口模式亦复现；最新用户确认启动主菜单读档前方法仍MetalFX，
但`upscale resolution=OFF`，因此重点追`_upscaleResolution`读取/校验/应用，不再用
“方法None联动Off”当已证实原因。静态字段引用已找到，但未定位实际写Off分支；残留
最近符号名不等于真实函数名。SaveSlot100日志是读档而非退出或设置保存。

**比例启动回退定点调试已授权、待下次启动**：静态确认67%=2/Off=0；比例getter
`0x10392216c`在选择字符串空/枚举表空/不匹配时回0，但尚未看到实际启动分支。
`CD_UPSCALE_DEBUG=1 tools/cd_plugin/run.sh`使用版本SHA保护的LLDB断点，只读寄存器/
推断字符串和调用栈，自动继续，2000事件后禁用；有短暂停顿，不改设置/存档。
已dry-run验证6个模块file地址绑定，未启动游戏调试。输出`upscale-startup-*.jsonl`；
详细布局与证据见`docs/cd-metalfx-settings-persistence-20261110.md`，不要把共享select
静态字节或反射copy入口误当每对象持久选中值/XML解析入口。

**首次实际断点PID29063**：`upscale-startup-20261110-181806-244812.jsonl`中反射相关
对象出现67%，紧接活动getter从另一对象读Off并正常返回0；7次getter无任何fallback_off
命中、无probe_error。因此本次不是百分号/枚举匹配失败，重点追用户配置对象到活动对象
的传递/默认覆盖；尚未抓到具体写入点，不能把不同对象的相邻事件冒称同地址67%→Off。
下一步候选当前会话UI应用67%，比同一getter的对象与返回2，不要求重复改文件。

**Upscale Resolution启动变Off：最新定点证据与候选修复（2026-11-10）**

- 用户确认各档重启都会Off，不限Quality。枚举/配置字符串：Off=0/`Off`、
  Native AA=1/`AA`、Quality=2/`67%`、Balanced=3/`59%`、Performance=4/`50%`、
  Ultra Performance=5/`33%`。
- PID30508（`upscale-startup-20261110-191126-140167.jsonl`）证明67%已解析，
  来源`+0xc9=1`，两次合并均成功；活动EngineOption`0x77056a8000`从50%变67%，
  随后同一比例子对象`+0x2e0`被getter读成Off。**不是+c9门控跳过或合并丢值。**
- PID30659单次硬件写监视（`upscale-startup-20261110-191646-785745.jsonl`）在
  最终合并67%后安装，捕获实际67%→Off，再立即停用，排除临时对象释放/地址复用噪声。
  真实store是`0x103921ccc: str x8,[x19,#0x70]`，写后PC`0x103921cd0`；
  栈`0x103921cd0 <- 0x103998414 <- 0x1039f5624 <- 0x1039f5090 <- 0x1039f2330`。
  地址只适用SHA256 `f3071a2767c820c57034e7cca0417bfccdad0407306685d6f556c975ef53bce3`。
- `0x103998074`是尺寸相关后处理：读取`+0x1f0`尺寸枚举，与`+0x160/+0x164`
  宽高比较并按尺寸比重新选比例，`0x103998410`调用setter覆盖保存值。
  本次没有采集宽高/比值寄存器，**具体为何计算成Off、cap是否唯一原因尚未证明**。
- 当前配置存在隐藏`_maximumRenderTargetSizeOrNone=1600X900`，模板默认`None`。
  它是渲染目标尺寸限制，不是窗口/屏幕分辨率；会进入上述尺寸处理。
  不要全局禁用Off setter，否则用户主动关闭也可能失效。
- PID30659正常退出后比例节点被游戏删除。已备份原配置到
  `build/cd-metalfx-settings-research-20261110/before-cap-none-1924.xml`，随后仅将
  `~/Library/Application Support/Pearl Abyss/CD/save/user_engine_option_save.xml`里的
  cap改为`None`，补回用户最后确认的Quality=`67%`；其它设置不变，没有二进制修复。
  **候选配置修复已落地，但尚未重启验证，不能宣称已解决。**
- 观察器`tools/cd_plugin/debug_upscale_startup.py`最终合并确认67%后装一个8B watch、
  关闭普通断点，首写后停用；旧构造期轮换watch默认关闭（仅`CD_UPSCALE_WATCH=1`开启）。
- 用户要求此后本项交接只记录本AGENTS.md，不再另写其它文档。

**为何重算成Off：固定比例匹配失败回0（2026-11-10，后续核查）**

- 已还原`0x103998074..0x103998424`及辅助分类器`0x103998428..0x1039984d0`：
  cap非None且输出宽、高均大于cap时，MetalFX路径使用`cap宽/输出宽`与
  `cap高/输出高`重新选比例，**不先判断用户保存的67%是否已低于上限**。
  匹配不是最近档位：float32误差容限只有`0x34000000 = 2^-23 ≈1.19209e-7`。
  只认1.0→0、2/3→2、16/27→3、1/2→4、1/3→5（常量按float32），
  **其它比例也返回0（Off），不是保留原值，也不是返回失败**。
  内联宽度分类失败在`0x103998314`设w20=0；辅助分类失败在`0x1039984ac`返回0；
  最终`0x103998394`查枚举字符串，`0x103998410`调用setter。
- 新增显式`CD_UPSCALE_NUMERIC=1`配合`CD_UPSCALE_DEBUG=1`，只观察启动后尺寸处理的
  第一个Quality对象；记录真实宽高、cap、方法、cap枚举、比例寄存器、最终选择并自动
  继续，函数返回后停用断点（最多96条）。不改内存/配置、不调用inferior表达式。
- PID31119：`upscale-startup-20261110-194006-790826.jsonl`实测该路径输入
  **1920×1080、MetalFX、None、67%**，cap getter返回0，函数直接返回且仍为67%，
  没有进入比例重算/setter。这是候选修复的**启动尺寸处理阶段验证**，尚无用户主菜单
  确认或第二次正常退出重启验证，不扩称永久修复。
- 在这个实测输出尺寸下，旧cap1600×900给出`1600/1920 = 900/1080 = 5/6 ≈83.333%`，
  不匹配上述任何档位，结果0/Off；与最近非Off常量2/3相差约0.1667，**不是浮点精度
  或百分号解析问题**。按反汇编常量做float32算术复核，标准比例2/3、16/27、1/2、1/3
  分别正确返回2/3/4/5，5/6返回0。
  **数值口径**：1920×1080是本次None会话实际读数；5/6是旧cap代入该尺寸的还原计算，
  不是声称旧PID30659曾直接采到这两个比值寄存器。旧会话的67%→Off真实store/栈
  已由硬件watch证明，二者证据要分清。
- 本轮未把cap改回1600×900，未改变当前None+67%配置，未停止游戏，未写其它交接文档。

**run.sh启动前自动修复已接入（2026-11-10，用户要求）**

- **用户认可的超分修复方案（2026-11-11）**：启动前自动将隐藏尺寸上限
  `_maximumRenderTargetSizeOrNone`改为`None`，避免尺寸后处理把已保存的超分档位
  重算成Off。保留用户选择的Quality/Balanced/Performance等档位及主动Off；不锁定
  比例、不修改游戏二进制。用户明确认可这一做法；此认可不代替尚未记录的完整重启验收。

- `tools/cd_plugin/run.sh`默认开启`CD_UPSCALE_CAP_FIX=1`，在已有游戏实例检查之后、
  正常/LLDB两种启动路径之前调用`fix_upscale_cap.py`，只将现有隐藏cap的`_select`
  改为`None`；**保留所有超分选择，包括用户主动Off，不补写已缺失的比例项**。
  已经None或没有显式cap时不写文件；第一次无配置时不创建配置。
- 实际改动前将原XML备份到`~/Library/Logs/cd-plugin/upscale-cap-before-*.xml`
  （权限0600），仅替换目标属性字节，不重排XML、不动其它字段/注释/换行。
  原子替换并保留文件权限；检测并发改动、无效/重复XML、符号链接等异常则拒绝覆盖，
  启动器退出6并明确报错。备份失败同样不得继续写原配置。
- `CD_UPSCALE_CAP_FIX=0 tools/cd_plugin/run.sh`可关闭未来自动修改，**不自动恢复之前cap**；
  要恢复旧cap用对应备份/单项改回。此修复只作用于本启动脚本，不接管Steam原生启动。
- `python3 tools/cd_plugin/test_fix_upscale_cap.py`：19项离线测试全部通过，含全部档位及
  缺失比例保留、字节级不变、BOM/引号/注释、备份与权限、幂等、原子失败/并发改动、
  正常/LLDB启动分支、关闭开关、运行中拒绝及错误阻止启动。启动分支使用stub，未启动游戏。
  `bash -n tools/cd_plugin/run.sh`、Python语法检查及`run.sh --help`通过。
  本轮没有重新启动/终止游戏、没有操作真实配置文件，也未改fast-math部署。

**Jitter Sequence Len无法修改：用户观察与HUD写入点核查（2026-11-10）**

- 用户观察Ultra Performance时该值锁定72、修改无效；**不得否定这一观察**，但要区分
  画面采样序列与HUD显示值。此前按`ceil(8×scale²)`解释8/18/32/72只是常用规则，
  尚未证明PA引擎实际生成函数就是该公式，不能据此直接宣称游戏存在可写length字段。
- 已找到用户所述英文标签：系统`libMTLHud.dylib`的
  `com.apple.hud-label.metalfx.jitter.seqlen` / `Jitter Sequence Len`。
  该行在HUD镜像偏移`0xbbd8..0xbc08`通过
  `addMetric:name:unit:nameColor:valueColor:visualType:options:`注册，**不是带didChange
  的textbox/slider feature**。此项没有将输入值写回游戏序列的回调。
- 实际显示回写：`HUDMFXEncodeToCommandBuffer`（HUD+`0xb048`）收集应用传入的jitter
  offset，比较首对坐标再次出现的周期；HUD+`0xb220`写检测周期到HUD+`0x6f3e8`，
  HUD+`0xb30c`调用`updateIntegerMetric:value:`刷新该指标。这是观察值，不是长度setter。
  不应通过屏蔽统计写入或伪造数字冒称修复了游戏采样序列。
- 独立Python宿主只加载本机HUD（未启动/附加游戏），输入8/18/32/72周期，HUD分别
  测出8/18/32/72；只在**该可丢弃宿主**将HUD检测值改32，继续输入72周期后又测回72。
  证明“数字改了又回72”可以由HUD观测刷新产生，**不证明游戏自身不存在强制重算**。
  证据`build/cd-jitter-research-20261110/hud-jitter-replay.json`及目标disassembly；
  HUD __text SHA256 `474e1fd88a5dd444f519f87df3fac5107533480e2b2ffc6ce24eb2c295b04cdc`，
  上述HUD地址均为本机镜像偏移，不适用其它OS版本。
- 已核对SDK `MTLFXTemporalScaler.h`：公开的是逐帧`jitterOffsetX/Y`，无sequence-length
  setter。需要真正自定义长度时必须追游戏的投影抖动生成并与MetalFX输入同步，不能
  只替换scaler offset（会与已经渲染的投影不一致）。目前**未实现真实长度覆盖/修复**。
- 游戏静态setter调用入口已找到：`setJitterOffsetX:`stub=`0x1053849a0`，Y=`0x1053849c0`；
  X调用点`0x103e7a18c/0x103e7a2d4/0x103e7a328/0x103e7a37c/0x103e7aec4/0x103e7afe0`，
  对应Y分别+0x10。首组读取`[x21+0x40]`参数块的float `+0x8c/+0x90`，
  **尚未定位该参数块上游的投影jitter生成/长度写入函数**。地址受上述游戏SHA保护。
- 本轮未启动或停止游戏、未修改系统HUD文件或游戏、未改变现有插件/配置；只记录本AGENTS。

**Jitter后续关键修正：72后切任何比例仍72，HUD容量死锁已复现并修复（2026-11-10）**

- **归属明确（2026-11-11，用户要求记入）**：已复现的64项历史窗口／72周期锁死缺陷
  位于**系统Metal Performance HUD的`libMTLHud.dylib`，不是游戏代码**。当前插件只
  修正HUD周期测量和显示，不改变游戏真实jitter序列，不修改系统文件。真实游戏切档
  尚未复测，不能据此排除游戏另有序列未更新问题；不要再将此HUD缺陷称作游戏已证实bug。

- 用户补充的准确现象是**进入Ultra Performance后，切回其它比例仍显示72**，不是想在
  HUD直接输入自定义数字。此前只测试单个固定周期／手改显示统计，覆盖不足。
- 独立宿主回放Halton周期`8→18→32→72→8→18→32`，原HUD后3项全显示72。
  原因明确：`HUDMFXEncodeToCommandBuffer`历史数上限64（HUD+`0xb254..0xb268`），
  但首坐标重复计数可测出72；测出后HUD+`0xb0e8/0xb0ec`判断`history_count < period`
  就跳到`0xb238`，不再验证旧周期是否有效。64永远达不到72，检测状态锁死。
  这能在**没有游戏**的宿主完整复现用户的模式切换现象；不排除游戏另有独立序列问题。
- 已修复HUD测量，不修改游戏jitter：`hud_jitter_fix.h`在
  `MTLHUDService -updateIntegerMetric:value:`只拦截`metalfx.jitter.seqlen`指标，读取
  HUD已采集的原始offset及乘数，用`hud_jitter_period.h`的512项窗口测周期（最大256，
  至少两轮坐标匹配）；未知/重采集记0，不继续显示无证据的旧周期。
  **不是按分辨率硬编码8/18/32/72，也不修改HUD原始周期字段或相机/scaler坐标**；
  其它metric调用原样转发。多scaler仍属于HUD原有全局混合口径，不宣称逐scaler归属。
- 私有布局先核对上述HUD __text SHA及__DATA范围，方法ABI运行时确认
  `v28@0:8@16i24`；不支持的OS/ABI留日志并原样放行。安装在延迟scanner，不在ctor
  枚举全进程类，不修改系统文件/代码页，无新框架依赖。
- `run.sh`默认导出`CD_HUD_JITTER_FIX=1`，`=0`恢复系统原始统计；插件单独注入时需
  显式1才启用。与完整资源探针独立，不开启曝光回读。校正/降级均有日志。
- `test_hud_jitter_fix.py --plugin <test dylib> --out ...`用两个独立宿主做开/关对照：
  `8/18/32/72/8/18/32/72/18/200/8/33`共12段，关时进72后全卡72，开时全测正确，
  同时断言传入/返回的jitter坐标逐值不变、其它指标转发123不变。
  原始结果`build/cd-jitter-research-20261110/fix-replay.json`；AppKit+Metal4冒烟宿主
  （DYLD启动注入）通过，日志`texprobe-38064.log`确认修复安装。比例cap的19测试仍全过。
- 生产dylib已签名校验并原子替换，SHA
  `b178373f558d68f2346ea60a5f1d57cacce09de75cb8a1ed8b068b481c4b7322`；旧版备份
  `build/cd-jitter-research-20261110/cd_plugin-before-jitter-fix.dylib`。
  `build.sh`仅显式`CD_HUD_JITTER_TEST=1`才导出测试安装函数，生产未含该测试入口。
  **尚未在真实游戏复测切档，未自动启动/结束游戏**；下次run.sh启动后测试
  Native AA→Ultra Performance→Native AA，待约两轮采样确认72能回8。
  fast-math包、游戏配置/存档与系统HUD均未改；记录只更新本AGENTS。

以下是待办与证据边界，**不是已完成的性能优化或默认配置变更授权**。

**fast-math阶段已按用户要求收口（2026-11-10）。**

**旧包清理（2026-11-11，用户明确授权）**：已删除
`build/cd-fastmath-merged971-20261110`、`cd-fastmath-count-fix-default-pack-20261110`，
以及`cd-file-fastmath-20261110/{old-pack,corrupt-pack}`和
`cd-fastmath-runtime-smoke/{corrupt,miss,metal_reject}`测试包目录，合计约29.77MiB。
当前全阶段包manifest SHA核对未变；13.27GiB的`cd-all-air-rebuild-20261110`、小批AIR
实验数据、测试工具、报告及日志保留供FP16研究使用。**下文“旧971包保留”仅为历史记录，
现在不能再作为可用回退路径**；`CD_FORCE_FAST_MATH=0`回原游戏库的方式不变。
默认启用`build/cd-fastmath-all-stages-20261110/`，manifest共10,261项；全量IR比对确认
其中10,260项文本确有变化、1项`default.metallib`无变化。包含compute/vertex/fragment/
object/mesh及多模块，**不宣称覆盖全部运行时shader或所有图形PSO已验证**。
PID21217用户实测主菜单、读档、画面正常，缓存热后流畅；日志至少50,000次库加载替换、
无fallback记录，未做受控FPS A/B。用户接受精度降低，不要求全面正确性验证；它不等于
已验证模拟/存档安全。失败回退只覆盖加载阶段，后续PSO失败或画面/模拟异常不保证自动恢复。
`CD_FORCE_FAST_MATH=0`重启回原库；旧971包保留，`CD_FAST_MATH_DIR`可指定回退。
当前包/默认配置不因收口修改，也不为排除零变化库重打包。最终入口见
`docs/cd-fastmath-closeout-20261110.md`；历史过程见`docs/cd-all-shader-fastmath-20261110.md`。

**剩余shader入口只读研究（2026-11-10）**：旧完整探针两次实测各`source=3/file=3`，
无调用者、源码、路径，轻量模式不统计，不能断言来自游戏还是系统。包内唯一独立
`default.metallib`原SHA已纳入10261 manifest，但file是否转data未知；Metal4 library
descriptor、source异步、URL等还未覆盖。237条无独立MTLB均type=2，146种不同字节内容，
237条末尾均为N+1个8字节递增值，尚不能确认字段含义与运行时作用。勿盲改；详细证据及
下一步只读取证方案见`docs/cd-shader-runtime-gaps-20261110.md`。

**源码/file来源定向取证（已在PID24573实测，默认关闭）**：`CD_SHADER_TRACE=1 tools/cd_plugin/run.sh`；
独立于完整探针，默认关闭，只记源码SHA/长度、部分编译选项、file/URL、caller栈与结果，
不保存源码、不修改源码选项或路径。Metal4和异步hook、回调、fast-math共存已在独立宿主通过，
已在游戏实测；scanner有50ms起始空窗，未出现事件不等于未调用。绝对路径/URL可能含隐私。
实现与测试边界详见`docs/cd-shader-runtime-gaps-20261110.md` §5。

**PID24573定向结果与file入口试验**：3次source均为Metal HUD，3次file中1次为游戏
`default.metallib`、2次为MPS，7次URL为MetalFX；仅限当前会话/扫描窗口。游戏默认库22个
模块的control与fast IR全部逐字节相同，唯一被计作改写的指令原本就是`fast`；两种重链库
SHA相同。虽然限定file替换与回退的独立宿主实验通过，**未部署替换**，避免为无新增
fast标志的重链引入风险；后续全量复核确认10261项中仅此1项无文本变化。
见`docs/cd-shader-runtime-gaps-20261110.md` §§6–7。

**全量计数复核（2026-11-10）**：逐模块control/fast IR比对并核对原checkpoint SHA：
当前10261项中10260项文本变化、仅default.metallib 1项完全一致；343个包外库也一致，
另1个AIR2.5失败项未有成对结果。修正后续batch计数，已有fast不再计改写，完整fast总数
独立核验；单元与多进程续跑测试通过。现有包和默认值未变；建议未来新包排除这1项，
但当前游戏以file加载它、不走data替换，不能声称移除能提速。详见`docs/cd-fastmath-full-audit-20261110.md`。

**鼠标保护符号修复（2026-11-10）**：PID21217日志的warp/assoc/hide均为空，根因是本机
CoreGraphics将三条公开符号以`N_INDR`指向SkyLight，而旧解析器只认`N_SECT`，不是已证实的
独占全屏原因。已按本机符号表跟随别名、加线程安全初始化、失败时不再虚报成功；生产dylib
已原子替换，正在运行的PID仍加载旧版，重启后才生效。独立宿主开关与fast-math冒烟通过；
真实游戏失焦恢复未复测，详见`docs/cd-mouse-guard-alias-fix-20261110.md`。

**P0：定位开启光追后的帧率暴跌，不能再简单归因于“缺少 DLSS 光线重建”。**

- 区分两条路径：原生 Mac《赤血沙漠》直接使用 MetalFX；用户报告 D3DMetal 下《2077》启用 DLSS 光线重建会映射到 MetalFX 降噪。后者是用户提供的运行情况，本轮未独立验证映射；功能对应也不等于执行 NVIDIA 的 DLSS 模型，不能假定画质/速度相同。
- 在已存在对应重建路径的前提下，查实际 GPU 耗时：AS 构建/refit、射线遍历/命中着色、光照、降噪、超分、帧生成及同步。无数据前不得直接判成算力不足、带宽不足或游戏实现错误。
- 做同场景受控 A/B：固定版本、内部渲染尺寸、光源品质、fast-math 状态、缓存预热；分离帧生成后的显示 FPS 与基础渲染 FPS。分别切光追、太阳/月亮阴影、MetalFX Denoising，并记录实际设置联动；尤其不能把“降噪联动 RT + 最高光源品质”当成单一变量实验。
- 先确认是 CPU 编码/编译还是 GPU 瓶颈；HUD encoding=100% 不是 GPU ALU 利用率。需要 GPU trace 时先加载对应 capture/debug skill；Instruments 临时文件按§9.17纪律处理。

**P1：关闭光追、允许精度下降的低精度提速研究。**

**FP16阶段已开始（2026-11-11，用户授权下一步）**：先完成普通half FMA与float基线
测试，未改游戏shader/默认包。新增`tools/cd_plugin/fp16_fma_bench.m`复用
`fp32_fma_bench.m`，仅将算术累加器/操作数改half，输入输出仍float32，不更改资源ABI。
half输入a=0.9990234375、b=0.000244140625，避免旧float输入在half下a直接舍入成1；
CPU参考逐次fmaf后舍入binary16，24组首/中/末线程抽样全PASS。Metal SDK接口已核对。
本轮FP16最佳7次均值10.1796 TFLOPS，最高单样本10.3505；随后FP32基线最佳7次均值
5.1600 TFLOPS、最高单样本5.2158，24组全PASS。约1.97倍是各自最佳配置的纯FMA吞吐比，
**不是同配置严格交错A/B，不是游戏FPS收益**；本轮未测实时频率/最终ISA，未用矩阵/ANE。
证据`build/cd-fp16-fma-20261111/results.txt`、`fp32-results.txt`。
下一步研究AIR内选择性half算术，保持资源布局、位置/深度/索引/地址与模拟计算不盲降；
不得直接全局float→half文本替换，现有fast-math包及回退保持不变。尚未生成/部署FP16游戏包。

**选择性FP16 mip试验（2026-11-11）**：`try_fp16_mips.py`只接受已检查的
`GenerateMips_1AlignedCS`模块及精确16条算术布局，保持纹理读写、线程索引、资源ABI不变。
首版16条加乘全降half（`build/cd-fp16-mips-20261111`）编译/PSO/dispatch成功，
但随机正负输入超0.2%×max(1,abs(reference))容差27项，消减/极大值出现256项非有限值，
明确拒绝部署。第二版默认`final-scale`保留12条FP32求和，只将4条末尾×0.25改为half；
求和值不在[-65504,65504]时select原FP32结果。编译/PSO/dispatch通过，7组输入
（constant/ramp/random/cancellation/signed_zero/small_large/nan_inf）测试退出0；
随机输入最大绝对差0.245483398（输入量级约1024），未出现新增非有限值，
消减/极值用例与control输出一致，NaN/Inf仅诊断不作有限值正确性断言。
证据`build/cd-fp16-mips-selective-20261111/dispatch-results.txt`。
`test_fp16_dispatch.m`复用原dispatch宿主，仅FP16编译模式允许0.2%容差并将极值列为诊断；
原fast-math宿主的默认判据不变。**未测GPU耗时、未检查最终ISA保留half、未证明提速，
范围检查/类型转换可能抵消收益；该版本只是局部改写与输出验证成功，尚未部署游戏。**
13.27GiB的`cd-all-air-rebuild-20261110`是游戏shader派生的离线重建目录，不是纯原始提取包；
含解码IR、control/fast产物及验证/续跑数据，不是运行必需文件，目前按用户要求保留。

**第二版边界完善（2026-11-11）**：默认final-scale再限制
`2^-12 <= abs(FP32 sum) <= 65504`才选择half结果，确保×1/4后至少为half正规数；
极小数、超范围、NaN/Inf选择原FP32输出。这里是select结果保护，**不是保证未选中的
half中间运算不产生Inf**。12条求和仍FP32，4条末尾乘法half，资源/索引指令未改。
输入IR增加完整SHA保护，拒绝只凭相似指令布局匹配；编译后重新解码AIR确认4条half算术
仍存在（不是最终GPU ISA证明）。产物`build/cd-fp16-mips-v2-hardened-20261111`。
新增FP16上下界相邻值、tiny_finite及HDR回退四组测试，共11组GPU dispatch退出0；
tiny/HDR回退与control逐字节相同，上下界新用例按0.05%相对误差检查，原随机用例
仍按0.2%×max(1,abs(reference))判据。负向测试拒绝改过入口/缩放常量的IR，
资源/地址指令不变检查通过。现阶段没有GPU耗时/最终ISA或游戏部署验收，
不能因数值测试通过宣称加速；FP16转换与范围选择可能比原×0.25更慢。

**单mip FP16部署（2026-11-11，用户授权部署游戏）**：已创建

> **后续撤除（2026-11-11，用户明确要求删除旧单mip FP16包）**：已删除
> `build/cd-fastmath-fp16-mips-20261111`，仅移除其10260个符号链接和单库覆盖等文件，
> 原全阶段fast-math包manifest SHA未变，5个Bloom候选包及mip实验源码/结果保留。
> `run.sh`已移除`CD_FP16_MIPS`自动选择逻辑与帮助项，默认恢复纯fast-math；显式
> `CD_FAST_MATH_DIR`仍优先。启动器22测试通过。本节下面的部署状态均为历史记录。

`build/cd-fastmath-fp16-mips-20261111`组合包，沿用全阶段包的10261项manifest，仅替换
原SHA `0035c3875f7bcbd05c0b28d934b86e9fd9beb8157e0cff6b85411e0fbb2bc85b`
对应的`GenerateMips_1AlignedCS`为上述hardened版；其余10260个库以相对符号链接引用
`cd-fastmath-all-stages-20261110`，**必须保留原全阶段包，勿当重复包删除**。原包内容未改，
组合包身份/替换SHA见`deployment.json`。样本原为运行时捕获，不据名称宣称已验证游戏
独占归属；对应原SHA实际在当前manifest中存在。
`run.sh`在fast-math开启且未显式指定`CD_FAST_MATH_DIR`时默认选择组合包；
`CD_FP16_MIPS=0`重启恢复纯fast-math，`CD_FORCE_FAST_MATH=0`关闭两者；
显式自定义`CD_FAST_MATH_DIR`优先，不擅自覆盖，并打印提示。
未改插件二进制；加载期沿用原有大小/SHA校验与失败回原库机制，后续PSO/画面异常
不保证自动回退。部署实际文件再次通过11组GPU dispatch，原pure-fast与control比对正常；
启动器新增默认覆盖/关闭/自定义优先3测试，共22测试通过。
**部署已准备好供下次run.sh启动；尚未启动游戏、未验证运行时命中/读档/画面或性能。**

**高优先级FP16候选制作（2026-11-11，用户要求制作，未授权本批部署）**：新增
`make_fp16_color_candidates.py`，支持`--jobs N`多进程、`--resume`及校验检查点。
检查本地7个Bloom提取、10个ApplyToneMappingCS变体；只追踪纹理写入float4的
insertelement颜色链，选择被该颜色链独占使用的末尾scalar fmul；若颜色向量还流向
其它操作则拒绝。坐标/深度/地址/资源布局、求和、曝光和亮度权重都不改。
本批成功5库：1个BloomExtractCS、4个BloomAndLumaExtractCS，每库3条，共15条half乘法；
其余12库因输出结构/使用关系不符合规则而跳过，**不是编译12库失败，也没有完成全部
Bloom/模糊/调色降精度**。原Blur/上采样部分已带half存储，不因名字盲改。
候选保留FP32参考乘法与fallback：half结果相对FP32误差<=0.2%、参考绝对值在
[2^-14,65504]才选half，否则选FP32；未知/极值回退。这是正确性优先试验，
**同时保留原计算与检查，很可能抵消提速，未宣称性能优化完成**。
产物`build/cd-fp16-color-candidates-v2-20261111/candidate-pack`（仅5条manifest，
不是完整10261组合包，不要直接替换当前生产全量包）；5库编译、加载及compute PSO创建
全部通过，重解码各确认3条half乘法，包SHA/大小校验通过；6个选择器正负单元测试通过。
尚未做这些完整Bloom shader的GPU dispatch输出/画面/耗时验证或游戏命中，**未部署**，
现有单mip FP16组合包和run.sh默认保持不变。结果含每个拒绝原因的report.json。

**5库Bloom覆盖已按用户要求接入启动（2026-11-11）**：用户要求高优化启动指令显式
带鼠标/键盘保护及5个Bloom FP16，已创建`build/cd-fastmath-fp16-bloom-20261111`，
10261映射中仅5个Bloom库覆盖，其余10256个相对符号链接引用原全阶段fast-math包，
因此**原全阶段包仍必须保留**。校验5库SHA/大小及全部链接，compute PSO复测通过；
原包未改、旧单mip包未恢复，不含mip FP16。组合包身份见deployment.json。
`CD_FP16_BLOOM=1`显式启用（默认0保留纯fast-math）；必须同时fast-math开启，
若显式指定自定义`CD_FAST_MATH_DIR`则报错退出5，避免静默忽略或覆盖用户包。
`=0`重启回纯fast-math。加载失败沿用现有校验/回原库机制，PSO或画面异常不保证自动回退。
鼠标/键盘保护原本默认开，推荐指令显式写`CD_MOUSE_GUARD=1 CD_KBD_GUARD=1`。
启动器27项stub测试及bash语法检查通过；**本批仍未做完整dispatch输出、真实游戏命中/
画面/性能验收，可能因FP32参考及保护开销变慢，不称为已验证高性能配置**。
未自动启动/结束游戏，未改插件二进制、游戏文件或设置；交接只记本AGENTS。

**用户游戏实测反馈（2026-11-11，5库Bloom选择性FP16）**：用户明确反馈
“正常运行，画面无异常，性能有提高”。这是用户侧功能/观感及性能改善反馈，
不是受控FPS/GPU耗时A/B；未提供具体幅度、同场景基线或运行时5库逐项命中证据，
不可据此编造提升百分比或宣称全部shader/全部场景安全。最近提供的启动指令同时包含
fast-math、HiDPI关闭、1080p FI、HUD修复以及`CD_FX_EXPOSURE=auto CD_TEXPROBE=1`；
实际各开关需日志确认，不能将组合配置的全部收益独立归因于FP16。

**曝光覆盖独立于完整探针（2026-11-11，用户要求）**：已修改`cd_plugin.m`，
`CD_FX_EXPOSURE=auto`或合法正数单独即可启动曝光setter hook，**不再要求
`CD_TEXPROBE=1`**。轻量模式不挂曝光创建尺寸/标量统计hook，不retain引擎曝光纹理供回读，
不启动快照/曝光回读线程；auto仍在descriptor强制YES并传nil曝光纹理，常量模式保留。
曝光模式在扫描线程启动前解析，新增每类去重避免重扫反复包裹；非法数值/Inf不启用覆盖。
SDK已核对：auto属性在descriptor上，scaler自动曝光时忽略曝光纹理。
新增`test_exposure_independent.m`，独立Metal宿主在`CD_TEXPROBE=0`下三用例全部通过：
auto描述符NO→YES且纹理变nil；1.0替换纹理读回1；不设时原纹理原样保留。
结果`build/cd-exposure-independent-20261111/tests.json`，未启动游戏，未复测游戏画面。
生产dylib已签名校验、备份并原子部署，SHA
`7ab23412672c40f4888ef6578aed66716a16db603bb1125039098a0f176554d4`；旧版保存在同目录
`cd_plugin-before-independent-exposure.dylib`。重启后生效，不自动结束现有游戏。
今后玩家指令只需加`CD_FX_EXPOSURE=auto`，去掉`CD_TEXPROBE=1`即可避免完整取证开销。

**自动曝光游戏回归（2026-11-11，用户现场报告）**：用户明确反馈
`CD_FX_EXPOSURE=auto`在室外导致闪屏，报告时正在闪。**停止推荐auto作为玩家优化配置**，
推荐将原指令改为`CD_FX_EXPOSURE=0`并正常退出重启，恢复引擎自己的曝光纹理；其余
开关先不变便于确认回归，不自动结束游戏。当前实现只在进程启动时读取模式，不支持热切换。
独立宿主的setter/创建测试通过不代表游戏渲染稳定。具体原因尚未捕获，可能存在引擎
pre-exposure/tonemapper与scaler曝光不一致，但这只是待验证假设，不当成已确认根因。
用户报告先记为auto模式室外回归；关闭后的恢复情况、日志和受控A/B尚待确认。

**用户目标澄清：必须保留auto并修闪屏（2026-11-11）**：关闭auto只可作临时避险/
诊断对照，不能当用户要求的最终修复。已读当前`texprobe-2545.log`确认lightweight+auto
正在使用，但无preExposure/reset等逐帧证据。SDK明确auto会忽略exposureTexture，
因此“auto下重新传原曝光纹理”不能当修复；preExposure是输入颜色预乘量的除数，
未核实真实预乘值前不得把引擎曝光纹理数值或固定常量直接套进去。需区分整屏黑白闪/
亮度跳变与插值帧异常，并确认preExposure、reset和实际auto实例状态；尚未定位根因，
未应用所谓稳定auto补丁，不自动退出正在运行的游戏。

**闪屏形态已明确（2026-11-11）**：用户描述“隔帧闪一下，像正常帧与异常帧交替”。
优先检验基础帧与生成帧链路不一致，尚不能确诊FI或曝光原因。下一项最小对照是在
游戏菜单**仅关闭Frame Generation**、保留auto及其它设置，观察同一室外是否停止闪烁；
这只是定位测试，不是以关闭帧生成代替最终修复。`CD_FX_FI=1920x1080`只改尺寸，不是
帧生成开关，不能把unset该变量当关闭FI。已读SDK：FI接受colorTexture/prevColorTexture，
无可直接套用的曝光纹理setter；`shouldResetHistory`存在，以本机SDK为准，skill中
“history完全internal”不能覆盖头文件。不得盲目每帧reset掩盖问题。

**FI关闭对照结果（2026-11-11，用户实测）**：游戏菜单只关闭Frame Generation后仍然
闪屏。由此闪屏**不依赖FI开启**，不能继续将“基础帧与生成帧交替”当已定位根因；
不排除FI开启时另有叠加影响。下一步转查auto下基础帧输入的preExposure、reset、
scaler实例/历史切换及引擎tonemap一致性。auto需保留是用户目标；仍未修复，不盲加
固定倍率、平滑、逐帧reset，也不自动改变用户设置或结束游戏。

**超分关闭对照结果（2026-11-11，用户实测）**：游戏菜单只关闭MetalFX超分、开启
Frame Generation后不闪。结合“超分开、FI关仍闪”，现象指向**MetalFX时域超分/auto
交互路径**，而非FI开启本身。不能据此认定是系统MetalFX bug，亦不能当作preExposure
不一致已证实；先检查我们强制auto的适配。后续优先采样超分scaler的preExposure、reset、
实际实例及输入/历史关系，保留auto作为修复目标，不再要求用户重复FI二分。

**对照前提与暂停（2026-11-11，用户澄清）**：上述“超分开/FI关仍闪”与“超分关/FI开
不闪”两次对照**均在`CD_FX_EXPOSURE=auto`下进行**，不能外推引擎默认曝光也会闪。
用户表示等待其仔细测试；当前暂停后续取证、改动和游戏操作，等用户新反馈，不催促重复测试。

**默认曝光对照补齐（2026-11-11，用户实测）**：`CD_FX_EXPOSURE=0`时，
①MetalFX超分开/FI开不闪；②超分关/FI开不闪。与auto下的两次结果分开保留。
目前证据支持闪屏与**我们启用auto且超分开启的组合**关联，不能再称游戏原生超分或
FI本身已证实有闪屏bug；auto适配需修复，具体写入/预曝光/历史原因仍未证明。
尚无受控逐帧数据，不据此宣称四格测试完全穷尽所有因素；未据新反馈自动改配置或启动游戏。

**两套曝光核查新增静态证据（2026-11-11）**：本机游戏实际包含并调用
`setPreExposure:`，不是已证明“游戏没传preExposure”。其stub=`0x105385420`，调用点
`0x103e7a24c/0x103e7a43c/0x103e7a4f4/0x103e7a584`，值来自
`[x21+0x40]+0x98`的float；同一段随后绑定reset及exposureTexture。
`setExposureTexture:`stub=`0x1053841a0`，正常分支取参数块`+0x28`的资源句柄，
另有`[x21+0x39]&1`判定传nil的游戏原生分支（该位具体来源未定位，不能直接叫auto位）。
当前插件只覆盖descriptor auto开关并将曝光纹理参数置nil，**没有修改这条preExposure
传递，也没有把MetalFX内部AE同步回引擎曝光/tonemap**。SDK明确两者职责不同：
exposureTexture值乘输入颜色；preExposure值用于除去输入颜色预乘量。不能把二者等同。
因此确认的是插件切断外部曝光输入而保留引擎其余曝光路径的架构事实，**尚未读到
MetalFX内部AE的逐帧数值，不能宣称已测出两套数值不同或已证明闪屏原因**。

**运行中只读取证已授权并首采（2026-11-11，PID2800）**：用户明确允许读取运行中
游戏内存。新增`read_exposure_live.py`限游戏SHA，在4个preExposure调用点只读寄存器/
参数内存，64事件或12秒后删除断点并分离；软件断点会暂停，未调用inferior函数，未改
游戏数据/配置、未终止游戏。日志`exposure-live-20261111-155149-016763.jsonl`共64事件，
分离成功。**插件全局g_fx_fixed_state实读-1（覆盖关闭），不是auto闪屏现场**。
64次均同一scaler`0x7b95a10f00`，preExposure及参数块+0x98均约0.23，
引擎曝光纹理句柄`0x7ae964b200`稳定，nil分支bit=0。仅是外部曝光基线，不能推断auto稳定。
**纠正字段标注**：`[x21+0x34]`经stub`0x105383a00`实际传给`setDepthReversed:`，
不是reset；该原始JSON字段初名`reset_argument_byte`错误，数值1应解释为depthReversed。
脚本已改名`depth_reversed_argument_byte`，保留原日志不篡改；之前“同段绑定reset”的
推断撤回。真实reset尚未采到，不得把64次1说成每帧清空历史。内部AE和GPU私有像素未知。
下一步需要用户正常切回auto的重启会话再作同样采样；不能热改state或擅自结束当前游戏。

**auto新会话首采（2026-11-11，PID3156）**：用户要求auto重启场景取证；检查发现
游戏已是新PID3156，未重复启动/结束游戏。LLDB限量64事件后成功detach，日志
`exposure-live-20261111-155718-170908.jsonl`。插件state实读2，启动日志也为auto，
确认为auto会话。全部来自`0x103e7a4f4`，同一scaler`0x766fc06d00`，
preExposure及源参数均约0.23，depthReversed=1、nil分支bit=0，原引擎曝光纹理句柄
`0x75ca175400`稳定。与关闭覆盖的PID2800采样相比，**没有观察到CPU传参的preExposure
逐次交替或scaler切换**。参数稳定不代表GPU曝光纹理内容/MetalFX内部AE稳定，仍未取得
内部AE值/输出帧；不是已修复或已确认闪屏根因。64次断点采样耗约10.9秒，明显影响
时序，不能当自然帧时间序列或性能数据。场景是否正闪以用户确认，不能仅靠PID称已见闪。

**闪屏现场确认及内部CPU状态（2026-11-11，PID3156）**：用户确认上述采样时仍在闪。
随后扩展只读观察器，用`GetDynamicValue(eDynamicDontRunTarget)`确认真实类为
`_M4FXTemporalScalingEffectV4`，依据独立宿主运行时ivar元数据读取字段（不在目标调用函数）。
日志`exposure-live-20261111-160038-622459.jsonl`64事件、无错误、成功detach：
autoExposure=1、reset=0、preExposure≈0.23、useANE=1均稳定；输入1140×640，
color/output/history纹理句柄和filter指针均稳定，exposureTexture=nil符合auto模式。
`frameIndex`字段采到0但用途/更新点未知，不能据此声称没encode或没推进历史。
这些是preExposure setter调用前CPU对象快照，**不是GPU像素、GPU曝光值或完整每帧同步
快照**。在当前观察窗没有看到auto开关反复变动、reset每帧置位或scaler交替。
不应为这些未出现的假设打补丁；auto内部AE与时域历史内容需GPU侧证据，尚未修复。

**一次GPU捕获已获授权并完成（2026-11-11）**：原PID3156不具备捕获条件，
`gpucapture list`无目标，未尝试热启用；用户以`MTL_CAPTURE_ENABLED=1`重启到PID3541。
已读gpucapture man，选择Layer边界2（PAMetalLayer），**仅执行一次**
`gpucapture start --pid 3541 --boundary 2 --count 2 --output build/cd-auto-flicker-20261111.gputrace`
（实际命令用绝对路径）。成功捕获2次present、耗3.6秒，磁盘约2.9GiB；这不自动等于
2个完整基础渲染帧，FI/多队列提交需按trace实际内容判断。没有重复捕获或修改游戏设置。
已加载gpudebug skill/man，分析会话15：4个command buffer、22 encoder、92 draw、
31 dispatch、52 ICB execution；索引搜索exposure/MetalFX无匹配，**不是相关工作未运行
的证据**，可能是窗口/标签/工具索引覆盖限制。cb0/cb2分别含CopyRendered显示拷贝，
drawable为tex34828/tex34831，1920×1080 BGRA8。当前后台请求导出这两帧截图，replayer
尚在准备，不宣称已取到曝光像素或闪屏根因。只分析现有trace，不再自动capture第二次。

**该trace导出完成与场景限制（2026-11-11）**：会话15成功fetch
`build/cd-auto-present-0.png`（2.80MiB）和`cd-auto-present-1.png`（2.81MiB），
cb0输入tex34826、cb2输入tex34841，均1920×1080 BGRA8Unorm。已查看图片，
两帧都是**背包Inventory界面叠加室外背景**，未肉眼观察到明显整屏明暗交替；
这不证明auto正常或闪屏消失，尚需用户确认背包界面捕获时是否也在闪。
不能把两次present强称已得到正常/异常两帧或内部AE纹理。未获得可靠像素差统计，
未为了统计安装新依赖。gpudebug会话15已明确terminate释放回放资源，未终止游戏，
原trace与两PNG保留；未再次capture（用户只授权一次）。

**用户纠正与PNG量化（2026-11-11）**：用户明确确认背包界面叠加室外时，人眼仍可见
明显整屏明暗交替，故该场景确为闪屏现场，不能因两张静态图相似否定用户观察。
先前“未肉眼观察到明显交替”只描述两张导出图，不是现场无闪烁结论。
随后用Python标准库PNG解码（未安装依赖）量化：两图显示编码域平均亮度
54.28387449/54.11644775（0–255，约0.31%差），RGB绝对差均值
0.483078/0.409067/0.291723，约44.87%像素至少一通道不同。
证据`build/cd-auto-present-comparison-20261111.json`。这是8bit编码域、包含UI的统计，
不是场景线性曝光值。两次present未必落在明/暗相反相位，回放结果也不能直接等同实时
显示序列；尚不能断定哪种原因。现有trace继续保留分析，不以该统计宣称已排除闪屏，
也不自动再次GPU捕获。

**捕获相位最终澄清（2026-11-11，用户确认）**：用户指出导出的截图时机恰好是不闪的
时候。因此现有两张PNG只作非异常相位参考，**不能称已抓到闪烁异常帧**，也不能以其
相近亮度推断auto没有问题。现场会间歇闪与具体截图落在不闪时刻并不矛盾。
后续若需要新的闪烁窗口GPU捕获，应先重新取得用户授权；当前不重复捕获。

**回到既有二进制/包体研究串链（2026-11-11，用户要求）**：已确认渲染对象+0x39确实
是游戏原生scaler-auto控制：构造`0x103e77980/84`从全局`0x10903d089`复制该byte，
创建descriptor在`0x103e781cc/d4`和`0x103e7856c/74`把该对象byte传给
`setAutoExposureEnabled:`stub `0x1053830c0`，每帧同一byte决定exposureTexture=nil/
引擎纹理。撤回此前“+0x39用途完全未知”的阶段性结论，但全局字段可配置来源仍未知。
这证明引擎本就有auto分支，**不等于只把+0x39写1就能修闪屏**；当前插件对已见到的
descriptor/纹理绑定两处做的覆盖与该分支行为一致，尚不能认定遗漏此byte就是根因。
本地游戏AIR中已找到唯一`AdaptExposureCS`库
`2c71507e6542d387edea37b973141363a67a064f79e1f7df09f9dd67a5379c2d`，可与已有
ApplyToneMappingCS及曝光资源绑定继续串链；未修改游戏shader。
另外既有系统MetalFX IR `analysis/metalfx/metallib-ir.ll`含
`luma_log_sum_to_exposure`（L5507起）：GPU亮度估计、EMA及两个half曝光buffer更新，
又含`changeHistoryExposureAndToYcocg`（L7385起）按两个曝光值之比重标定历史颜色。
**这表明曝光还参与内部历史归一化，不能简单把auto当作“额外给最终画面乘一个增益”**。
系统IR属已有分析样本，尚未证明这些函数就是当前V4/ANE路径实际使用的版本或绑定；
先验证当前路径，再谈内部曝光buffer异常。没有新capture、没有写内存/系统或游戏文件。

**V4/ANE曝光串链：当前40.9静态进展（2026-11-11）**：开始此轮时游戏进程已退出，
未擅自启动；运行中读取授权仍按原范围，未作新GPU捕获。发现已有MetalFX样本为40.8/
build862，当前系统40.9/build1091，default.metallib SHA不同，**旧IR不能直接当本机当前
实现证据**。已只读提取当前default.metallib（1314612B，SHA
`da0225cc853c3dac172913805449a53057186e1beafeaac018f274977520be56`），90个有效AIR模块，
22个曝光相关模块用4并行进程解码，结果在`build/cd-metalfx409-exposure-20261111`。

- 当前module10 `luma_log_sum`实际读取preExposure，将其转换half并计算倒数，再乘输入
  RGB，得到亮度后做log及分组求和。因此**不能说当前AE忽略引擎preExposure**。
- module14 `luma_log_sum_to_exposure`：buf2=exposure_buffer，buf3=old_exposure_buffer，
  buf4=reset_buffer；估计目标曝光，reset/跨度超约10倍时同时写两half值；普通路径对
  exposure_buffer做EMA，不能仅凭old名字认定该kernel每帧都更新old，后续copy/交换待核。
- module15 `exposure_texture_to_buffer`是外部纹理路径：读tex0的R写half当前曝光，
  reset/大跨度才在该kernel同步old；nil/零值回退当前1（old只在reset时写1）。
- module19历史warp读取当前/旧曝光及historyInvalid；module40 `buildTemporalTensor`
  使用buf3=exposure、buf4=oldExposure、buf5=historyInvalid；module41输出滤波同时使用
  preExposure(buf3)和exposure(buf4)。这些说明AE不是简单叠加最终亮度，**两种曝光无需
  数值相等才能正确运行**。帧序/绑定一致性仍需核对，不能硬同步两个数值当修复。
- 当前框架本机符号与__text已提取，只读反汇编
  `-[_M4FXTemporalScalingEffectV4 encodeToCommandBuffer:]`链接期`0x254e2d6a0`，开头
  取得_filter并翻转其`+0xa8`byte。`BRNet_v3_Filter<MFXDevice4>`的曝光getter明确以
  `+0x148`起的两个指针及索引取当前/反相索引取前帧buffer；`getInternalExposure`
  取所选buffer contents并读首个half。BBRNet4 getter另用`+0x268`指针组及`+0x20`索引，
  **不能混用两个filter布局**，目标filter动态类型与当前真实绑定未复核。
- 本机系统getter地址：BRNet4 getInternalExposure=`0x254e5ede8`，
  getExposureBuffer=`0x254e5ee20`，getPrevFrameExposureBuffer=`0x254e5ee2c`；
  BBRNet4 getInternalExposure=`0x254e26d68`。均为当前系统链接期地址，需映射slide，
  不在目标调用这些getter；可以后续只读观察其返回/底层已映射half。
- 包内AdaptExposureCS目前明确看到256-bin统计、后续float buffer输出，含输出buffer
  `+0x40/+0x44`及另一float4输出`+0/+4/+8/+12`；**尚未证明它们与运行时
  FrameEnhancerExposure及ApplyToneMappingCS具体绑定是同一资源**，不冒称数据链闭合。
  引擎输出FP32与MetalFX内部half也不能单凭类型差异判错。
- 静态方法/模块存在不证明当前V4/ANE实际执行了每个模块；缺的仍是实际逐帧buffer
  identity/index/值、GPU更新顺序以及完整引擎资源绑定。未做修复，不宣称根因已确定。
  反汇编中间object保留原__text低12位对齐，地址换算见disassembly-base.json，避免
  提取重定位后ADRP页计算错位。原trace和生产包均未改。

**新auto闪屏现场曝光buffer读取（2026-11-11，PID5921）**：用户确认进入正在闪的室外。
三次短暂LLDB观察后均成功detach，未结束游戏/未写游戏数据/未新capture。
首日志`exposure-live-20261111-173114-204998.jsonl`state=2，读取自然进入的
BRNet4 `getInternalExposure`之后、`ldr h0,[x0]`之前已映射CPU内存，42次half样本约
0.00066614–0.00067186，两个contents地址交替。其头部数据不是vtable，初版
`vtable_symbol=None`不能用来否定布局；脚本已改为自然进入hash验证的typed getter
作为布局依据，不再把filter首字当确定vtable。首轮断点拖慢明显，定时Stop遇到已停状态
可能漏截止，后已增加callback单调deadline，不能声称旧版严格12秒上限。
第二日志`exposure-live-20261111-173351-042817.jsonl`34事件后按截止分离，证实
filter=`0x76750a9680`，index确实1/0轮换，buffer对象为
slot0=`0x75ce831c00`、slot1=`0x75ce831dc0`，对应已映射地址
`0x112be0600`/`0x112be1900`。双值约0.00073147–0.00073767，观测到slot1更新后
slot0跟进，未出现一槽0/Inf/大幅跳变；**这些CPU读不建立GPU完成或与显示帧的精确对应**。
第三日志`exposure-live-20261111-173513-885675.jsonl`28事件按截止分离：外层是
`CaptureMTL4FXTemporalScaler`，用LLDB不运行目标的类型/字段读取找到_baseObject，
真实V4=`0x767551d900`，其_filter与上述getter一致，10次快照均auto=1、useANE=1、
reset=0、preExposure≈0.23，输入640×360，历史纹理稳定。
捕获包装器仍保留_captureExposureTexture的原引擎纹理对象，而base V4.exposureTexture=nil，
应区分wrapper缓存记录与实际scaler绑定，不能据此称auto仍在读取外部曝光。
由此**scaler→filter→双buffer→已映射half值的读取链已对应起来**，但
encodePre/Post实际GPU绑定、写读同步，以及游戏AdaptExposure/tonemap资源链仍未闭合，
未作修复，不将小于约1%的曝光变化冒称整屏闪屏根因。
下一组静态入口（本机40.9链接地址，需slide）：BRNet4 encodePre=`0x254e5caf0`、
encodeMid=`0x254e5dee0`、encodePost=`0x254e5e430`，可继续核对实际曝光索引与同步。

**AE→时域→输出绑定现场闭合（2026-11-11，PID5921）**：静态反汇编已保存
`BRNet4-pre/mid/post.txt`。新增观察器`bindings=True`，仅在5个精确setBuffer调用前
读取寄存器及filter双槽；沿用游戏与MetalFX __text SHA保护，30事件/8秒截止。
日志`exposure-live-20261111-174055-814936.jsonl`30事件、零错误、成功detach。
6组连续编码均为AE buf2=current、buf3=previous → temporal buf2=current、buf3=previous
→ output buf4=current，同组指针完全相同，下一组两槽互换。现场确实进入AE估算分支，
不是仅因descriptor auto=1就假定该分支运行。对象仍为上述filter及双buffer。
**特别注意**：这些编码点的filter+0xa8与实际current槽相反（byte0时current=slot1，
byte1时current=slot0）；代码按传入的末尾index参数选槽，不能把另一时点getter读取的
成员索引直接套作当前编码index，也不能单凭此反相称为错帧。已采到的实际绑定同组一致。
module14正常EMA明确读取当前输出槽原half再更新，previous槽用于跨度判断，reset/
大跨度时两槽同写；因两槽轮换，需继续核对是否还有复制/初始化/调度影响，不能仅由
此宣布双EMA或系统缺陷。静态AE dispatch后存在带阶段/可见性数值的调用，但selector
尚未解析，**未声称已验证barrier或GPU/ANE同步正确**。
本轮闭合的是CPU编码时资源身份及调用顺序，不是GPU完成次序/显示帧关联；游戏
AdaptExposure→FrameEnhancerExposure→tonemap资源身份仍未闭合。未作修复、未新capture、
未改游戏设置或生产插件，未终止游戏。进展只记本AGENTS。

**强闪现场首次反复读到双曝光槽归零（2026-11-11，PID5921）**：用户报告“疯狂闪屏”
后作两次限量只读观察，均成功detach，未新capture。首日志
`exposure-live-20261111-174701-890828.jsonl`45事件，15次half读取中1次为0，双槽均0；
其余约0.000312–0.000319。15个scaler快照auto=1、reset=0、ANE=1、preExposure≈0.23，
filter/双槽身份不变。随后给观察器加入每槽首16字节及首half即时复读，不改目标数据。
第二日志`exposure-live-20261111-174752-676088.jsonl`48事件，16次half读取中4次为0
（事件11/14/35/44），对应两槽首half均`0000`、复读仍`0000`；16字节中后续字节保持
原样，前后恢复约0.000297–0.000316。不是只由float格式化产生的零，但即时复读可能
受LLDB内存缓存影响，不宣称它是独立GPU同步采样。两次均在自然getter的half读取前
观察已有CPU映射，没有调用inferior函数、写曝光、reset、改变设置或结束游戏。
**这推翻“目前所有采样均无零值”的旧阶段性描述**，但CPU暂停不保证GPU已完成，
尚未证明实际GPU消费者/闪烁显示帧读到了零，也未确定写零者；不能据此直接钳曝光、
跳过reset或判定系统bug。需要定位零值写入来源及GPU消费顺序；若要第二次闪烁窗口
GPU捕获，仍须重新取得用户明确授权。生产包/插件不变，交接只更新本AGENTS。

**追加捕获失败并发生游戏崩溃（2026-11-11，用户明确授权一次）**：读gpucapture man
并确认PID5921的Layer边界2后，仅执行一次`gpucapture start --pid 5921 --boundary 2
--count 4 --output /LOCAL/previous-workspace/build/cd-auto-strong-flicker-20261111.gputrace`。
进度到3/4 present、25/25资源、189/189MiB时返回`process crashed or disconnected`、退出1。
随后确认PID已退出、指定trace不存在，不能称有可分析的完整或部分trace，也没有重试。
新报告`~/Library/Logs/DiagnosticReports/CrimsonDesert_Steam-2026-11-11-175645.ips`
记录PID5921、SIGABRT、线程18 RenderDeviceController；lastExceptionBacktrace从
objc_exception_throw到游戏偏移`0x3e7f514 <- 0x2976924 <- 0x29c1a4c <- 0xea5d30`。
报告未给出具体异常reason，目前只确定捕获过程中发生未处理ObjC异常/abort，不将
曝光归零、捕获工具或插件任何一项直接判为根因。未主动结束/重启游戏、未改设置，
未作第二次尝试，旧成功trace及所有读取日志保留。后续重试须另获授权。

**用户提醒既有捕获防御研究（2026-11-11）**：用户明确指出此前研究过游戏对
`gpucapture start`的防御代码。后续应优先找回该分支与绕过条件，再比对本次游戏
异常抛出点`+0x3e7f514`；不能把本次失败当作完全未知的通用捕获崩溃继续盲试。
本轮在docs、analysis、tools/cd_plugin的md/py/m/h/sh内未检索到对应旧结论，尚未
找回具体地址/条件，故保留为用户提供的既有研究线索，不冒称本次已验证命中。
旧PID3541曾成功捕获，因此还需核对触发条件/路径差异，不能外推所有捕获必失败。

**用户补齐本次DeviceRemove异常原文（2026-11-11）**：17:56:38日志明确先报
`MTLCommandBuffer(PostGeometry)`失败，`MTL4CommandQueueErrorDomain Code=1`，底层
`IOGPUCommandQueueErrorDomain Code=10`及
`Invalid Input (0000000a:kIOGPUCommandBufferCallbackErrorInvalidInput)`，随后抛出未捕获
`DeviceRemove` NSException并abort。该栈实际地址`0x10818b514`对应上述游戏偏移
`+0x3e7f514`。因此本次已有明确因果链：GPU队列报告Invalid Input→游戏DeviceRemove
错误处理→未捕获异常退出；不是只有未知ObjC异常。用户所述既有“防御代码”应与此
GPU失败处理分开核实，**本日志本身不证明游戏主动检测gpucapture并拒绝捕获**。
捕获期间出现Invalid Input的具体来源仍未知，不能直接归因于auto/FP16/插件/工具。
栈内FrameInterpolationMetalFX等符号带巨大偏移，可能仅为最近残留符号，不能据此
把PostGeometry错误定位为FI函数或UI/CameraShake函数。曝光双槽归零与本次队列失败
尚无已证明的因果关系。后续应追PostGeometry失败提交及捕获兼容性，不仅找抛异常点。

**归零写入与消费：原始系统kernel独立GPU复现（2026-11-11）**：用户随后明确报告
肉眼确认曝光归零与闪屏逐帧对应；保留为用户现场确认，不再降格为只确认同时发生。
仪器侧仍无逐显示帧同步像素记录，后续不把用户观察冒称已抓到异常GPU截图。
新增`tools/cd_plugin/test_metalfx_exposure_zero.m`，只加载SHA已核对的本机40.9原始
default.metallib，直接dispatch `luma_log_sum`及`luma_log_sum_to_exposure`，没有改写
系统AIR、系统文件、游戏包或生产插件。使用独立Metal3串行command buffer/分离encoder
与完成等待隔离算术问题，不宣称复现V4/ANE实际调度；SDK调用前已核对头文件。
输入256² RGBA16Float、全通道230，仅第一个像素红通道变动；每例双槽重新初始化
half(0.0003)，EMA函数常量9设0.1（试验值，不声称实测游戏EMA），CPU reset=0。
luma网格32×64组、每组8×4线程，2048个float分组；AE单组128线程。
8例GPU命令均完成，断言退出0，证据`build/cd-metalfx-zero-repro-20261111/results.jsonl`：
- preExposure=0.23，峰值230/14000/15000：无Inf分组，当前约0.00028038、旧约0.00029993。
- preExposure=0.23，峰值15100/16000/20000（均有限half）：恰1个Inf亮度分组，
  两曝光首half都为0/`0000`，内部history-invalid=1。
- 峰值20000、preExposure=1：无Inf分组，双槽非零，内部history-invalid=0。
  最后一例230也是独立重新初始化用例，不冒称已测连续历史恢复。
写入机制已明确：module10 L23–60以half求preExposure倒数、half乘RGB后才扩展float；
亮点去预曝光后可溢出Inf，log/求和传播。module14 L91–118把exp(mean log)形成目标，
Inf分母得到目标0；旧曝光>10×目标触发跨度分支，将内部invalid置1，并把half(目标)
同时store到buf2和buf3。这是已复现的具体双槽零值writer，非普通EMA小幅波动。
CPU scaler.reset=0不排除这个GPU内部invalid=1，二者不能混为一谈。
消费机制：module19 L98–128在invalid时历史颜色取0，之后仍调用曝光比值转换；
`changeHistoryExposureAndToYcocg` L172是当前/旧half除法，无局部分母保护，两者为0
会进入0/0。module40同名辅助函数L673亦如此，但历史调用受invalid分支影响，不声称
每个像素每条路径必执行0/0。module41 L775–790明确读buf4当前曝光，计算
`half(preExposure) * decodedColor / exposure`后才clamp到[0,65504]再写纹理；
零分母发生在clamp之前，正数/0可形成Inf再饱和，0/0可形成NaN。原IR带fast/no-nans
假设，因此不承诺NaN最终画色固定，不能把后置clamp当已证明有效的除零保护。
**边界**：已证明原始系统算术本身存在可触发的有限HDR输入→双槽零写入路径，
结合现场同槽身份/归零和用户逐帧反馈是强线索；尚未读到游戏现场异常输入像素及
luma分组，不能宣布已排除其它writer/资源覆盖或同步问题，也不宣称完整闪屏根因
及修复已验收。未部署修复，未改preExposure=1来掩盖输入预乘语义，未新capture或
重启游戏。优先后续验证实际输入峰值/Inf分组，再选择修统计精度而非任意钳曝光。

**auto归零修复已授权并部署（2026-11-11，游戏验收待做）**：用户明确要求部署。
修复只把`luma_log_sum`去预曝光倒数/RGB乘法提升到FP32，保留纹理/参数ABI、统计算法、
AE/历史/输出模块及引擎preExposure；不固定曝光、不强制reset，也不改变auto目标。
`build_metalfx_auto_zero_fix.py`同时pin系统库SHA和解码输入IR SHA，仅构建单函数
`build/cd-metalfx-auto-zero-fix-20261111/luma-fp32.metallib`（5122B，SHA
`ccdba2394a2d619712bbb118d9c90b07ef787a419048ff9ecf63a7a02b30d6fd`）。
初次尝试target macOS15因AIR2.9/预期2.7被linker拒绝，改用本机macOS27目标成功，
没有降低AIR版本元数据；最终仅单函数库，不重链其余89模块。重解码已确认preExposure/
RGB乘法不再half，保留float乘法，不将IR证明冒称最终ISA或性能提升。

运行时`metalfx_auto_zero_fix.h`拦截Device的file/URL加载，**仅精确系统MetalFX
Resources/default.metallib路径且原文件SHA/大小匹配**才登记其返回库；加载SHA/大小
匹配的单函数补丁，在该原库的同步`newFunctionWithName:`及带constantValues:error:
入口仅替换`luma_log_sum`。其它函数、其它库/路径保持原实现。加载/函数创建失败、
不支持系统版本、坏补丁及容量不足均日志回原路径；后续PSO/画面失败不保证自动恢复。
原库/补丁库作至多32对进程寿命retain，避免身份复用；类/IMP有界去重，避免反复扫描
与shader-trace互相包裹。不改系统或游戏文件，无新框架链接依赖。只覆盖已验证的同步
函数创建入口，不声称覆盖所有异步/descriptor路径；启动日志必须出现
`[auto-zero-fix] substituted luma_log_sum fp32 ...`才证明该会话命中，单有enabled/armed不够。

`run.sh`默认`CD_FX_AUTO_ZERO_FIX=1`，插件仅在`CD_FX_EXPOSURE=auto`且该开关=1时启用；
`CD_FX_AUTO_ZERO_FIX=0`重启恢复旧auto统计，不关闭auto本身。插件单独注入需显式1。
`CD_FX_AUTO_ZERO_LIBRARY`允许指定绝对补丁路径，但仍须匹配同一SHA/大小，不允许任意库。
补丁目录必须保留。原启动命令保留auto即可，资源探针不必开，无需MTL_CAPTURE_ENABLED。

`test_metalfx_auto_zero_fix.py --plugin ...`8组独立进程×9例GPU dispatch全过：original、
direct-fix、hook-on、hook-specialized、hook-off、non-auto、corrupt、trace-coexist。
原版有限HDR单亮点15100/16000/20000/65504时Inf分组/双零可复现，补丁均无Inf/双零；
原版未溢出的5个用例输出JSON逐值相同。坏文件回退/开关关闭返回原版可复现的归零，
不是声称原版此时也正常。生产候选AppKit+Swift/Metal4 scaler创建冒烟退出0，确认
`Metal4 compiler`及单函数替换命中；**该宿主没有encode完整MetalFX帧，不宣称完整
V4/ANE帧序正确性验收**。27项启动器stub测试、bash语法及签名校验通过。
证据在上述build目录的tests.json、各jsonl/plugin.log、production-metal4-smoke.log。

已备份旧生产到同目录`cd_plugin-before-auto-zero-fix.dylib`（SHA为此前7ab234...），
签名验证后原子部署`tools/cd_plugin/cd_plugin.dylib`，新SHA
`dc1fc2a831ab9a319a9a7df69c0263ad0e8549caf45671a4893ab12a38a68408`。
全阶段fast-math manifest SHA仍为
`7bd8e4c884f144728a0bc0e425d234ee5920e328d37f4513a09bfca6a8a7aa68`，Bloom覆盖未改。
未启动/终止游戏、未再capture、未改变真实用户设置/存档。下一次用户以原auto命令
启动后，先核日志函数命中，再确认原室外是否停止闪屏；**尚未宣称游戏内已修复**。
该补丁解决已复现的有限half HDR输入去预曝光溢出，不宣称处理所有输入NaN/Inf、
资源覆盖或其它同步错误，性能影响未测。交接只写本AGENTS。

**auto归零修复游戏现场反馈通过（2026-11-11）**：用户用上述玩家启动组合（auto、
fast-math、5库Bloom、1080p FI、关闭HiDPI、输入保护、cap/HUD修复）重启后明确反馈
“修复命中，不闪了！”。记录为用户确认替换命中且本次现场闪屏消失，auto保留；
此前“游戏验收待做”是部署时的历史状态，本次现场功能反馈已补齐。此次未由助手
独立读取新会话日志/PID，不编造命中次数或双buffer数值；未测受控性能、长期/全场景
稳定性，不将本次成功扩称所有MetalFX问题均已修复。保持当前部署与默认值不变。

**FP16转向有界局部颜色：首批离线sRGB候选（2026-11-11，用户同意方向）**：保持
auto修复、5库Bloom及fast-math当前生产不变，不作新部署。新增
`make_fp16_bounded_color.py`，仅选择已检查的ApplyToneMappingCS末端sRGB线性分支：
原输入必须直接来自`air.fast_saturate.f32`（有限语义下[0,1]），乘数必须为原12.92，
FP32条件必须是同一输入<=0.0031308，乘积仅供该select真分支，select仅供当前像素
RGB构造/纹理写入，任何额外消费者/未知构造拒绝。仅将这3条乘法改half，保留原
FP32条件、曝光/HDR、log/exp、gamma其它支路、坐标/地址/资源ABI及alpha。
不保留重复FP32参考乘法、不新增逐像素误差检查，区别于已有保护型Bloom候选。
输入来自既有fast-0.ll，未把其余fast-math撤回。每候选记录输入SHA、范围、输出sink。
half中间即使在未选分支也至多约12.92，无本次曝光那类有限HDR越界；选中支路输出
至多约0.04045。这里是这段局部运算的范围，不是宣称整个tone-map shader可降half。

扫描10个变体，8库成功、每库3条共24条half乘法；另2库结构不匹配而保守拒绝，
非编译失败。8库编译、链接、加载及compute PSO验证通过，重解码确认half乘法保留。
产物`build/cd-fp16-bounded-srgb-20261111`含逐库证明/report.json；未做生产manifest，
不要直接当完整替换包使用。`--jobs 4`使用工具内部多进程，不是额外agent。
`test_fp16_bounded_color.py`7项测试通过，含拒绝未知范围/系数/比较/非颜色消费者/
其它pass、非目标指令不变及数值模拟。CPU binary16采样120260点（密集暗部网格+
half舍入中点及相邻float32），保留subnormal时最大绝对误差3.29204e-5，模拟输入与
结果FTZ时7.88189e-4，分别折合0.00839/0.20099个8bit归一化量化步；两者<0.25/255。
这是误差尺度参照，不声称实际render target一定8bit或GPU FTZ已实测，更不冒称全部
float32输入穷举/完整shader GPU输出验收。证据numerical.json。
**尚未完整tone-map GPU dispatch/画面验证、GPU耗时或真实运行命中**，转换成本可能
抵消只省3条乘法的收益；这是范围可验证的第一批试验，不能称“大规模FP16加速完成”。
下一步应先测真实收益再扩展连续有界颜色算术岛，不为数量跨入曝光统计/归一化/时域
比值/模拟计算。生产插件SHA仍dc1fc2...，全阶段manifest SHA仍7bd8e4...；未重启/
操作游戏、未新capture，当前用户已确认不闪的配置未动。交接只写本AGENTS。

- 用户目标是无光追条件下以可接受画质损失换基础 FPS，不要求逐位保持 FP32 输出；但这不授权错误地址、模拟/存档破坏或静默失败。
- 下一步先测普通 FP16 FMA，与本机 FP32 基线对照；再找真实耗时 pass，选择性降低颜色/材质/后处理精度。位置、深度、索引、地址及模拟相关计算不能盲目全降精度。
- 单独核实 M6 原生 FP8 的实际可用 API、执行单元、输入/累加类型与吞吐。用户提出约40T FP8，但本轮尚无可靠数值核实；不得把 INT8 Tensor TOPS 改称 FP8 TFLOPS，也不得凭 FP32 乘固定倍数编造结果。GPU 内 Neural Accelerator 与独立 ANE 要分开。
- FP8 若仅在特定矩阵路径获得高吞吐，不能声称现有通用 shader 改类型便能吃满；先读 SDK/skill，做最小可验证测试，再谈游戏改写。现有全阶段 fast-math不是FP16/FP8改写，也没有受控性能提升量化。

**P2：追溯历史1890MHz与当前1735MHz频率差异。**

- 用户亲眼观察：本机经 D3DMetal 运行《2077》，开启光追和降噪时达到1890MHz；具体读数工具/版本待追溯。`tools/mtl4_probe.m`含538/1890MHz显示常量，常量本身不能独立证明或否定该历史观察。
- 当前设备树最高表列档位1735MHz；本轮管理员powermetrics在纯FP32 FMA负载下也实测1735MHz。只能说本轮达到1735，**不能称本机永远无法超过1735MHz**；不得无证据推断光追专用升频档位。
- 普通标量FP32 FMA三轮最高约5.20–5.23TFLOPS，最佳配置7次平均约5.12TFLOPS，输出抽样与CPU fmaf一致；没有矩阵或ANE调用，非长时间热稳态/游戏吞吐。证据见`docs/m6-fp32-fma-measurement-20261110.md`、工具`tools/cd_plugin/fp32_fma_bench.m`与`build/m6-fp32-fma-20261110/`。
- CoreBinder现有研究主要是CPU绑核/锁频，不得直接套用其MMIO地址/机制到GPU；本任务不授权加载/更改kext或锁频。管理员凭据不得写入仓库或交接文档。

**资料研究边界**

- Steel Nomad Light公开M6样本约7069分（24GB机），M4 Pro 20核约7795分；这是非光追综合图形成绩，不是本机16GB实测，也不能反推FP8或游戏FPS。已查UL引擎文档未明确统一算术精度，不能称纯FP32/FP16/FP8测试。
- 芯片照片分析给出CPU S/P共享缓存20MB、E核缓存8MB、系统级SLC16MB；不能加成GPU专用44MB缓存。M6单GPU核面积约缩小10%与整片面积约缩小8%不是同一指标，GPU缓存容量增加尚无独立证据。
- HUD Insights应追实际触发/统计代码，不能照文案判断未采用Metal4。已核实compiler文案按graphicsAPI选分支，不检查hasMetal4APIUsage；rebinding是频繁切换相似渲染目标。后续可追编码百分比与触发阈值，见`docs/metal-hud-insights-20261110.md`。

**用户游戏内反馈：Insights 警报三件套反复触发（2026-11-10）**

```text
Detected high CPU encoding cost with encoders spending an average of %.2f%% of frame time encoding. Consider migrating to MTL4CommandBuffer.
Detected high number of render passes with similar attachments. Render passes are expensive on Apple GPUs, consider merging them or adopting color attachment mapping.
Compiled %llu shaders. Total compilation time is %.2fms. Consider adopting MTL4Compiler for more fine grained compilations.
```

这是用户对游戏内反复出现的反馈；以上带占位符的是系统文案模板，不是本次实际数值。
三条分别指CPU编码、相似附件的render pass和shader编译活动；不能仅凭文案断定游戏未用
MTL4CommandBuffer/MTL4Compiler、pass必然可合并或编译一定为冷编译。此前本机代码实证：
compiler迁移建议的文案选择不检查`hasMetal4APIUsage`，游戏已实测使用MTL4Compiler。
后续优先区分启动/读档预热与稳态游玩的告警，实测CPU编码及GPU各pass耗时、相邻pass的
附件与依赖，再决定是否有可安全优化的工作；不要为消警报盲目合并pass或更换API。

**四目录历史实验结果留存及清理授权（2026-11-13）**：用户明确允许删除刚列出的
build/cd-compute1024-20261110、cd-compute1024-rebuild-20261110、
cd-air-count-diagnosis-20261110、cd-local-shaders-20261110-v2，要求记录结果。
删除前将小型summary/report/run-identity等原文及SHA核对留在
build/history-results-cleanup-20261113/（cleanup-record.json列精确范围/保护SHA）；
不保留大IR/metallib/逐指令证据/续跑材料，原报告内路径此后仅为历史坐标。
正文历史提到这四目录存在/可续跑的内容不再代表当前状态。约2.121GiB原占盘，
最终删除/保护校验结果以该cleanup-record.json的实际执行记录为准。

实验结论从本轮真实报告重读：compute选择从4439候选取1024库、8worker、选择阶段
拒绝0；重建报告1024项中863为compute_pso_pass、161为failed，161错误全部为
Output fast count != rewrite count的计数门控，不能称161库编译/PSO失败。
后续161库诊断全部确认assembler保留计数、linker改IR，入口签名/metadata/call
targets一致、PSO接受、Apple与llvm-dis计数吻合，均161/161；证明计数差异来自链接
优化，不证明语义等价、完整GPU输出或性能收益。保留重建report SHA
01514c9df12b5dc5088e4b410a0608e13b4bdeece70631afcf6877b3d8e68229，诊断report SHA
0ee5ec4d1bc9dab3ea90a74f6a9db35e75ad2ffcbb65dd44931f5b392e0cd3f0。
旧v2清点28317 paair仅识别8815/失败19502、4320唯一库，128库sample全kernel，
123 partial_flags、5无匹配数学证据；这是旧头解析器覆盖不足的历史结果，不是实际
19502资产损坏，也不冒充后续全类型审计结论。其summary SHA
cbfef0b33ec985686094c2d2f54530886e5526b0cecccf0d955f0bc7f58763b2。
各实验原PAMT身份仍23da94e169d95a961fed2e3f75c0158d578d7a20687ea5f0580d5de6c2d9ed35。
范围不含全量cd-all-air-rebuild-20261110、生产fast-math/Bloom/auto修复包、两份
新主菜单trace、其它备份或缓存，不改工具/默认开关，不启停或附加游戏。
