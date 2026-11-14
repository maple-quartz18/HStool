# Crimson Desert fast-math阶段收口（2026-11-10）

用户确认阶段收口；本次只更新文档，**不重建/删除替换包，不更改默认配置，不重启游戏**。

## 当前状态与回退

`tools/cd_plugin/run.sh`默认`CD_FORCE_FAST_MATH=1`、轻量模式，使用
`build/cd-fastmath-all-stages-20261110/`（manifest **10,261项**）。完整资源探针和
`CD_SHADER_TRACE`仍是独立显式开关；fast-math不等于FP16/FP8改写。

```sh
# 完全回原库；重启生效
CD_FORCE_FAST_MATH=0 tools/cd_plugin/run.sh
# 或回保留的旧971库实验包；重启生效
CD_FAST_MATH_DIR="$PWD/build/cd-fastmath-merged971-20261110" tools/cd_plugin/run.sh
```

运行时按原MTLB SHA匹配、验证替换文件的SHA/尺寸，缓存替换数据；缺失/损坏或Metal加载
拒绝走原路径并留日志。**之后的PSO失败、渲染异常、模拟状态问题或崩溃不能保证自动
回退**；退出后关闭开关重启才是明确回退。不要为消警告跳过工作或改游戏资产。

## 结果与已知边界

- 离线清点10,605唯一库；当前10,261项中**10,260项control/fast AIR文本不同**，
  1项`default.metallib`完全相同。额外343项未打包且相同；1个AIR2.5原批未有成对结果。
  包括compute、vertex、fragment、object、mesh和多模块，但不宣称全部运行时shader覆盖。
- PID21217游戏内用户反馈：主菜单/读档/画面正常，缓存预热后流畅度很好；日志至少
  **50,000次成功库加载替换**，没有fast-math fallback记录。次数含重复调用；无退出最终
  summary、无受控FPS/GPU耗时A/B，不声称确定提升幅度或所有PSO均正常。
- 用户允许精度降低、不要求全面数值正确性验证；**不等于已证明模拟状态、存档或全部
  场景安全**。图形PSO没有完整离线验证，function constants依游戏实际参数特化。
- PID24573定向取证：3次源码编译均由Metal HUD发起；游戏自身`default.metallib`通过file
  加载，22模块control/fast AIR相同，定点file替换试验通过但未部署；MetalFX/MPS文件
  保持不动。此观察受50ms启动空窗和已覆盖场景限制。
- 237条无独立MTLB的type-2条目内容/用途尚未完全解释；有稳定尾部结构，不能假定均为
  shader或已覆盖。留作未来研究，不是本阶段继续执行项。
- 计数规则已修复：已有fast不再计为新增改写；空变化库不应因计数误判加入未来新包。
  当前包中这唯一零变化项保留不动；游戏目前以file入口加载它，移除无已证明收益。

## 证据入口

- 扩覆盖、实际日志：`docs/cd-all-shader-fastmath-20261110.md`
- 全量复核与计数测试：`docs/cd-fastmath-full-audit-20261110.md`
- 运行时入口与type-2：`docs/cd-shader-runtime-gaps-20261110.md`
- 关闭/回退由启动环境控制，不修改游戏数据；不清理历史证据。

后续若用户另行要求性能优化，按照`AGENTS.md` §9.18的无光追/低精度研究另开任务；
不要把尚无受控测量的主观反馈写成确定的fast-math增益。
