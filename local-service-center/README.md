# 本地服务控制中心（dsh-local-service-center）

Windows 桌面小工具：把散落在各个端口上的本地服务（拆书看板、知识库总控台、任务图谱、换脸服务……）
集中到一张列表里 —— 一眼看清谁在跑、谁挂了，一键启动 / 停止 / 重启。

**全部数据保存在本机 `data\`，不联网、不上传。**

- 版本：**1.6.0**（`app/paths.py` 的 `APP_VERSION`）
- 技术栈：Python 3.13 + PyQt6 + psutil，打包用 PyInstaller
- 本仓库：**源码与数据的版本库**，不含 exe / venv / 构建中间产物

---

## 目录

```
app/                     源码
  paths.py               路径与全局常量（APP_VERSION 在这里）
  store.py               数据存取（services.json / domains.json / 台账）
  scanner.py             端口与进程扫描
  control.py             启停/重启服务的执行层
  domains.py             域名台账
  doorplate.py           「端口门牌」协议（llms.txt / 中央登记处）
  dshwatch.py            DSH 进程与状态观察
  nowin.py               无窗启动（防黑框）
  svcmap.py / ports.py   服务映射与端口工具
  assets.py              资产台账
  ui/                    PyQt6 界面
data/                    运行数据（本机真实台账，已脱敏）
  services.json          服务登记（主数据库）
  domains.json           域名台账
  端口占用台账.json       端口占用快照
  discovered_meta.json   自动发现的元数据
  runtime.json / settings.json / ports_reserved.json
  assets/                资产台账数据 + 历史文档快照
docs/                    界面文档与截图
run.pyw                  源码版入口（双击不弹黑框）
每日刷新.py / 巡检无窗.py  计划任务用脚本
seed_registry.py         初始登记
tests_selftest.py        自检
本地服务控制中心.spec      PyInstaller 打包配置
说明.md                  完整使用说明（先读这个）
manifests/               inventory.json + file-hashes.json
```

## 怎么跑

```powershell
# 1) 依赖
pip install PyQt6 psutil
# 2) 源码运行（无控制台窗口）
pythonw run.pyw
#    或  python run.pyw
```

打包：

```powershell
pyinstaller 本地服务控制中心.spec
# 产物在 dist\本地服务控制中心\ —— 构建产物不入库
```

## 数据结构（`data/`）

见 `SCHEMA.md`。所有文件都是 UTF-8 JSON，无外部数据库依赖。

## 恢复

```powershell
pwsh -File recovery/restore.ps1 -TargetRoot D:\restore-local-service-center
```

脚本只复制、不删除、不覆盖已有文件。恢复后 `data/` 里的台账指向的是**原来那台机器的路径**，
换机器需要重新跑一次「全量扫描」。

## 不进仓库的东西

- `dist/`、`build/`、`.venv/`、`__pycache__/`
- `data/backups/`、`data/exports/`、`data/logs/`、`data/screenshots/`、`data/tmp/`
- `*.bak-*` 改前副本
- `data/assets/docs/` 里的历史文档**已做凭据脱敏**（`sk-…`、`API_KEY=…`、`token` 值一律替换为 `<REDACTED>`）
