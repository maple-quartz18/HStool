# 轻量fast-math模式（2026-11-10）

**后续更新**：默认已切到10,261库全阶段包，详见`cd-all-shader-fastmath-20261110.md`；
下文810库数字为历史记录，轻量/完整模式的设计边界仍适用。

用户要求把日常fast-math与完整取证拆开。`run.sh`默认仍启用810库替换，
**不再自动设置CD_TEXPROBE=1**。只在显式CD_TEXPROBE=1时启用完整诊断。

轻量模式：
- 保留按镜像元数据扫描/延迟挂钩纪律，仅挂newLibraryWithData哈希替换入口。
- 保留替换/缺失/损坏/Metal拒绝的限流日志，正常析构输出fast-math汇总。
- 不挂buffer/heap/tensor/residency统计，不挂pipeline/source-library计时，
  不做类方法诊断dump，不启动10秒资源快照线程，不启动曝光纹理回读线程。
- library data hook跳过完整探针计时与计数/捕获；哈希与首次替换读取开销仍存在，
  不宣称零开销。扫描线程与已有键鼠保护也不等于零成本。
- 显式HiDPI/FI继续独立生效：仅按需要挂layer、FI描述符与FI输出纹理改写。
  FI纹理hook不采集资源统计；auto模式保留必要drawable尺寸跟踪。
- 未主动支持轻量模式的曝光覆盖；需要该取证功能仍用完整探针。

用法：

```sh
# 日常：810库fast默认开、完整取证默认关
tools/cd_plugin/run.sh
# 完整取证（包括曝光回读、周期统计）
CD_TEXPROBE=1 tools/cd_plugin/run.sh
# 关闭fast-math，不开启完整探针
CD_FORCE_FAST_MATH=0 tools/cd_plugin/run.sh
```

若shell已export CD_TEXPROBE=1，需显式CD_TEXPROBE=0或unset，不能仅省略命令前缀。
不改变HUD、键鼠保护及HiDPI/FI各自的默认设置。

构建/adhoc签名通过，独立宿主三种模式测试通过：
1. light：替换+PSO成功；无资源report、exposure readback和classdump。
2. full：替换+PSO成功，完整report仍存在。
3. 两者关闭且保护关闭：PSO成功，无插件日志。
证据 `build/cd-fastmath-runtime-smoke/lightweight-tests.json` 及对应模式日志。
游戏内轻量模式需重启后验证；未声称测得具体FPS改善。
