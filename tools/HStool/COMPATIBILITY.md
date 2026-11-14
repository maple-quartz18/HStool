# 构建兼容检查

## 2.05.00更新核验（2026-11-14）

官方更新说明：<https://crimsondesert.pearlabyss.com/en-US/News/Notice/Detail?_boardNo=157>
（2026-11-13发布；Steam Mac已推送，新增Mac DLC购买/下载支持）。

本机当前实物身份：Steam build `26636972`，bundle `1.0.35`/`466`，主程序SHA256
`8b1ecedb4bb4c5a8f728acfbd6c8e6e3d1c4b67c5fc82a35bdaa0f4b7148068e`。
这是本轮本地核验身份，不把bundle版本强当游戏营销版本，也不声称所有2.05安装都同SHA。

已通过：
- 34个PAMT的CRC/布局/PAZ存在性、pathc结构及PAPGT无修改重拼/索引CRC链。
- pathc：311,717条、666共享头；PAPGT：compact，39组，34份索引吻合、5组未安装。
- 指定0017索引的29,579条`.paair`无修改往返；238条具名根绑定走独立grammar。
- shader主库清点29,341条、10,715个去重库，8库分层抽样AIR解码；不是全库AIR验证。

当前未发现需要修改PAMT/VFS/PA AIR封装解析的变化，保留现有严格校验。
没有读取玩家存档；合成存档测试通过不等于2.05真实读档/编辑验收。
本机没有`dlc/`子树，以上不覆盖另行购买/安装的DLC包，不承诺DLC数据表兼容。
主程序和0017索引SHA均已变化；旧地址ledger、旧shader输出/断点恢复目录不得直接复用。
本次不修改cd_plugin、生产shader包、游戏文件或存档。

## 使用

需要Python3.10+及`requirements.txt`依赖。系统Python3.9不支持本工具。
原研究隔离环境已清理。请在项目根目录创建`.venv`并安装依赖：

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r tools/HStool/requirements.txt
.venv/bin/python -m tools.HStool doctor \
  "/path/to/Crimson Desert/packages" \
  --jobs 8 --report build/hstool-build-check.json
```

`--report`写全新JSON，记录主程序/索引SHA、Steam build和逐组校验结果；拒绝已有输出，
拒绝把报告写进packages或app。该模式不扫描存档、不调用游戏API、不写归档。
不指定`--report`时保留原doctor文本输出。

新环境可自行创建venv，再执行：

```sh
python -m pip install -r tools/HStool/requirements.txt
```

批量shader分析/往返在起worker前检查实际需要的LZ4/ChaCha依赖；缺包直接报环境错误，
不再生成大量伪“资产解析失败”记录。
