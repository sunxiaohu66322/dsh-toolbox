# 端口管理器 (Port Registry)

**分类**: 服务Agent  |  **主机**: linux (192.168.0.101)  |  **状态**: active
**路径**: `/home/simon/SimonApp/port-registry/`
**端口**: 18801 (Web UI + API)
**systemd**: `port-manager.service` (enabled, auto-restart)

---

## 一、项目背景与痛点

多服务部署在同一台Linux服务器上，端口分配靠人工记忆，经常出现：
- 两个服务抢同一个端口，后启动的失败
- 新服务上线不知道哪些端口已被占用
- 端口冲突排查困难，没有统一登记簿
- 防火墙规则与实际服务不匹配

**解决目标**: 统一端口登记、自动检测冲突、防火墙白名单联动。

---

## 二、解决方案

### 架构

```
                    ┌──────────────────────┐
                    │   Web UI (18801)     │  ← 浏览器管理界面
                    │   server.js          │
                    └──────┬───────────────┘
                           │
              ┌────────────┼────────────┐
              │            │            │
        ┌─────┴─────┐ ┌───┴───┐ ┌──────┴──────┐
        │ ports.json │ │ ss扫描 │ │ SQLite(WAL) │  ← 三重数据源
        │ 71条登记   │ │ 实时   │ │ 原子事务    │
        └───────────┘ └───────┘ └─────────────┘
              │
        ┌─────┴─────┐
        │ nftables   │  ← port-guard.sh 自动同步白名单
        │ 白名单防火墙│
        └───────────┘
```

### 核心能力
1. **端口登记** — 所有服务启动前必须登记，防止冲突
2. **自动分配** — `alloc-port next` 自动找下一个可用端口
3. **实时检测** — 用 `ss -tlnp` 扫描系统实际监听状态
4. **防火墙联动** — nftables白名单，未登记端口外部不可达
5. **强制模式** — Token认证，防止未授权注册
6. **漂移检测** — drift-scan.js 定期对比登记 vs 实际

---

## 三、配置步骤

### 安装依赖
```bash
cd /home/simon/SimonApp/port-registry
npm install  # better-sqlite3 (可选)
```

### systemd 服务
```bash
sudo tee /etc/systemd/system/port-manager.service << "EOF"
[Unit]
Description=Port Manager - Port allocation and registry service
After=network.target

[Service]
Type=simple
User=simon
Group=simon
WorkingDirectory=/home/simon/SimonApp/port-registry
ExecStart=/usr/bin/node /home/simon/SimonApp/port-registry/server.js
Restart=always
RestartSec=5
Environment=NODE_ENV=production

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now port-manager.service
```

### CLI 工具安装
```bash
# 将 alloc-port 加入 PATH
sudo ln -sf /home/simon/SimonApp/port-registry/bin/alloc-port /usr/local/bin/alloc-port
```

### nftables 防火墙
```bash
# 手动同步白名单
sudo bash /home/simon/SimonApp/port-registry/port-guard.sh sync

# 定时器自动同步（每5分钟）
sudo systemctl enable --now port-guard-sync.timer
```

---

## 四、核心源码

核心文件 server.js (87KB) 包含：
- HTTP 服务器 (port 18801)
- 端口注册/注销/分配 API
- Web UI 渲染（深色主题，中文界面）
- ss 端口扫描（带5分钟缓存）
- Token 认证系统
- 后台自动刷新（每5分钟）
- 单例锁防重复启动

完整源码见 `port-registry_src/` 目录。

### 关键 API 端点

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/` | Web UI 首页 |
| GET | `/health` | 健康检查 |
| GET | `/ports` | 获取所有已注册端口 |
| GET | `/check/:port` | 检查单个端口状态 |
| POST | `/register` | 注册端口（需Token） |
| POST | `/unregister` | 注销端口（需Token） |
| POST | `/allocate` | 分配端口 |
| POST | `/api/alloc-next` | 自动分配下一个可用端口 |
| POST | `/api/scan` | 实时扫描系统端口 |
| POST | `/api/apply-scan` | 将扫描结果写入注册表 |
| POST | `/claim` | 认领端口 |
| POST | `/release` | 释放端口 |
| POST | `/api/toggle-pin` | 置顶/取消置顶 |
| POST | `/api/enforce` | 强制模式管理 |

---

## 五、工具/API说明

### alloc-port CLI
```bash
alloc-port next "服务名"           # 自动分配下一个可用端口
alloc-port claim 3000 "服务名"     # 申请指定端口
alloc-port check 3000              # 检查端口是否可用
alloc-port release 3000            # 释放端口
```

### svc-start 服务启动脚本
```bash
# 固定端口启动
svc-start "我的服务" 8090 python3 server.py

# 自动分配端口启动
svc-start auto 30000 "我的服务" node app.js
```

### drift-scan 漂移检测
```bash
node bin/drift-scan.js             # 对比登记 vs 实际监听
bash bin/drift-scan-wrapper.sh     # 带日志的包装脚本
```

### Token 管理
```bash
# 查看当前Token
cat /home/simon/SimonApp/port-registry/.api-tokens.json

# Token文件位置
/home/simon/SimonApp/port-registry/.api-tokens.json

# 强制模式状态
cat /home/simon/SimonApp/port-registry/.enforce-mode
```

---

## 六、重建清单（灾难恢复）

### 1. 恢复源码
```bash
mkdir -p /home/simon/SimonApp/port-registry
# 从归档源码包复制所有文件
cp port-registry_src/* /home/simon/SimonApp/port-registry/
```

### 2. 安装依赖
```bash
cd /home/simon/SimonApp/port-registry
npm install
```

### 3. 创建 systemd 服务
```bash
# 复制 service 文件（见第三节）
sudo systemctl daemon-reload
sudo systemctl enable --now port-manager.service
```

### 4. 恢复端口数据
```bash
# ports.json 包含所有已注册端口，是核心数据
# 如果丢失，需要手动重新注册或从备份恢复
curl -s http://localhost:18801/ports | python3 -m json.tool
```

### 5. 恢复防火墙
```bash
sudo bash /home/simon/SimonApp/port-registry/port-guard.sh sync
```

### 6. 验证
```bash
# 健康检查
curl http://localhost:18801/health

# 端口列表
curl http://localhost:18801/ports | python3 -m json.tool

# Web UI
curl http://localhost:18801/ | head -5
```

---

## 七、踩坑记录

### 1. Ghost Socket 导致重启失败
**现象**: 服务重启时 EADDRINUSE，但 ss 看不到占用进程
**原因**: 旧进程退出后 socket 处于 TIME_WAIT 状态
**解决**: server.js 启动前自动检测 ghost socket，单例锁文件 .bootstrap.lock

### 2. ss 缓存导致状态不准
**现象**: 端口已释放但管理器仍显示"运行中"
**原因**: ss 结果缓存5分钟，期间状态不更新
**解决**: 写操作时主动清除缓存 `_ssCache = null; _ssCacheTime = 0;`

### 3. nftables 规则不同步
**现象**: 新注册端口外部无法访问
**原因**: nftables 白名单未更新
**解决**: port-guard-sync.timer 每5分钟自动同步，或手动 `sudo bash port-guard.sh sync`

### 4. enforce 模式下 CLI 报 401
**现象**: alloc-port 命令返回 Unauthorized
**原因**: enforce 模式开启但 Token 未传递
**解决**: 确保 PORT_REGISTRY_TOKEN 环境变量或脚本内嵌 Token

### 5. 旧版 FastAPI port_manager 冲突
**现象**: 两个端口管理器同时存在
**原因**: 早期用 Python/FastAPI 写的版本未清理
**解决**: 已删除旧版 `/home/simon/port_manager/`，只保留 Node.js 版

---

## 八、版本历史

| 日期 | 版本 | 说明 |
|------|------|------|
| 2026-03-27 | v0.1 | 初始版本，shell脚本 + port-registry.txt |
| 2026-04-17 | v1.0 | Node.js server.js，Web UI，ports.json |
| 2026-04-19 | v1.5 | FastAPI Python版（已废弃） |
| 2026-04-23 | v2.0 | Token认证，漂移检测，nftables联动 |
| 2026-05-09 | v2.5 | SQLite WAL，alloc-next原子分配 |
| 2026-06-08 | v3.0 | 当前版本，71端口注册，强制模式，5分钟自动刷新 |
