# 本机Metal HUD Insights类别核查（2026-11-10）

范围：本机macOS27.2/Xcode27.2的Metal Performance HUD，不等同于Xcode GPU捕获
Insights检查规则全集，也不代表游戏已触发这些项。

## 文档实证

本机SDK `usr/share/man/man1/MetalPerformanceHUD.1`：
- `MTL_HUD_INSIGHTS_ENABLED=1`启用Metal API用法/潜在瓶颈检查。
- `MTL_HUD_INSIGHT_REPORT_INTERVAL`默认5秒，区间内一半帧出现相应模式才报告。
- `MTL_HUD_INSIGHT_TIMEOUT`默认10秒，显示消失时间；两项最小均1秒。
- 菜单/配置面板有独立Insights页，不是单纯GPU时间或FPS指标。

## 本机HUD中直接找到的四个Insights标识

从独立Python宿主加载系统libMTLHud，读取已映射Mach-O字符串节及CFString常量。
未注入游戏、未枚举全进程ObjC类。使用的dyld API已先核对SDK头。

| 标识 | 名称推断的范围（不是已验证触发条件） |
| --- | --- |
| `com.apple.FPMTLMetrics.insights.rebinding` | 资源/状态重绑定相关 |
| `com.apple.FPMTLMetrics.insights.blitswap` | blit / swap呈现路径相关 |
| `com.apple.FPMTLMetrics.insights.3to4.efficientencoding` | Metal3→4高效命令编码相关 |
| `com.apple.FPMTLMetrics.insights.compiler` | 着色器/管线编译相关 |

这是本机HUD报告代码可见的四个类别引用，**不宣称四个就是全部具体警告规则**。
本轮没有读到每项全部标题、说明、阈值或Metal4适用分支；不能按名字编造其条件。
3to4类别也不能说只对Metal4应用出现，其迁移提示可能面向Metal3用法。

原始证据：`build/metal-hud-insights-20261110/hud-strings.txt`第145–148行及
`libMTLHud.dylib-cfstrings.txt`第94–97行。

## 与GPU捕获Insights区别

Xcode本机 `GPUDebugger.ideplugin/Contents/Resources/GTInsightsCategoryDocumentation.plist`
列出 `apiUsage`、`bandwidth`、`memory`、`performance` 分类与文档链接。
这不是上述HUD四个标识的枚举，不能混在一起声称“所有Metal4 Insights”。
MetalTools中大量redundant/unused等调试层字符串也不能自动计作HUD Insights。

后续若要具体规则全集，应追踪HUD Metrics提供者的注册/规则定义，或读取HUD实际
生成的HTML报告及配置面板。尚未请求游戏录制，不运行Instruments、不产生ktrace。

## 后续已找到全文：提供者是FramePacing.framework

独立宿主检查HUD已加载镜像的cstring，定位到
`/System/Library/PrivateFrameworks/FramePacing.framework/Versions/A/FramePacing`。
`read_image_strings.py`读本宿主的该镜像字符串节/CFString常量，无游戏注入。
原始证据 `build/metal-hud-insights-20261110/FramePacing-strings.txt` 第46–83行。

**纠正早先推测：rebinding不是泛指重复绑定buffer/texture，而是频繁切换相似render target。**
以下为本机原始文本，保留占位符；存在多种文案时全部列出，不凭邻接字符串断言具体版本分支。

### rebinding — Frequent Render Target Change

> Detected frequent change of similar render targets in between render commands, in Metal each change represents a new render pass. Consider merging similar render targets.

> Detected high number of render passes with similar attachments. Render passes are expensive on Apple GPUs, consider merging them or adopting color attachment mapping.

### blitswap — Interleaved Resource Copy / Interleaved Blit Command Encoders

> Detected frequent resource copies interleaved with regular GPU commands. Consider batching resource updates.

> Detected high number of interleaved blit command encoder and other types of encoders. Consider batching resource updates or adopting MTL4ComputeCommandEncoder.

### compiler — Shader Compiler Activity

> Compiled %llu shaders. Total compilation time is %.2fms.

> Compiled %llu shaders. Total compilation time is %.2fms. Consider adopting MTL4Compiler for more fine grained compilations.

### 3to4.efficientencoding — GPU Command Encoding - MTL4CommandBuffer

> Detected high CPU encoding cost with encoders spending an average of %.2f%% of frame time encoding. Consider migrating to MTL4CommandBuffer.

这些是提示全文格式，不包含游戏现场动态计数/耗时，不证明各项内部触发阈值。
compiler提示不直接证明同步编译/缓存未命中，也不能仅因游戏创建MTL4Compiler就说它不会触发。

提供者还出现3个额外标识：`tessellation`、`barrier-usage`、`gamemode`，
说明之前HUD端可见的四个引用并非提供者全部规则。其全文也保留在原始证据中，
不将D3D迁移提示一律宣称Metal4原生应用适用。

## compiler两种文案的实际分支（后续代码核查）

已读取独立宿主中FramePacing的__text并反汇编，不附加游戏。
系统共享缓存镜像链接期__text基址`0x1996d0100`（本机版本相关）。
`compiler-branch-disassembly.txt`的显示地址是抽出代码节内偏移，不是原始虚拟地址。

文案选择函数偏移`0x2656c`，关键部分：

```text
call [FPMTLMetricsServiceInternal instance]
call graphicsAPI
api=return value
if unsigned(api-1) < 2:    // api==1 或 api==2
    format=短文案
else if api==0:
    format=带 Consider adopting MTL4Compiler 的长文案
else:
    format=空说明
```

证据：偏移`0x265b4..0x265dc`的sub/cmp/b.hs/cbnz及两个CFString引用。
短文案CFString `0x1e42dd1d0`，长文案 `0x1e42dd1f0`。
selector通过objc共享缓存stub的ADRP/ADD目标读取为`instance`和`graphicsAPI`，
并非猜测返回值；classref确认为`FPMTLMetricsServiceInternal`。
`graphicsAPI`getter偏移`0x1a3dc`读取实例`+0x254`的32位字段，setter偏移`0x156e8`
将传入枚举写到该字段。另有独立`hasMetal4APIUsage` getter（实例`+0x25c`），
**本段文案选择没有调用它**。

邻近报告代码偏移`0x25eec..0x25f00`将枚举2映射到字符串D3D11、枚举1映射到D3D12。
0是这里的原生/非D3D路径分支，**不是“Metal3专属”判定**。

因此此前“长文案可能表示未检测到MTL4Compiler”的解释不成立：
本机这段代码直接按graphicsAPI枚举选择文案，并没有检查应用是否创建或使用MTL4Compiler。
原生Metal4游戏出现长建议与真实使用MTL4Compiler不矛盾。
该结论限定本机版本与文案选择分支，不等于完整触发阈值已解析。

动态参数取统计对象`+0x8`作为计数，`+0x30`的无符号整数时间换算后作为毫秒格式参数；
时间常量单位尚未进一步追踪，不从此推断冷编译、同步阻塞或缓存命中状态。
代码节转储、反汇编中间object、服务方法地址表在同一build证据目录，未修改系统镜像。
