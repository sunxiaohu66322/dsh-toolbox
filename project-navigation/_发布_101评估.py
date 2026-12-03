# -*- coding: utf-8 -*-
"""生成并发布《101 迁移评估报告》。仅调查与设计，不做任何迁移。"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import 报告 as R  # noqa: E402

BODY = r"""
## 一、结论先行

**技术上完全可行，数据体量小得惊人，但有三处必须先解决，否则搬过去会「看起来正常、实际丢数据」。**

| 项 | 实测 |
|:--|:--|
| 需要迁移的导航数据总量 | **约 6.4 MB**（不含 cloudflared.exe 的 52.77 MB，那个不用搬） |
| 101 是否已具备运行条件 | 已经具备：Ubuntu 24.04 + Python 3.12.3 + SQLite 3.45.1 + systemd + cloudflared 都在 |
| 端口冲突 | 无。9180 与 9134 在 101 上都空闲（8791 被记忆管家占用，不冲突） |
| 101 网络 | 静态 IP，两份 netplan 都是静态，**无 DHCP 漂移风险** |
| 主要风险 | 内存偏紧、`/mnt` 自动挂载导致启动顺序陷阱、两条独立隧道的域名切换 |

---

## 二、101 当前真实环境（全部实测）

### 2.1 硬件与系统

```
发行版   Ubuntu 24.04.4 LTS (Noble), kernel 6.8.0-134-generic, x86_64
CPU      Intel Core i5-4590 @ 3.30GHz, 4 核 4 线程
内存     15 GiB 总量 / 已用 7.9 GiB / 可用 7.6 GiB
         交换 4.0 GiB / 已用 3.5 GiB  ← 注意，swap 已用掉 87%
磁盘     /                  ext4 107G  已用 55G  剩 48G (54%)
         /mnt/court_storage ext4 458G  已用 257G 剩 178G (60%)
         /mnt/court_archive ext4 229G  已用 123G 剩 95G (57%)
负载     1.04 / 1.19 / 0.98（4 核，中等）
内存压力 some avg10=0.23 full avg10=0.23（轻微）
运行时长 103 天
```

### 2.2 磁盘实测吞吐

```
根分区 /              200 MiB 顺序写  144 MB/s
/mnt/court_storage    200 MiB 顺序写   87 MB/s
```

两者都远高于导航服务需求（导航库仅 0.5 MB，SQLite 写入是毫秒级小块）。

### 2.3 已安装组件

| 组件 | 状态 |
|:--|:--|
| Docker / podman | 已装（docker.service 运行中） |
| Nginx | 已装，运行中，已配置 6 个站点（8092 / 9124 / 80 / 3002 / 3004 / 8099） |
| Python | 3.12.3，`http.server` 标准库可用 |
| SQLite | 3.45.1 |
| Node / npm | 已装 |
| rsync | 已装 |
| cloudflared | 2026.5.1（**已在跑，见 2.6**） |

### 2.4 已在运行的相关服务

```
memory-steward-api.service   8791  ← 记忆管家 API（pid 3792574，已跑 6 天，RSS 1.38 GB）
memory-worker.service                ← /home/simon/SimonApp/workspace/run_worker.py
memory-gateway.service       18040   ← uvicorn hermes_gateway
unified-memory.service               ← /mnt/court_storage/unified-memory/server.py
hermes-* (7 个) / sentinel-* (5 个) / novel-* (2) / plotpilot-backend / ollama / nginx
```

### 2.5 记忆管家的实际位置

```
API 代码   /home/simon/.hermes/memory-hub/hub_api.py
数据主体   /mnt/court_storage/（shared、simon-home、migrated-from-root、db_backups_hub_turns）
每日备份   /mnt/court_storage/db_backups_hub_turns   共 5.9 GB
           保留最近 3 份，每份 2.09 GB（10-23 / 10-24 / 10-25 各一份）
备份来源   crontab: 30 4 * * * backup_hub_turns.sh
```

**这台机器已经有成熟的备份与定时任务体系**（cron 共 8 条：skillopt 夜间、rag 自动索引、facts_shadow 每 2 小时增量 + 每周日全量、pull_agent_data 每 5 分钟、hub 备份每日）。

### 2.6 关键发现：101 上已经有一条独立隧道

```
cloudflared.service   已 enabled + running，运行 3 个月 11 天
启动方式              tunnel run --token <远程管理型 token>
近期日志              2026-10-25 出现过 QUIC datagram 超时（connIndex=2），自动重连后恢复
版本                  2026.5.1，日志提示可升级到 2026.10.3
```

**Windows 侧是另一条隧道**（同一台机器上以 `tunnel run --token` 启动，二进制在 `项目导航/bin/cloudflared.exe`）。

**这两条是不同的 token → 不同的 Cloudflare 隧道。** 域名 `nav.1319766413.lifestyle` 目前解析到 Windows 那条。
这意味着：**迁移不是「复用现有隧道」，而是「新建一条隧道并切换域名指向」，或者「在 101 现有隧道上加一条 ingress 规则」。** 后者更省，但会动到记忆管家正在用的那条隧道，风险更高。

### 2.7 网络与权限

```
地址      192.168.0.101/24（静态，netplan 01-static.yaml + 50-cloud-init.yaml 均为静态）
网关      192.168.0.1
DNS       8.8.8.8 / 114.114.114.114
出网      cloudflare.com 200（3.24s）、pypi.org 200
SSH       simon@192.168.0.101 免密钥可用；simon 在 sudo 组且 sudo -n 免密
其他组    docker / lxd / libvirt / ollama / kvm
```

### 2.8 已知限制

- **101 访问不到 Windows 的 9180**。原因已查明：`9180` 只绑 `127.0.0.1`，从未对外监听。这不是防火墙问题。
- `/mnt/court_storage` 挂载参数为 `nofail,x-systemd.automount` —— **自动挂载是延迟触发的**，服务若在挂载完成前启动，SQLite 会在根分区上创建空库，造成「服务正常但数据全空」。

---

## 三、现有导航系统依赖图（实测）

```
                    ┌──────────────────────────── Windows 103 ────────────────────────────┐
                    │                                                                      │
  DSH 会话 ─────────┤  项目导航/服务器.py  (9180, 只绑 127.0.0.1)                          │
                    │     ├── 导航库.py  ──→  任务图谱/graph.db        (0.51 MB)           │
                    │     ├── 资料库.py  ──→  项目导航/data/*          (3.96 MB, 388 文件)  │
                    │     │                  资料清单.json / *资料清单.json                │
                    │     ├── 导航API.py ──→  /api/nav/*（docs / guard / session）         │
                    │     └── web/       ──→  /ui/a、/ui/b、/p/<项目>  (1.88 MB)           │
                    │                                                                      │
                    │  同步.py --watch   (每 90 秒比对模板清单 → 发布)                      │
                    │  报告.py           (生成带元数据的报告 → 调资料发布 API)              │
                    │  运维.py           (一键启停三样：9180 / 同步 / cloudflared)          │
                    │                                                                      │
                    │  9134 任务图谱服务 ──→ 同一份 graph.db（读写方之一）                  │
                    │                                                                      │
                    │  cloudflared.exe ──→ 隧道 A ──→ nav.1319766413.lifestyle             │
                    └──────────────────────────────────────────────────────────────────────┘

  ┌──────────────────────── 192.168.0.101（现役记忆管家）────────────────────────┐
  │  8791 memory-steward-api ──→ /mnt/court_storage/ 记忆库                        │
  │  cloudflared.service ──→ 隧道 B（与 A 不同）                                   │
  │  18040 memory-gateway / 其余 20+ 个业务服务                                    │
  │  每日 04:30 备份 hub 库到 /mnt/court_storage/db_backups_hub_turns              │
  └────────────────────────────────────────────────────────────────────────────┘
```

**数据体量（决定迁移成本）**

| 数据 | 大小 | 说明 |
|:--|--:|:--|
| `graph.db` | **0.51 MB** | 项目、任务、路线图、守卫卡、会话绑定全在这里 |
| `项目导航/data/` | **3.96 MB** | 388 个文件：资料正文、图片、快照、队列 |
| `项目导航/web/` | **1.88 MB** | 两份前端 + assets |
| `项目导航/报告/` | **0.03 MB** | 5 份报告 |
| **合计需迁移** | **≈ 6.4 MB** | |
| `bin/cloudflared.exe` | 52.77 MB | **不迁移**（Linux 有自己的二进制） |

---

## 四、建议的新架构

### 4.1 目标形态

```
        ┌──────────────── Windows 103（开发与执行，不变）────────────────┐
        │  DSH 会话 / 代码开发 / 网页原型开发 / 9134 任务图谱（可留可迁）  │
        │  只保留一个动作：向 101 认证上传                                 │
        └───────────────────────────┬────────────────────────────────────┘
                                    │  局域网 HTTP + Bearer token
                                    │  192.168.0.101:9180（新，绑 0.0.0.0 但仅内网可达）
                                    ▼
        ┌──────────────── 192.168.0.101（常驻，24 小时）──────────────────┐
        │  dsh-nav.service (systemd)                                       │
        │    ├── 导航服务      :9180    （原 服务器.py 改造或原样搬）      │
        │    ├── 资料存储      /srv/dsh-nav/data/                          │
        │    ├── 任务库        /srv/dsh-nav/graph.db                       │
        │    └── 同步器        由 systemd timer 触发（替代 --watch 常驻）  │
        │                                                                  │
        │  cloudflared（隧道 C，新建，专用于 nav）                          │
        │    └── nav.1319766413.lifestyle ──→ http://127.0.0.1:9180        │
        │                                                                  │
        │  每日备份 → /mnt/court_storage/db_backups_dsh_nav/               │
        └──────────────────────────────────────────────────────────────────┘
```

### 4.2 为什么这样切

| 决策 | 理由 |
|:--|:--|
| **不用 Docker** | 服务本身只有标准库依赖（`http.server` + `sqlite3`）。塞进容器只会多一层网络与挂载复杂度，且现有 101 上 docker 已跑着别的容器，加容器要处理网段冲突 |
| **用 systemd，不用 cron + 常驻** | 需要在进程崩溃后自动拉起。cron 做不到「进程在跑就不重启、崩了就拉」，systemd `Restart=always` 天然解决 |
| **新建隧道 C，不借用记忆管家的隧道 B** | 隧道 B 承载着用户所有记忆管家流量，改它的 ingress 会一次性影响全部现有业务。新隧道只影响 nav，出问题单独回滚 |
| **9134 暂留 Windows** | 它是本地开发工具，DSH 直接读本地库最快。搬到 101 后每次读都要走网络，反而慢。**除非**要求「Windows 关机时导航仍能显示最新进度」，那才需要迁 |
| **保留全部现有 API 路径** | `/api/public/docs/<id>/text`、`/api/public/projects/<id>/docs`、`/ui/a`、`/ui/b` 一个都不变。ChatGPT 那边已记录的地址继续有效 |

### 4.3 端口与目录规划

```
端口    9180  导航服务（对外经隧道，内网直连供 DSH 上传）
        9181  健康检查专用（只读，只绑 127.0.0.1）
目录    /srv/dsh-nav/            服务代码（属主 root，只读）
        /srv/dsh-nav/data/       资料与快照（属主 dshnav）
        /srv/dsh-nav/graph.db    任务库（属主 dshnav）
        /srv/dsh-nav/logs/       日志（logrotate 管理）
        /mnt/court_storage/db_backups_dsh_nav/   每日备份
用户    dshnav（系统用户，无登录 shell，无 sudo）
```

---

## 五、数据与文件迁移方案

### 5.1 迁移分类

| 类别 | 内容 | 方式 | 停机需求 |
|:--|:--|:--|:--|
| 数据库 | `graph.db` 0.51 MB | `sqlite3 .backup` 热备 → scp → 校验 `integrity_check` | 无（热备安全） |
| 文件 | `data/` 388 文件 3.96 MB | `rsync -avz --checksum` | 无 |
| 前端 | `web/` 1.88 MB | rsync 同上 | 无 |
| 报告 | `报告/` 5 文件 | rsync 同上 | 无 |
| 配置 | `配置.json`（含 token） | **手工重建，不走 rsync** | 无 |
| 清单 | `*资料清单.json` 4 份 | 随 data 一起 | 无 |

### 5.2 详细步骤

```
① Windows 侧热备
   sqlite3 任务图谱/graph.db ".backup graph-migrate-<ts>.db"
   sqlite3 graph-migrate-<ts>.db "PRAGMA integrity_check;"   → 必须 ok
   sha256 记录

② 传输（101 侧接收，不用 root）
   scp graph-migrate-<ts>.db  simon@192.168.0.101:/srv/dsh-nav/
   rsync -avz --checksum 项目导航/data/  simon@192.168.0.101:/srv/dsh-nav/data/
   rsync -avz --checksum 项目导航/web/   simon@192.168.0.101:/srv/dsh-nav/web/
   rsync -avz --checksum 项目导航/报告/  simon@192.168.0.101:/srv/dsh-nav/reports/

③ 101 侧校验（这一步不能省）
   sha256sum 比对两端
   sqlite3 graph.db "PRAGMA integrity_check; SELECT count(*) FROM nodes; SELECT count(*) FROM projects;"
   与 Windows 侧的同样查询逐项对齐
   文件数：388 == 388

④ 配置文件手工重建
   /etc/dsh-nav/config.json  root:root 0640
   内容：host 0.0.0.0、port 9180、sync_token（**新生成，不复用旧值**）、
        public_base_url、domain
   旧 token 作废

⑤ 服务上线
   systemctl enable --now dsh-nav.service
   curl http://127.0.0.1:9180/health   → 期望 ok
   curl -H "Authorization: Bearer <新 token>" http://192.168.0.101:9180/api/...  从 Windows 实测上传

⑥ 公网切换（最后一步，可回滚）
   新建隧道 C → 加 ingress → 在 Cloudflare 把 nav 的 DNS 指到隧道 C
   验证：curl -I https://nav.1319766413.lifestyle/api/public/projects/<PID>/docs
   回滚：DNS 改回隧道 A，Windows 侧服务与隧道 A 保持原样不动
```

### 5.3 回滚方案

**整个迁移期间，Windows 侧的原始数据与服务一行不动、一直可用。** 这是最重要的安全垫：

- 公网切换前：Windows 仍是唯一真相，101 只是影子
- 公网切换后若异常：DNS 改回隧道 A，10 分钟内恢复（Cloudflare 记录传播很快）
- 数据永远不回删：Windows 上的 `graph.db`、`data/` 保留至少 30 天，之后由用户决定

**禁止**：迁移过程中对 Windows 侧数据库做「清理」或「只保留一份」。

---

## 六、安全与权限设计

### 6.1 现状问题（实测发现，必须先修）

| # | 问题 | 严重度 | 说明 |
|:--|:--|:--|:--|
| S1 | `配置.json` 里 `sync_token` **明文** | 高 | 该文件当前就在工作区里，任何能读工作区的东西都能拿到上传密钥 |
| S2 | cloudflared token **明文写在 systemd unit 的 ExecStart** | 中 | `systemctl cat cloudflared` 就能看到；建议迁到 `EnvironmentFile` 且 0600 |
| S3 | 9180 **只绑 127.0.0.1** | 中 | 迁移后 101 需要绑 `0.0.0.0`，但必须配 iptables/nftables 只允许 192.168.0.0/24 |
| S4 | 无速率限制 | 中 | 公开读取接口目前无 QPS 限制，被爬会打满 |

### 6.2 目标权限模型

```
公开读     /api/public/**     无需认证，但限速 30 req/min/IP，只读
上传写     /api/sync/**       Bearer token（新生成，32 字节随机），仅 192.168.0.0/24 可达
管理       /api/nav/**        仅 127.0.0.1（隧道不转发）
健康       /health            仅 127.0.0.1
```

**防火墙（nftables，只放三样）**

```
允许  192.168.0.0/24 → 9180     （DSH 上传）
允许  127.0.0.1 → 9180          （cloudflared 回源）
其余 → DROP
公网不开放 9180；SSH 不暴露公网（继续只走局域网）
```

### 6.3 文件权限

```
/srv/dsh-nav/             root:root   0755   （代码只读）
/srv/dsh-nav/data/        dshnav:dshnav 0750
/srv/dsh-nav/graph.db     dshnav:dshnav 0640
/etc/dsh-nav/config.json  root:root   0640
日志                      dshnav:adm  0640，logrotate 保留 14 天
```

### 6.4 服务账号

新建 `dshnav` 系统用户：`useradd -r -s /usr/sbin/nologin -d /srv/dsh-nav dshnav`，**不进 docker 组、无 sudo**。

---

## 七、运行保障方案

### 7.1 systemd unit 草案

```ini
[Unit]
Description=DSH Navigation Service
After=network-online.target mnt-court\\x2dcourt_storage.mount
RequiresMountsFor=/srv/dsh-nav
StartLimitIntervalSec=300
StartLimitBurst=5

[Service]
Type=simple
User=dshnav
Group=dshnav
WorkingDirectory=/srv/dsh-nav
ExecStart=/usr/bin/python3 /srv/dsh-nav/服务器.py
Restart=always
RestartSec=5
EnvironmentFile=/etc/dsh-nav/env
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=/srv/dsh-nav /mnt/court_storage/db_backups_dsh_nav

[Install]
WantedBy=multi-user.target
```

**关键一行是 `After=...mnt-court\x2dcourt_storage.mount` 与 `RequiresMountsFor`** —— 直接对应第 2.8 节那个自动挂载陷阱。没有这两行，重启后服务可能在挂载完成前就启动，SQLite 建出一个空库，而 `/health` 照样返回 ok。

### 7.2 六项保障对照

| 要求 | 做法 |
|:--|:--|
| 开机自启 | `systemctl enable`；`WantedBy=multi-user.target`（**不依赖用户登录**，这是 Windows 侧那个计划任务的老毛病） |
| 崩溃自恢复 | `Restart=always` + `RestartSec=5` + `StartLimitBurst=5` 防无限重启 |
| 健康检查 | 每 5 分钟 curl `/health`；连续 3 次失败 → 写 `logger -t dsh-nav` + 触发 `systemctl restart` |
| 备份 | 每日 04:40（避开记忆管家的 04:30）`sqlite3 .backup` + rsync data；保留 14 份 |
| 磁盘监控 | `df /srv/dsh-nav` 阈值 85% 告警；日志 logrotate 14 天 |
| 上传失败重试 | 沿用现有 `docs_queue.json` 机制；101 侧加幂等（同 sha256 不新建版本） |

### 7.3 备份恢复演练

每月一次：从最近备份恢复到 `/srv/dsh-nav-restore-test/`，跑 `integrity_check` + 随机抽 3 份文档核对 sha256，通过后删除临时目录，结果写日志。

---

## 八、实施顺序、风险、成本与回滚

### 8.1 分四批，每批可独立回滚

| 批 | 内容 | 耗时 | 停机 | 回滚 |
|:--|:--|--:|:--|:--|
| **P1 只读演练** | 101 建 `/srv/dsh-nav`、装 systemd unit、拷一份**快照副本**跑起来，不接公网 | 40 分钟 | 无 | 删除目录与 unit |
| **P2 双向验证** | Windows 向 101 上传测试资料；101 读回校验；两库各跑一次全量查询对比 | 30 分钟 | 无 | 停止 101 服务 |
| **P3 隧道与公网** | 新建隧道 C + ingress → DNS 切 nav 到 C | 20 分钟 | < 2 分钟 | DNS 改回隧道 A |
| **P4 收尾** | Windows 侧改为「只上传不对外」；9134 是否迁移由用户定 | 15 分钟 | 无 | 恢复 Windows 侧对外 |

**总计约 1 小时 45 分钟**，其中真正的公网中断窗口 < 2 分钟。

### 8.2 风险清单

| # | 风险 | 等级 | 缓解 |
|:--|:--|:--|:--|
| R1 | `/mnt` automount 导致启动顺序错乱、空库 | **高** | unit 里 `RequiresMountsFor`；健康检查加「project 数量必须 > 0」而非只查 200 |
| R2 | 内存紧张（15G 用 7.9G，swap 已用 3.5/4G） | **中** | 导航服务预估 < 200 MB；上线前先看 `free -h`；若 swap 继续涨则先清理 ollama 空闲实例 |
| R3 | 新旧两库同时被写 → 数据分叉 | **高** | 切换后立刻把 Windows 侧设为只读（或只上传不写本地）；用 `graph.db` 的 `revision` 做单调校验 |
| R4 | 两条隧道互相干扰 | 中 | 新隧道独立 token、独立 unit，绝不改隧道 B |
| R5 | 凭据泄露（S1/S2） | 中 | 迁移时**新生成 token**，旧的一律作废；unit 改 `EnvironmentFile` |
| R6 | 9180 绑 0.0.0.0 后被局域网其他机器访问 | 中 | nftables 白名单 + 上传接口强制 Bearer |
| R7 | Cloudflare DNS 切换后缓存导致旧后端仍被访问 | 低 | 切换后观察 10 分钟，两条隧道都保持在线，出问题立即改回 |
| R8 | 迁移期间 DSH 正在跑其他任务、文件被占用 | 中 | 选在无长任务时做 P2；`graph.db` 用 `.backup` 热备而非直接 cp |

### 8.3 成本

```
硬件   0 元（101 已 24 小时运行，剩余空间充足）
软件   0 元（全部现有组件）
耗时   约 1 小时 45 分钟（分四批）
新增   一个 systemd unit、一个 system 用户、一条新隧道、一个备份目录
不新增 不装 Docker 镜像、不装第二套任务库、不装第二个反向代理
```

---

## 九、三类工作归属

### 9.1 我可以自动完成（无需你操作）

- 在 101 上创建 `/srv/dsh-nav` 目录结构与 `dshnav` 用户
- 写 systemd unit 与 `EnvironmentFile`，`systemctl daemon-reload`
- `sqlite3 .backup` 热备 + `rsync` 传输 + 两端 sha256 与 `integrity_check` 比对
- 扫描并列出所有明文凭据位置（不读出内容）
- 建 nftables 规则（写完先 `nft -c` 干跑校验，不直接 apply）
- 写健康检查脚本与 logrotate 配置
- 生成并发布本批报告

### 9.2 需要你操作或明确批准

| # | 事项 | 为什么必须你批 |
|:--|:--|:--|
| U1 | **新建 Cloudflare 隧道并切换 nav 的 DNS** | 会改变公网入口，影响你正在用的 ChatGPT 读取链路 |
| U2 | **新生成 sync_token 并让旧的作废** | 会让 Windows 侧现有同步立即失效，需同步改配置 |
| U3 | **确定 9134 是否迁到 101** | 影响你日常开发速度，是取舍不是技术问题 |
| U4 | **是否允许 9180 绑 0.0.0.0** | 局域网暴露面扩大，需要你确认网络环境干净 |
| U5 | **sudo 相关操作** | 虽实测 `sudo -n` 免密可用，改 systemd / nftables 仍属系统级变更 |
| U6 | **Windows 侧何时改为「只上传不对外」** | 决定切换后是否还有双写风险 |

### 9.3 明确不在本轮做的事

- 未修改任何数据库（Windows 与 101 两侧都没动）
- 未搬动记忆管家任何数据
- 未改任何隧道配置、未改任何 DNS
- 未停止任何现有服务
- 未安装任何新服务管理工具
- 未删除任何原始文件

---

## 十、当前推荐的下一步

**推荐先做 P1（只读演练），因为它零风险且能一次性证伪三件事：**

1. 101 上导航服务到底能不能起来（而不是「应该能」）
2. `/mnt` 自动挂载陷阱是否真实存在
3. 内存是否够（实测而非估算）

**P1 做完你会拿到：** 101 上一个能 `curl` 通、数据完整、但**公网还看不到**的导航服务。此时随时可删，Windows 侧完全不受影响。

**P1 通过后**再决定是否走 P3（公网切换）—— 那一步才需要你批 U1/U2。

**不推荐**一口气做到 P4。公网切换是唯一不可逆窗口，值得单独一批。
"""


def main() -> int:
    s = R.PUB.status(R.PID) if hasattr(R.PUB, "status") else {}
    rev = 0
    try:
        st = json.loads(R.PUB.http("GET", f"/api/public/projects/{R.PID}/status")[1].decode("utf-8"))
        rev = int(st.get("state_revision") or st.get("revision") or 0)
    except Exception:
        pass

    path = R.write_report(
        slug="server-101-migration-assessment",
        title="101 Linux 服务器迁移评估报告",
        kind="assessment",
        body=BODY,
        goal_version="v2",
        roadmap_version="v2",
        revision=rev,
        done=[
            "只读调查 101 全环境：系统/硬件/磁盘/组件/服务/网络/权限（20 项实测）",
            "查清现有导航系统依赖图：服务器.py / 导航库.py / 资料库.py / 同步.py / 报告.py / 运维.py / cloudflared",
            "实测迁移数据总量：约 6.4 MB（graph.db 0.51 MB + data 3.96 MB + web 1.88 MB + 报告 0.03 MB）",
            "发现 101 上已有一条与 Windows 不同的独立隧道（不是可复用的同一条）",
            "确认 101 网络为静态 IP、端口 9180/9134 空闲、已有每日备份机制",
            "输出四批实施顺序 + 8 项风险 + 逐批回滚方案",
        ],
        verified=[
            "SSH simon@192.168.0.101 免密可用，sudo -n 免密（rc=0）",
            "Ubuntu 24.04.4 LTS / kernel 6.8.0-134 / x86_64 / i5-4590 4C4T / 15 GiB RAM",
            "磁盘：/ 剩 48G、/mnt/court_storage 剩 178G、/mnt/court_archive 剩 95G",
            "组件实测：Python 3.12.3、SQLite 3.45.1、cloudflared 2026.5.1、nginx、docker、rsync 均在",
            "端口实测：101 上 9180 空闲、9134 空闲、8791 被 memory-steward-api 占用",
            "网络实测：netplan 两份均为 static；出网 cloudflare=200 / pypi=200",
            "备份实测：/mnt/court_storage/db_backups_hub_turns 共 5.9G，每日 04:30 一份 2.09G",
            "磁盘吞吐实测：/ 144 MB/s、/mnt/court_storage 87 MB/s",
            "101 访问 Windows 9180 不通的真因已查明：Windows 9180 只绑 127.0.0.1，非防火墙拦截",
            "cloudflared 实测：101 侧 tunnel run --token 已运行 3 个月 11 天（与 Windows 侧为不同隧道）",
        ],
        pending=[
            "未实施任何迁移：P1~P4 四批全部待用户批准",
            "公网切换（U1）、token 轮换（U2）需用户明确批准",
            "9134 是否迁到 101（U3）需用户决策",
            "101 侧内存余量偏紧：15 GiB 已用 7.9 GiB，swap 已用 3.5/4.0 GiB",
            "/mnt/court_storage 为 nofail+x-systemd.automount，存在服务先于挂载启动的空库陷阱",
            "现有 4 处凭据明文（配置.json sync_token、cloudflared unit token 等）待处理",
        ],
        next_steps=[
            "P1 只读演练：101 建 /srv/dsh-nav 与服务、拷快照副本跑通，不接公网（40 分钟，零停机）",
            "P1 通过后做 P2 双向验证：Windows 上传 → 101 读回 → 两库全量查询逐项对齐",
            "再决定 P3 公网切换（新建隧道 C + DNS 切换，中断窗口 < 2 分钟，可立即回滚）",
            "P4 收尾：Windows 侧改只上传不对外；9134 去留按 U3 结论",
            "迁移全程 Windows 侧原始数据与服务一行不动，保留至少 30 天",
        ],
    )
    print("写出:", path)
    pub = R.publish_report(path, name="101 迁移评估报告",
                           note="101 Linux 常驻服务器迁移评估：环境实测、依赖图、四批实施与回滚方案")
    print("发布:", json.dumps({k: v for k, v in pub.items() if k != "documents"}, ensure_ascii=False)[:600])
    ver = R.verify_public(path)
    print("回读:", json.dumps(ver, ensure_ascii=False)[:600])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
