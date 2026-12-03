# CHANGELOG

## [v1.0] 2026-11-30 —— 首次纳入 GitHub 私有备份

### 改了什么
建立 `dsh-project-navigation` 私有仓库，纳入本机 `项目导航` 项目的源码、设计文档与批次报告：

- 主服务与库：`服务器.py`（106 KB）、`导航库.py`、`导航API.py`、`导航日志.py`
- 发布与运维：`公网发布.py`、`发布助手.py`、`运维.py`、`主线保护.py`、`同步.py`、`资料库.py`、`资料发布.py`
- 分析与生成：`分析包.py`、`生成项目说明书.py`、`报告.py`、`初始化项目.py`
- 迁移与挂载：`迁移_v1.py`、`迁移_guard.py`、`挂载任务.py`、`更新进度.py`
- 一次性探测脚本 `_*.py`（保留作证据，说明当时怎么验的）
- 设计文档：`PROJECT_NAVIGATION_SYSTEM.md`（总纲）、`CHATGPT_NAVIGATOR_PROTOCOL.md`、
  `AI总指挥协议_V1/V3.md`、`NAV_CURRENT_STATE.md`、`V3_PHASE1_PLAN.md` 等 12 份
- `web/`：Vite + React 19 + @xyflow/react 可视化原型（源码，不含 dist / node_modules）
- `tests/p0_acceptance.py`、`报告/`（18 篇批次报告）

### 为什么
这是长期项目的状态总线（本机 9180 / 公网只读），源码散在一个大目录里，
只在本机存在等于一次误清理就没了。

### 影响范围
**只读**。源目录未写入/删除/移动。
`配置.json` 含 `sync_token` → 入库为脱敏的 `配置.example.json`（`<REDACTED>`）。
隧道凭据 `data/tunnel_token.txt`、`data/cfd/` **未入库**。

### 验证结果
- 126 个文件、1.82 MB，逐文件 sha256 落盘
- 提交前密钥扫描：124 个文本文件，命中 0 条
- 克隆 + 隔离恢复 + 指纹校验：见 `manifests/`

### 回滚方式
删除远端仓库即可，本地项目不受影响。

---

## 不进库的东西

`bin/cloudflared.exe`（55 MB 二进制）、`data/public/*.json`（601 个发布快照，只留 `index.json`）、
`_flow_audit/`（219 MB）、`_分析包/`（61 MB）、`logs/`、`web/dist`、`web/node_modules`、`*.bak-*`。
