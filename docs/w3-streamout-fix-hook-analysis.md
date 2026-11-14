# MacGameFix · w3-streamout-fix.c Hook 逻辑逆向笔记

> 源文件：`fixes/w3-streamout-fix.c`（944 行，GPL-3.0，单文件纯 Win32 C，零依赖）
> 场景：巫师 3 Remastered 5.00b + CrossOver/GPTK D3DMetal。对 Crimson Desert macOS 注入（DYLD_INSERT_LIBRARIES dylib）的可复用模式已逐条标注。

## 0. 总体架构（四层，全在一个 DllMain 里）

```
DllMain(DLL_PROCESS_ATTACH)
 ├─ fopen 日志（一次性，"w" 覆盖写）
 ├─ iat_hook("KERNEL32.dll","GetProcAddress")     ← 第 1 层：喂给游戏一个假 GetProcAddress
 └─ CreateThread(worker)
      └─ 轮询 GetModuleHandleA("d3d12.dll") 1ms 间隔 ×120s
           └─ hook_class()                        ← 第 2 层：造临时设备、改 vtable 槽位
                ├─ patch_slot(dev, 10, my_gfx)    CreateGraphicsPipelineState
                └─ patch_slot(d2, 47, my_stream)  ID3D12Device2::CreatePipelineState
my_gfx / my_stream                               ← 第 3 层：规则引擎（拒/放行）
p_GetProcAddress                                 ← 第 4 层：调用点甄别（按返回地址指令特征）
```

**为什么从 d3d12.dll 一加载就 hook（L841-852 注释）**：崩溃管线在启动期创建，"a hook that arrives after it is no hook at all"。轮询而非 LoadLibrary 注入，避免自己改变模块加载顺序。

> CD 对应：已验证过的"构造函数只挂 MTLTools 前缀类，后台线程轮询等 MTLCreateSystemDefaultDevice 后 AGXG18GFamilyDevice 注册"是同一模式。此处的新增量是**超时兜底**（120s 后记 `d3d12.dll never loaded`）——CD 侧轮询也应加超时日志。

## 1. 载体：代理 DLL 转发（不重分发任何文件）

- 载体选游戏**静态导入**的 `amd_fidelityfx_loader_dx12.dll`（AMD FidelityFX loader），其 5 个导出全部 forwarder 转发到改名后的原件（`build-proxy.sh` 读原 DLL 导出表生成转发器，保证导出签名精确匹配）。
- 零注册表、零 CrossOver 文件改动 → 游戏更新/校验文件后只需重装一个文件。

> CD 对应：macOS 侧天然更简单——DYLD_INSERT 不需要载体。可借鉴的是"载体选择原则"：优先挂游戏自身依赖的加载时点（如 `d3d12.dll` 加载即 hook），而非进程入口。

## 2. vtable 槽位 patch（`patch_slot` L477-487）

```c
static BOOL patch_slot(void *obj, int slot, void *repl, void **was) {
    void **vtbl = *(void ***)obj;
    if (vtbl[slot] == repl) return TRUE;              // 幂等：已 patch 直接成功
    VirtualProtect(&vtbl[slot], 8, PAGE_READWRITE, &old);
    *was = vtbl[slot]; vtbl[slot] = repl;             // 保存原函数指针
    VirtualProtect(..., old, &old);
}
```

三个细节值得照抄：
1. **幂等检查**（`vtbl[slot] == repl`）—— 重复安装不叠加；
2. **保存原指针**到 `was`，wrapper 里尾部调 `real_fn` 透传；
3. hook 完成后**立即 Release 自己造的临时设备**（`hook_class` 末尾 `Release` ×2）—— 造设备只是为了拿到 D3DMetal 设备类的 vtable，游戏自己的设备共享同一个类，patch 一次全局生效。这是"不接管游戏设备、只改类行为"的关键：**Streamline interposer 藏了游戏的真设备，所以不能去 hook 游戏的设备实例，必须造自己的**（L17-21）。

> CD 对应：ObjC 侧完全同构 —— swizzle 私有类方法（如 MFXTemporalScalingEffectV4 / AGXG18GFamilyDevice）就是 patch metaclass/method list；"造临时实例拿类、hook 后立即释放"对应 CD 现有 MetalFX 接管的做法。新增可借鉴：**槽位已等于替换值时跳过**（防 hookkit 重入）。

## 3. 规则引擎：结构化解析 + 防御性读取

### 3.1 `readable()` 守卫（L79-85）
所有解引用前先 `VirtualQuery` 验证 commit + 无 NOACCESS/GUARD + 范围落在同 region 内。**每次读描述符都过守卫**，杜绝 hook 代码自己崩游戏。

### 3.2 两条描述符路径的解析
- **旧式 `D3D12_GRAPHICS_PIPELINE_STATE_DESC`**（`my_gfx` L119-139）：硬编码 x64 偏移 —— VS@8、PS@24、GS@72、STREAM_OUTPUT@88、NumEntries@96；`has_shader()` 验证 `pShaderBytecode` 前 4 字节是 `"DXBC"` 且长度 ≥4，防止把垃圾指针当 shader。
- **新式 subobject 流**（`my_stream` L145-181）：按 8 字节对齐遍历 `{type(4B), pad(4B), payload(8B)}` 三元组；type 2=PS、5=GS、7=SO；**只在 payload 真的是 DXBC 时才置位**（L161 "so a stray 2 or 5 elsewhere reads as nothing"）；SO 的 NumEntries 还要 `< 256` 才可信。

### 3.3 拒绝规则本身（`refuse()` L101-112）
```c
return gs && (so_entries || !ps);   // 几何 shader 且（有流输出 或 没像素 shader）→ E_INVALIDARG
```
拒法：`*out = NULL; return E_INVALIDARG;` —— 在到达 D3DMetal 之前返回参数错误，游戏自带降级路径继续跑。实测每启动恰好拒 1 条。

> CD 对应：探针只读、这里是"拒写"，但结构完全可迁移——CD 若遇 MetalFX/MSC 编译崩溃，同样可以在 hook 层按"描述符特征"拒绝单条 pipeline 创建并返回错误码，让引擎走 fallback。

## 4. 调用点甄别：按返回地址处的指令字节，不按地址（核心亮点）

`p_GetProcAddress`（L777-826）：游戏 6 处调 `GetProcAddress(ntdll, "wine_get_version")`，只想骗过 Streamline 前的那一处。

```c
if (!strcmp(name, "wine_get_version")) {
    const unsigned char *ret = __builtin_return_address(0);   // 调用点下一条指令
    if (readable(ret, 8)
        && ret[0]==0x48 && ret[1]==0x85 && ret[2]==0xc0       // test rax,rax
        && ret[3]==0x75                                       // jne rel8
        && (ret[5]==0x4c || ret[5]==0x48) && ret[6]==0x39     // REX.W cmp
        && (ret[7] & 0xc7) == 0x05)                           // ModRM: mod=00, rm=101 (RIP-relative)
        return NULL;                                          // 只对这个调用者说"没有 Wine"
    // 不匹配 → 照常透传，并记录偏移+后续 8 字节
    logline("wine_get_version asked at witcher3.exe+0x%lx, answered; next bytes %02x ...");
}
```

三条经验教训（注释里明说）：
1. **寄存器不进规则**：5.00b→10-08 更新把 `cmp` 的寄存器从 r14 换成 r13，byte-exact 匹配因此**静默失效**——修正方法是通配寄存器位（`(ret[5]==0x4c||ret[5]==0x48)`、ModRM 只锁 mod/rm 不锁 reg）。"版本漂移会让精确字节匹配悄悄失配"。
2. **匹配失败必须留痕**：不匹配的调用记下 `exe+偏移` 和后续 8 字节，下次游戏更新代码挪位置后，光看日志就能重新定位新形态。
3. **多调用点选择性欺骗**：其余 5 处仍如实看到 Wine，游戏的其他 Wine 检测行为不变。

> CD 对应：与项目记忆里"禁止硬编码 hook 地址、类运行时枚举"同一哲学，但这里更进一步——**在 hook 内按调用者上下文分流**。CD 的 `ShowDebugConsole` 热键注入若需要区分"游戏逻辑调用"与"UI 调用"，可用同款返回地址特征法（arm64 下即检查 `bl` 后的 `cbz x0, …; adrp+add/ldr` 序列）。arm64 的 `__builtin_return_address(0)` 同样可用。

## 5. 诊断构建体系（`W3_PROBE` / `W3_RTPROBE`，全套只读）

正式版不含任何 probe 代码（`#ifdef` 隔离），诊断构建用 `MGVF_CFLAGS=-DW3_RTPROBE` 出，配套**旁挂 marker 文件**做运行时开关（DLL 同目录放 txt 即生效，L872-914）：

| marker 文件 | 作用 |
|---|---|
| `w3-hide-wine-all.txt` | Wine 隐藏范围从"仅 Streamline 检查"扩到全部/指定 exe 偏移 |
| `w3-refuse-state-objects.txt` | 按创建序号拒 CreateStateObject（或 `additions` 关键字拒全部带 ADDITIONS 标志的） |
| `w3-strip-state-object-additions.txt` | 调用前临时清 `ALLOW_STATE_OBJECT_ADDITIONS` 标志、调用后还原（改的是调用者可写内存里的 config 指针，指向栈上副本，保护按地址引用的关联 subobject） |
| `w3-nvapi-rt-caps-none.txt` | 把 NVAPI 光追 caps 清零上报 |

诊断手段清单（都可单独扒走）：
- **`my_cfs`（L213-229）**：hook `CheckFeatureSupport`，每个 feature 只记首次（`InterlockedExchange` 去重），解码 OPTIONS5/SHADER_MODEL/OPTIONS7 —— 证明 D3DMetal 已提供 DXR 1.1，光追被关是游戏自己的 Wine 检查。
- **`log_state_object`（L290-316）**：**调用前**打印 state object 全部 subobject —— 因为 D3DMetal 会 `abort()` 在调用内部，调用后打的日志永远不出现（L283-289 注释）。这是"死在调用里的 API 必须前置日志"的实测教训。
- **`rt_veh` + `ExitProcess/TerminateProcess` IAT hook（L438-474, 933-935）**：VEH 首位记录所有异常（过滤线程命名 0x406d1388 等非故障码，c++ 异常和总数各限 5/40 条），进程退出时打栈（`RtlCaptureStackBackTrace` + 模块内偏移归一化 `witcher3.exe+0x…`）—— 用于回答"谁杀死了进程"。
- **`probe()`（L541-577）**：枚举 DXGI adapter（验 vendor 0x10de）+ 9 个 NVIDIA/Streamline 模块加载状态，回答"DLSS 链路装到哪一步了"。
- **NVAPI wrapper 表（L654-687）**：`nvapi_QueryInterface(id)` 按已知 id 表包一层记返回值，未知 id 只记不包。

> CD 对应：CD 现有探针规范（环境变量开关、日志去重、SELFCHECK）已覆盖大半；可新增的三个点——①**前置日志**纪律（会崩在调用内的 API，日志写在调用前）；②**异常+退出钩子**组合回答"谁杀死了进程"；③marker 文件 ↔ 环境变量二选一，CD 用 `CD_*` 环境变量已等价。

## 6. 光追为什么不修（负结果也要写进头注释）

L39-54 用整段注释记录"故意不修"的完整因果链：RT 被关的调用点（返回 `witcher3.exe+0x1ee5630`）、绕过后撞上的真障碍（`air.atomic.global.cmpxchg.weak.i64`，Apple GPU 无 64 位 cmpxchg）、D3DMetal 的 `abort()` 行为分支（主线程→崩溃报告，编译线程→加载画面挂死）、拒掉 state object 的后果（游戏 `+0x516d0e` 处 fault）、以及"任何设置都绕不开"（GI 无法在 RT 开时关闭；state object 无论设置如何都会创建）。结论收敛为"等 Apple 补 64 位 cmpxchg"，且全链路可用 W3_RTPROBE 复现。

> CD 对应：与 AGENTS.md 的硬证据规范一致——负结果（ANE 崩溃、SCSKiller 结论）同样记因-not-修，注明"哪一层的问题、归谁修、如何复现"。

## 7. 运行期统计与收尾

- 三原子计数器 `seen_gfx / seen_stream / refused`，worker 线程存活 2 分钟后写 `summary:` 行（L858-859）—— 一条日志即可判断"hook 有没有命中、命中率多少"。
- 日志 `fflush` 每行（L76），防 SIGKILL 丢尾部 —— 与 CD 项目既有规范一致。
- `logf_` 每次进程启动覆盖（`fopen(..., "w")`），不留历史混杂。

## 8. 可直接移植到 CD 注入的清单

1. **幂等 vtable/方法 patch + 保存原实现**（§2）
2. **hook 时点轮询 + 超时兜底日志**（§0）
3. **描述符结构化解析 + readable 守卫 + magic 校验**（§3，用于拒绝/改写 Metal pipeline descriptor 时防止误读）
4. **按返回地址指令特征甄别调用者**，寄存器位通配防版本漂移；不匹配留痕（§4，arm64 化后用于 ShowDebugConsole 热键或 MetalFX 分流）
5. **前置日志纪律 + 异常/退出钩子回答"谁杀死进程"**（§5）
6. **诊断构建与正式构建分离，运行时开关走环境变量**（§5）
7. **summary 计数行**作为每次采集的自检（§7，可并入现有 SELFCHECK）
