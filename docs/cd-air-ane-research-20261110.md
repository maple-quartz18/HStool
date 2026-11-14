# Crimson Desert：AIR fast-math 与 ANE 对照、Instruments 临时垃圾（2026-11-10）

后续：[单个真实游戏 AIR 完整 fast 标志重组验证](cd-fastmath-air-rebuild-20261110.md)。
原标志 control 和补全 fast 的库均已成功加载并创建计算 PSO；尚未 dispatch 或替换游戏库。

## 1. 本轮工作

### 实际加载 metallib 与 AIR

- `tools/cd_plugin/cd_plugin.m` 新增 `CD_CAPTURE_METALLIB=1`，要求同时启用
  `CD_TEXPROBE=1`。只采样 `newLibraryWithData:error:` 成功返回的库，SHA-256 去重。
- 上限：64 个唯一库、64 MiB、4096 次候选调用；单库上限 16 MiB。
  捕获同步散列/写盘会扰动性能，不能拿该会话做耗时对照。
- 新增 `tools/cd_plugin/inspect_air.py`：验证 LLVM wrapper 边界，提取 bitcode，
  用本机 LLVM 解码，输出原始 `.ll`、证据行与 `report.json`。
- 独立正反测试通过：重复加载去重、字节一致；`-ffast-math` 与
  `-fno-fast-math` 分别得到 enable/disable 元数据。不是游戏样本的替代证据。
- 游戏 PID 99749：64 个库、810768 字节，全部解码成功。48 个模块共 18402 条
  运算/调用带 `reassoc nsz arcp contract afn`；未发现完整 `fast`、`nnan/ninf`
  或 `air.compile.fast_math_enable/disable`。其余模块无匹配不等于严格模式。
- 证据：`build/cd-air-99749/FINDINGS.md`、同目录 `.ll` / `report.json`；
  操作说明 `tools/cd_plugin/METALLIB-CAPTURE.md`。
- 证据范围仅为成功加载的 AIR；未建立 PSO → draw/dispatch 关联，未检查 GPU ISA，
  没有实现强制完整 fast-math。

### Instruments / ANE

本机 `xctrace list instruments` 提供 Neural Engine、Core ML、Core AI。
Core ML schema 支持进程筛选，但实际导出的 `ane-hw-intervals` 表没有 PID 列。

| 记录 | 配置/时长 | ANE 区间 |
| --- | --- | --- |
| `build/cd-ane-20261110-020757.trace` | Core ML 模板 + Neural Engine，全进程 20.77s；混合开启态 | 1060；Core ML 模型事件 0 |
| `build/cd-ane-only-metalfx-off-20261110-024242.trace` | 仅 Neural Engine，MetalFX 关闭，10s | 0 |
| `build/cd-ane-only-20261110-024831.trace` | 仅 Neural Engine，仅帧生成，5s（用户确认配置） | 0 |
| `build/cd-ane-temporal-only-20261110-025125.trace` | 仅 Neural Engine，仅时域超分，5s（用户确认配置） | 273 |

各记录的 ANE 导出 XML 留在 `build/`，文件名带 `-ane.xml`。
同采集方式下的开关对照强烈支持本机 MetalFX 时域超分涉及 ANE；帧生成单独开启的
5s 中未见 ANE 活动。全系统事件尚无直接游戏 PID 归属，不能说已严格追到请求者。

Core ML 模板附带大量 CPU/Metal 采集，曾在到时停止后卡住：一次 60s 超时、一次
300s 超时，生成缺少模板的无效 trace（已按用户指示删除）。卡点发生在打印
“Saving output file”之前，并非已证明写盘慢。日志未定位根因，3s 隔离测试两种
组合均成功，不应声称确定为模板缺陷。ANE 对照后续用 Blank + Neural Engine：

```sh
xcrun xctrace record --instrument 'Neural Engine' --all-processes \
  --time-limit 5s --output build/<unique-name>.trace
```

工具超时为停止/保存留足余量（后续使用 600s），不是把录制延长到 600s。

## 2. /var/folders 临时垃圾：已清理，后续必须检查

**Instruments 即使成功保存正式 trace，也可能留下体积巨大的 `.ktrace` 临时文件。**
本轮在以下目录发现四个文件，时间与录制吻合：

`/private/var/folders/pj/pmvfnh412s70xx88r_ynh0dm0000gn/T/`

| 已删除文件 | 逻辑字节数 |
| --- | ---: |
| `instrumentsiDZSrc.ktrace` | 5324302048 |
| `instruments7REIy1.ktrace` | 512764408 |
| `instrumentsmU9iuC.ktrace` | 5481446640 |
| `instruments3Rtxnp.ktrace` | 2526291776 |

用户授权后，先 `lsof` 检查这四个精确路径，无占用输出，然后逐文件删除。
合计删除 **13844804872 字节（12.89 GiB 逻辑大小）**；不等同于测得的物理磁盘回收量。
未删除 `build/` 正式 trace、游戏 Metal shader cache、其他应用缓存或整个 T 目录。

**以后每次 xctrace 录制成功、失败或超时后都要检查临时目录**：

1. 用 `getconf DARWIN_USER_TEMP_DIR` 确认当前用户临时目录，不能假设跨机器路径相同。
2. 只定位 `instruments*.ktrace`，核对修改时间、体积与本轮任务对应关系。
3. 检查是否被 Instruments/xctrace/采集服务占用；占用时不得删。
4. 已明确授权的本轮临时文件按精确路径清理；无关/归属不明文件先询问。
5. 正式 `.trace` 用 `xctrace export --toc` 验证可读，不能因临时文件大而删除正式证据。

不要对 `/var/folders`、用户 T/C 根目录做递归清空，也不要为了清垃圾清 Metal 缓存。

## 3. 其它交接状态

- `tools/cd_plugin/run.sh` HUD 按用户要求开启，右上角、scale=0.23；stderr 过滤
  `metal-HUD:`。环境变量列表见脚本，未增加新的 fast-math 干预。
- 光照实测（用户观察）：提高光源品质使曝光约 5000→50，再启用 MetalFX Denoising
  到约 1.5；Denoising UI 明示联动光追及最大光源品质，不能归因于降噪单项。
- 用户确认光敏保护关闭、Night Tone 开启为默认值，XML 回写移除是省略默认值。
- 曾按用户要求把 `_enableRayReconstruction=True`、两项 RT=False 的 XML 用 `uchg`
  锁定，但游戏内存仍强制联动；锁文件不等于绕过。此处只记录历史操作，不保证
  当前运行状态。解锁需 `chflags nouchg` 对准该配置文件。
- 三项设置的联动函数尚未定位。REA 全量分析过慢已中断；字符串偏移不等于函数证据。
