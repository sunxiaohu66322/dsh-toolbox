# 项目导航（dsh-project-navigation）

长期项目的**状态总线**：每个项目一份可机读的进度记录（目标 / 版本 / 阶段 / 阻塞 / 下一步 / 变更历史），
本机只读写内部真源，对外只发布筛选过的只读快照。

- 本机：`http://127.0.0.1:9180`
- 公网：`https://nav.1319766413.lifestyle`（cloudflared 隧道，只读）
- 技术栈：Python 3 **零第三方依赖**（标准库 `http.server`）+ Vite/React 可视化原型（`web/`）
- 存储：JSON 快照 + `data/public/`（公开面），内部真源 `graph.db` 不随仓库发布

---

## 目录

```
服务器.py              主服务：只读对外 + 内部同步（端口 9180）
导航库.py              项目库读写（目标/版本/阶段/阻塞/下一步）
导航API.py             公开 API 与网页渲染
导航日志.py            导航日志
公网发布.py            公网前缀发布 / 撤销 / 列表 / 体检
发布助手.py            发布流程辅助
运维.py                启停 / 自愈 / 健康检查
主线保护.py            主线保护闸门
分析包.py              项目资料打包
生成项目说明书.py       生成给人看的说明书
资料库.py / 资料发布.py  资料库与资料发布
同步.py                与 101 节点的同步
初始化项目.py           建库
报告.py                批次报告生成
挂载任务.py / 更新进度.py / 迁移_*.py  运维脚本
_*.py                  一次性探测 / 验证 / 发布脚本（保留作证据）
web/                   可视化原型（Vite + React 19 + @xyflow/react）
tests/p0_acceptance.py P0 验收
报告/                   各批次评估报告（架构、验收、排障）
*.md                   设计文档与协议（PROJECT_NAVIGATION_SYSTEM.md 是总纲）
manifests/             inventory.json + file-hashes.json
```

## 怎么跑

```powershell
cd 项目导航
python 服务器.py            # 默认 127.0.0.1:9180
curl http://127.0.0.1:9180/health
```

前端原型：

```powershell
cd web
pnpm install     # 或 npm install
pnpm dev         # vite
pnpm build
```

## 公开接口

```
GET /health
GET /api/public/projects
GET /api/public/projects/{id}
GET /api/public/projects/{id}/{status|roadmap|history|digest|docs}
GET /p/{slug}
GET /ui/a   GET /ui/b        # 双视图：已校准 / 候选
```

内部写入 `POST /api/internal/sync` **必须带 Bearer token**；token 不进仓库
（`配置.example.json` 里是 `<REDACTED>` 占位）。

## 恢复

```powershell
pwsh -File recovery/restore.ps1 -TargetRoot D:\restore-project-navigation
```

恢复后需要自己做两件事：把 `配置.example.json` 复制成 `配置.json` 并填 `sync_token`；
隧道凭据（`data/tunnel_token.txt`、`data/cfd/`）**不在仓库里**，需重新 `cloudflared tunnel login`。

## 不进仓库的东西（以及为什么）

| 排除项 | 原因 |
|---|---|
| `bin/cloudflared.exe`（55 MB） | 二进制，官方可直接下 |
| `data/tunnel_token.txt` / `data/cfd/` | **隧道凭据**，等价密钥 |
| `配置.json` 里的 `sync_token` | **密钥**，仓库里只留脱敏后的 `配置.example.json` |
| `data/public/*.json`（601 个快照） | 自动生成的发布产物，可由内部真源重建（仅保留 `index.json`） |
| `_flow_audit/`（219 MB）、`_分析包/`（61 MB） | 审计与打包的中间产物 |
| `logs/`、`web/dist/`、`web/node_modules/`、`__pycache__/`、`*.bak-*` | 运行时与构建产物、改前副本 |
