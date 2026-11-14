# HStool

**面向《赤血沙漠》原生Mac版的离线研究与运行期辅助工具集。**

从包体检查、shader分析到存档副本编辑，HStool尝试把零散的研究脚本整理成可复用、
可验证的工具。项目同时包含macOS运行期插件，以及独立的Metal性能测试与诊断程序。

> 中文README草案。项目为非官方工具，不附带游戏资产；发布与许可证审计尚未完成。

## 能做什么

### HStool · 离线工具

- **包体读取**：浏览、筛选和提取PAMT／PAZ条目。
- **完整性检查**：检查索引CRC、布局闭合、纹理注册表和包组引用关系。
- **Shader研究**：清点`.paair`、检查Metal库中的AIR，并进行受控的离线重建与打包。
- **数据关联**：只读分析封印神器的物品、使用条件与任务关系。
- **存档副本工具**：验证SAVE／PARC结构、重编码隔离副本，修改已有普通／褪色阿比斯神器数量。

### cd_plugin · macOS运行期辅助

- 基于内容哈希的shader库替换。
- MetalFX曝光修复与可选帧生成输出尺寸调整。
- 最终drawable获取节奏限速、输入失焦保护及Metal HUD抖动周期统计修正。
- 可选资源、shader加载和管线编译诊断。

这些功能来自特定版本的研究与测试，并不代表所有选项在所有游戏／系统版本上均可用。

### Metal测试与诊断

- 普通FP32／FP16 FMA吞吐测试。
- Metal 4最小渲染、command allocator及HUD探针。
- Metal资源分配与进程内存计账实验。

**吞吐测试结果不是游戏帧率，资源分配量也不等于实际常驻内存。**

## 快速开始

### 环境准备

离线Python工具需要 **Python 3.10或更新版本**。Apple系统自带的Python 3.9不受支持。

在项目根目录执行：

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r tools/HStool/requirements.txt
.venv/bin/python -m tools.HStool --help
```

使用下面的占位路径时，请替换为自己合法安装的游戏目录：

```sh
GAME="/path/to/Crimson Desert"
```

### 检查游戏包体

```sh
# 文本自检
.venv/bin/python -m tools.HStool doctor "$GAME/packages"

# 多核检查，输出包含构建身份与SHA的全新JSON报告
.venv/bin/python -m tools.HStool doctor "$GAME/packages" \
  --jobs 8 --report ./compatibility-report.json
```

### 浏览与提取

```sh
# 列出匹配条目
.venv/bin/python -m tools.HStool archive list \
  "$GAME/packages/0000/0.pamt" --filter '*.xml'

# 批量提取匹配条目
.venv/bin/python -m tools.HStool archive unpack \
  "$GAME/packages/0000/0.pamt" --filter '*.xml' \
  --jobs 8 --output ./extracted
```

仅在可信归档上使用提取命令，并指定独立输出目录。

### 分析Shader

```sh
.venv/bin/python -m tools.HStool shader analyze \
  "$GAME/packages/0017/0.pamt" \
  --out ./shader-report --sample 8 --jobs 8

.venv/bin/python -m tools.HStool shader inspect --help
```

AIR解码和重建可能还需要LLVM、Xcode或相应Metal开发工具。输出目录应使用新目录；
输入身份变化后，不应把旧检查点强行用于续跑。

### 检查存档副本

```sh
.venv/bin/python -m tools.HStool save check ./copied-slot/save.save
.venv/bin/python -m tools.HStool save set-artifacts --help
```

编辑工具仅接受隔离的完整槽位副本，不自动写回真实槽位。结构校验通过不等于游戏
读档、奖励或玩法语义正确；使用前请自行保留原始备份。

## 构建运行期插件

需要macOS、Xcode开发工具及相应SDK：

```sh
bash tools/cd_plugin/build.sh
bash tools/cd_plugin/run.sh --help
```

**源码仓库不附带运行期shader替换包或MetalFX补丁库。** 启动器中的默认资源路径
不代表对应资源存在；缺少资源时，应先关闭相关功能或提供经过验证的资源。
历史启动命令不能直接当作新版本的推荐配置。

## 项目结构

```text
tools/HStool/       离线工具与统一CLI
tools/cd_plugin/    macOS插件、启动器与诊断源码
benchmarks/        通用Metal测试与探针
tests/             合成测试
docs/              格式与历史研究文档
```

FMA测试源码暂保留在`tools/HStool/fp32_fma_bench.m`和`fp16_fma_bench.m`。
本地`private/`目录不属于发布内容，不得提交原始日志、系统派生产物或迁移凭证。

## 测试

```sh
PYTHONPATH=tests:. .venv/bin/python -m unittest discover -s tests -p 'test_*.py'
.venv/bin/python tools/cd_plugin/test_fix_upscale_cap.py
```

上述命令运行合成测试与启动器stub测试，不启动游戏。
独立GPU负载、LLDB宿主和运行期验证需要分别显式执行，不包含在这组命令里。

## 兼容性与边界

- 本机2.05构建的包体结构检查及`.paair`无修改往返已通过，详见[兼容说明](tools/HStool/COMPATIBILITY.md)。
- 这不构成对所有2.05构建、DLC、存档编辑或运行期插件的兼容承诺。
- 游戏更新后，旧二进制地址、shader哈希和布局假设必须重新核对。
- 未提供通用PAPGT签名生成／绕过能力，也不把离线打包成功等同于游戏接受。
- 历史文档可能包含已删除的实验与旧路径；当前CLI帮助和源码为功能入口依据。

## 贡献与许可

欢迎报告可复现的问题、补充格式证据和增加合成测试。
提交问题时请提供工具命令、Python／系统版本和脱敏后的错误信息，**不要上传游戏
资产、提取shader、存档、证书或个人日志**。

许可证及第三方声明仍在审计，暂未指定整仓许可证。项目不隶属于Pearl Abyss或Apple，
相关商标与资产归各自权利人所有。
