# 鼠标保护符号别名修复（2026-11-10）

对象：运行中游戏PID 21217的`~/Library/Logs/cd-plugin/texprobe-21217.log`，
日志出现`[mouse] 钩子安装失败 ... warp=0x0 assoc=0x0 hide=0x0`。
用户报告本次使用独占全屏；**日志本身不能证明全屏导致失败**。

## 根因与证据

在独立宿主读取本机CoreGraphics共享缓存符号表，三条公开CG符号的n_type是
`N_INDR`，`n_value`是字符串表索引（已核对SDK `mach-o/nlist.h`），不是函数地址：

| CoreGraphics导出 | 本机实际别名 |
| --- | --- |
| `CGWarpMouseCursorPosition` | `SLWarpMouseCursorPosition` |
| `CGAssociateMouseAndMouseCursorPosition` | `SLAssociateMouseAndMouseCursorPosition` |
| `CGDisplayHideCursor` | `SLDisplayHideCursor` |

这三个别名在已加载SkyLight镜像为`N_SECT`函数；旧`mg_sym_in_image`只处理N_SECT，
跳过N_INDR，再经interpose重定向的dlsym只能拿自指，故三个指针都为空。
SkyLight是本机私有实现细节，地址/别名均版本相关；未新增硬编码地址。

## 修改

- `tools/cd_plugin/cd_plugin.m`：解析N_INDR别名并在SkyLight镜像解析实际定义，
  边界/结束符检查、最大4层；保留自指检查、日志和原dlsym兜底。
- 通过`pthread_once`初始化，避免多个线程同时写原函数指针；原实现解析失败时
  返回`kCGErrorFailure`并留痕，不再假装操作成功。interpose先于ctor，失败时无法
  安全自动恢复原绑定，这条是明确失败而非声称无干预。
- 已核对SDK CoreGraphics函数签名和CG错误码。`CD_MOUSE_GUARD=0`仍先解析原函数再
  原样透传；开关不移除dyld interpose本身。
- 常规签名dylib以同卷原子替换，不重启PID 21217；该进程映射旧inode并继续运行，
  **只有下次启动才加载修复版**。历史日志不修改。

## 验证与限制

独立注入宿主验证开启/关闭guard两种配置：别名解析成功，关闭guard时用测试专用
假函数证明三条调用各转发一次并保留返回码；测试没有移动/隐藏真实鼠标或切换焦点。
常规生产dylib另以开启/关闭两种配置注入Metal宿主，10261项fast-math替换均成功。
日志在`build/cd-mouse-guard-20261110/production-mouse-{0,1}.log`。

**未在游戏重启后验证，也未实测前台→失焦的鼠标恢复行为。** 关闭guard并不消除对
原函数可解析的依赖；未来系统若私有别名变化仍可能失败，日志会明确说明并返回错误。
符号地址/ABI依赖系统实现，需在其他系统版本重测。
