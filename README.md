# HStool

已从原移植工作区独立迁出，当前为本地整理版本，尚未公开发布或完成许可证审计。

- `tools/HStool/`：离线归档、shader、兼容检查与隔离存档工具。
- `tools/cd_plugin/`：macOS运行期插件源码和启动器。
- `benchmarks/`：通用Metal 4/HUD探针和内存计账测试。
- `tools/HStool/fp32_fma_bench.m`、`fp16_fma_bench.m`：通用浮点吞吐测试，沿用原位置避免破坏引用。
- `tests/`：不依赖游戏资产的合成测试。
- `docs/`：历史研究文档；其中旧路径、旧版本地址和已删除产物不能当现行用法。
- `private/`：仅本地迁移凭证、原始日志、旧分析及系统派生产物；已加入忽略，**不得发布**。

## 离线工具

需要Python3.10+。在本目录执行：

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r tools/HStool/requirements.txt
.venv/bin/python -m tools.HStool --help
PYTHONPATH=tests:. .venv/bin/python -m unittest discover -s tests -p 'test_*.py'
```

## 插件与测试

```sh
bash tools/cd_plugin/build.sh
python3 tools/cd_plugin/test_fix_upscale_cap.py
```

游戏已卸载，研究shader包和自动曝光补丁资源已按用户要求删除；现有启动器默认的
资源路径只是约定，不代表资源存在。不自动下载、重建或部署游戏资源，不宣称当前
版本已完成新的游戏验收。独立GPU/LLDB测试需单独显式执行。

本次迁出未复制原仓库的Git历史、证书或玩家存档，也未初始化Git、提交或推送。
发布前仍需审计第三方授权、本机路径、私有API依赖与历史文档隐私；暂不替整仓指定许可证。
