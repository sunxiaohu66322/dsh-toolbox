# DSH 工具箱（dsh-toolbox）

本机自己写的**小工具**合集。一个仓库装多个工具，不再一个工具一个仓 —— 免得仓库列表被小东西铺满。

| 目录 | 是什么 | 怎么跑 |
|---|---|---|
| `local-service-center/` | 本地服务控制中心 v1.6.0：本机服务启停 / 端口门牌 / 资产台账（PyQt6） | `pythonw run.pyw` |
| `project-navigation/` | 项目导航 9180：长期项目状态总线（Python 标准库 + Vite/React 原型） | `python 服务器.py` |

## 约定

- 每个工具是**自包含**的子目录，各自带 README / 依赖说明。
- 新增工具 = 在根下加一个目录，不改别的。
- 仓库只收源码与必需数据；`node_modules`、`.venv`、`dist`、构建产物、密钥一律不进。
- 大项目（上货台 / YTX / 抖音 KB）**不在这个仓库**，它们各有独立仓库。

## 历史

- 2026-11-30：`dsh-local-service-center`、`dsh-project-navigation` 分别建仓
- 2026-12-04：合并进本仓库（两个旧仓保留历史，不再更新）
