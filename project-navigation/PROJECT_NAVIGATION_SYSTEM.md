# 项目导航系统 · 控制文档

> 用途：换会话 / 上下文丢失 / 隔天接着干时，只读这一份就能接上。
> 最后更新：2026-10-25 05:26（Asia/Shanghai）
> 项目 ID：`p-b0e5dcc0`　修订：`r7`　整体：96%（阶段 3 待界面实测）

---

## 一、最终目标（改动必须走 set_goal，会留历史版本）

我与 ChatGPT 商定项目最终目标，DSH 负责实际执行并自动保存任务、执行结果与验证证据；
本地同步程序把状态发布到自己的域名；ChatGPT 通过公开网页或 API 读取最新状态，
判断项目是否偏航并帮助制定下一批执行任务。

要求：可靠、低成本、可恢复、多项目多对话严格隔离；第一版不要求无人值守，也不要求 ChatGPT 控制 DSH。

- 目标版本：`v2`（v1 是建项目时的空占位，已进 `project_versions`）
- 路线图版本：`v2`（v1 同为空占位）
- 成功条件与禁止事项：见 `projects.success_criteria` / `forbidden_scope`，公开页也会显示

---

## 二、当前架构（真实结构，非示意图）

```
交互层
  ├─ DSH 插件 dsh-taskcenter-ui（client 半）
  │    · 入口：输入框右侧「📈 进度」按钮 + shell.overlay 悬浮卡
  │    · 新增：对话级导航头（会话→项目绑定、版本、修订号、绑定来源）
  └─ 公开状态网页 /p/{slug}（服务端渲染，无 JS 依赖）

服务层
  ├─ 任务图谱服务 9134（既有真源，一行未改）
  ├─ 插件 host 半 lib/index.js
  │    · /api/taskcenter/*        → 127.0.0.1:9134
  │    · /api/taskcenter/nav/*    → 127.0.0.1:9180   ← 本次新增
  ├─ 项目导航服务 9180（服务器.py）
  │    · 公开只读：/api/public/*、/p/*、/health
  │    · 内部同步：POST /api/internal/sync（Bearer token）
  │    · 本机导航：/api/nav/*（仅回环、拒隧道回源）
  └─ 同步程序（同步.py --watch，事件驱动 + 定期兜底）

数据层
  └─ graph.db（唯一真源）
       nodes / edges / events / projects / changesets
       + project_versions（目标/路线图历史版本）
       + session_bind（会话↔项目绑定）
       + sync_log（每次同步尝试留痕）
       + prompt_batches（提示词批次，可追溯）

出口层
  └─ Cloudflare 命名隧道 2248bcf3…
       https://nav.1319766413.lifestyle → 127.0.0.1:9180
```

**关键：9180 只监听 127.0.0.1**，公网只能经隧道到达只读面；内部接口还额外拒绝带 CF 头的请求。

---

## 三、阶段状态（10 阶段）

| # | 阶段 | 完成度 | 依据 |
|:--|:--|--:|:--|
| 1 | 调查现有系统并确定复用方案 | 100% | 基线见 §四 |
| 2 | 建立目标地图和路线校准能力 | 100% | projects +16 列、+4 表，版本历史可用 |
| 3 | 实现对话级 DSH 导航插件 | **85%** | 悬浮窗 + 会话绑定 + 资料/暂缓池/同步条 三页签全部完成；**数据链路 40 项实测通过**，界面视觉待重启人工点验（见 §14.4） |
| 4 | 实现本地托管的公共状态服务器 | 100% | 24 项安全测试全过 |
| 5 | 解决域名到本地外网访问 | 100% | HTTPS 200，国内直连 ≈1.0s |
| 6 | 实现自动上传与状态一致性 | 100% | 事件驱动 + 兜底 + 重试 + 版本冲突全实测 |
| 7 | 生成 ChatGPT 可读导航信息 | 100% | 网页 + 5 个 JSON + digest |
| 8 | 自动生成下一批执行提示词 | 100% | 引用版本、落库可追溯 |
| 9 | 验证完整导航闭环 | 92% | 24/24 自动通过，1 项待人工点验 |
| 10 | 成本、可靠性与维护 | 100% | 运维脚本 + 零付费依赖 |

整体 97%（按阶段等权加权）。

---

## 四、实施基线（阶段 1 产物）

### 可复用（一行未改）
- `任务图谱/graph.db`：nodes/edges/events/projects/changesets 六表结构完整（152 节点 / 43 边 / 378 事件 / 11 项目）
- `任务图谱/项目管理.py`：项目 CRUD、七阶段模型、证据系数、结算、变更集分级
- `任务图谱/图服务.py`（9134）：路由齐全，本次零改动
- `dsh-taskcenter-ui`：悬浮窗入口形态（照 dsh-purge）已可用，host 半代理已通（`/api/taskcenter/projects` 实测 200）

### 需修改
- `plugins/dsh-taskcenter-ui/lib/index.js`：加 `/nav/*` 转发到 9180
- `plugins/dsh-taskcenter-ui/client/taskcenter-client.js`：加对话绑定头与绑定动作

### 必须新增
- `项目导航/`：迁移、数据层、公共服务器、同步、导航 API、运维、四套测试

### 真实技术限制（实测，不是猜测）
1. **家宽无公网入站**：真实出口 `113.194.195.22`（江西联通），80/443 入站不可依赖 → 用 Cloudflare 隧道（出站 443）
2. **Cloudflare Browser Integrity Check = on**：拦 `Python-urllib/x` 的 UA（403）；GPTBot / OAI-SearchBot 实测 200
3. **DSH 不提供插件热加载**：插件改动必须重启 DSH 才生效
4. **DSH 稳定会话标识可用**：环境变量 `DSH_SESSION_ID`（`session-4f95...` 形态），脚本与插件都能取到
5. **本机 HTTP 代理 7890 常开**：Python `urllib` 会走它，健康检查会误报 → 运维代码显式禁用代理

### 域名与 DNS 现状（依据 `Cloudflare_Email_Routing部署指南.md` + API 实测）
| 项 | 实际状态 |
|:--|:--|
| 域名 | `1319766413.lifestyle`，Zone `8280c50e72a2cba33e88d144dd768b42`，active |
| NS | brad/connie.ns.cloudflare.com ✔ 在 CF |
| 根域 A 记录 | **无** → 根域不能直接当网站访问（指南里只有 MX/SPF/DKIM/DMARC，那是邮件配置） |
| MX | route1/2/3.mx.cloudflare.net ✔（Email Routing 在用） |
| img / portal | AAAA `100::` + proxied —— 这是 Workers 占位，不是真实服务器 |
| 既有隧道 | `image-server` → `images.sun66322.lat` → localhost:80（另一个域名，与本项目不冲突） |
| 本项目新增 | CNAME `nav` → `2248bcf3-….cfargotunnel.com`，proxied ✔ |
| WAF | 新增规则 `project-nav-public-allow`：`/health`、`/api/public/*`、`/p/*` 跳过托管 WAF 与机器人检查 |

---

## 五、已验证成果（每项都有可复现证据）

| 验收 | 结果 | 怎么复现 |
|:--|:--|:--|
| 服务器安全 24 项 | 24/24 PASS | `python _测试_服务器安全.py` |
| 端到端 18 项 | 23/23 PASS + 1 待人工 | `python _测试_端到端.py` |
| 外网可读 | 200 | `curl https://nav.1319766413.lifestyle/health` |
| ChatGPT 抓取器可读 | GPTBot 200 / OAI-SearchBot 200 | `curl -A "GPTBot/1.1" …/api/public/projects` |
| 内部接口外网不可达 | 403 | `curl …/api/internal/state` |
| 旧版本不覆盖新版本 | 409 | 见测试第 10 项 |
| 断网重试 | 失败入队 → 恢复补推清空 | 见测试第 9a/9b |
| 服务器重启数据仍在 | r6 → r6 | 见测试第 16 |
| 两项目两对话隔离 | 不串、改绑被拒 | 见测试第 11/11b/11c |
| 数据库迁移 | integrity_check=ok | `python 迁移_v1.py --check` |

### 本轮修掉的 3 个真实缺陷
1. **隧道回源绕过回环校验**：cloudflared 回源时 `client_address` 恒为 127.0.0.1，`/api/internal/state` 被公网读到 200 → 加 `_via_edge()`（查 CF-Ray / CF-Connecting-IP）+ token 双闸门
2. **`tasks_brief` 缺失**：同步用 `public_only=False` 取快照时不生成该字段 → 公开页永远显示"无任务" → 改为两分支都生成
3. **运维误报 403**：Python urllib 默认 UA 被 Cloudflare 拦 → 运维脚本显式禁用代理 + 自带 UA

---

## 六、尚未完成 / 当前阻塞

| 项 | 状态 | 说明 |
|:--|:--|:--|
| 插件界面实测 | ❌ 待用户重启 | 插件改动只在 DSH 启动时加载 |
| 阶段 3 置 100% | 待上项完成 | 界面点通即置 100% |
| ChatGPT 侧自动读取 | 🟡 可选 | 公开地址已就绪；是否配 Actions/GPT 由用户定 |

**唯一阻塞（需要用户动手一次）**：
```
双击 I:\DSHHome\DSH-Desktop-Start.cmd   重启 DSH
→ 打开任意对话 → 点输入框右侧「📈 进度」
→ 应看到「本对话项目 · DSH 项目导航系统」+ 目标 v2 / 路线图 v2 / 修订 r7
```

---

## 七、重要决定及原因

| 决定 | 原因 | 备选与为何否掉 |
|:--|:--|:--|
| 外网用 Cloudflare 命名隧道 | 家宽无公网入站；CF 域名/NS 已在；出站 443 即可；自带 HTTPS | 端口映射（运营商封 80/443）、frp（需另开 VPS）、ngrok（限速付费） |
| 用 API 建隧道而非 `cloudflared tunnel login` | 已有 Global API Key；login 会开浏览器且本机 `F:\Users\Administrator\.cloudflared` 无写权限 | login（需人工点授权 + 目录权限问题） |
| 导航 API 挂在 9180 而非改 9134 | 9134 是既有真源、73KB、改动风险高；9180 已有 Python + 导航库 | 改 9134（要重启既有服务，风险大）；新建 9181（多一个端口与保活） |
| 快照字段白名单 + 服务端二次过滤 | 任务书要求不泄密；上传方出错也不能外泄 | 只靠本地过滤（单点失效即泄密） |
| 内部接口加"拒绝经隧道来源" | 回环判断被隧道回源绕过（已实测到） | 只靠 IP（实际被打穿） |
| 同步做"事件驱动 + 90 秒兜底" | 任务书要求事件触发且怕遗漏 | 纯轮询（延迟高）、纯事件（丢事件即长期不同步） |
| 不改 9134、不改既有表结构（只加列/加表） | 铁律 8：可备份、可验证、可回滚 | 重建表（会动既有 152 节点/11 项目） |

---

## 八、下一批任务（按序）

1. **【用户】** 重启 DSH → 点「📈 进度」确认绑定与版本正确
2. **【我做】** 阶段 3 置 100%，重跑 `运维.py status` + `_测试_端到端.py` 收尾
3. **【可选】** 给 ChatGPT 配自定义 GPT Actions / 或直接把 `/digest` 地址喂给它
4. **【可选】** 把真实业务项目（如上货台、拆书车间）逐个登记成受管项目，纳入同一套导航

---

## 九、服务器 / 域名 / 同步状态

```
公共地址   https://nav.1319766413.lifestyle
健康检查   /health                     （不限流，监控用）
项目清单   /api/public/projects
项目概览   /api/public/projects/{id}
路线图     /api/public/projects/{id}/roadmap
状态       /api/public/projects/{id}/status
历史       /api/public/projects/{id}/history
精简摘要   /api/public/projects/{id}/digest   （纯文本，给读不了网页的模型）
人读页面   /p/{slug}

隧道       cloudflared 命名隧道 2248bcf3-ffd3-4137-b1cc-76f39e238bd8（4 条 quic 连接）
服务器     127.0.0.1:9180（Python 标准库，零依赖）
同步       事件驱动（监听 graph.db mtime）+ 每 90 秒全量比对兜底
```

---

## 十、常用命令

```powershell
cd 'G:\Users\Administrator\Documents\deepseek-harness\default-workspace\项目导航'
python 运维.py status        # 三项体检（退出码 0 = 全绿）
python 运维.py start         # 启动缺的
python 运维.py stop
python 运维.py logs          # 最近日志
python 运维.py install       # 注册开机自启（当前用户、无黑框）

python 同步.py --push        # 手动推一次
python 同步.py --check       # 比对本地/服务端（退出码 3 = 有落后）
python 同步.py --queue       # 看失败队列

python 更新进度.py           # 写真实进度（ing 阶段别记 100%）
python _测试_服务器安全.py    # 24 项安全
python _测试_端到端.py        # 18 项闭环
python 迁移_v1.py --check    # 数据库迁移状态
```

---

## 十一、数据安全与恢复

- **改库前必备份**：`迁移_v1.py` 自动落 `graph.db.bak-导航迁移-<时间戳>`；本次改前另有 `graph.db.bak-导航系统-20261025-050425`
- **只加不删**：迁移只做 `ADD COLUMN` 与 `CREATE TABLE IF NOT EXISTS`，不删列不删行
- **快照自动备份**：每次上传前把旧快照存 `.bak-<时间戳>`，保留 20 份
- **恢复**：`python 运维.py restore` 列出可用快照备份；把选中的 `.bak-*` 覆盖回 `.json` 即可
- **密钥**：`配置.json`（`sync_token`）与 `data/tunnel_token.txt` 只在本地，不进快照、不进日志、不进网页
- **公开面**：只出白名单字段；`session_id`、`xmind_path`、任何路径与 token 一律不出

---

## 十二、文件清单（本次新增/修改）

**新增**（`default-workspace/项目导航/`）
```
迁移_v1.py            数据库增量迁移（幂等、自动备份）
导航库.py             数据层（会话解析、版本化、快照白名单、同步留痕）
导航API.py            /api/nav/* 处理（本机回环专用）
服务器.py             公共状态服务器 9180（只读 API + 内部同步 + 安全闸门）
同步.py               快照上传（事件 + 兜底 + 重试 + 版本冲突）
运维.py               启停/体检/恢复/开机自启
初始化项目.py          登记本项目（目标/路线图/架构/公开/绑定）
更新进度.py            写真实进度
_测试_服务器安全.py     24 项安全验收
_测试_端到端.py         18 项闭环验收
配置.json             端口/token/域名（600 权限）
data/                 快照、队列、PID、隧道 token
logs/                 server / sync / tunnel / ops 日志
```

**修改**（均已备份原文在 `.bak-*` 或 git 可回溯）
```
plugins/dsh-taskcenter-ui/lib/index.js              +  /nav/* 转发到 9180
plugins/dsh-taskcenter-ui/client/taskcenter-client.js  +  对话绑定头与绑定动作
任务图谱/graph.db                                   +16 列 +4 表（改前已备份）
```

---

## 十三、资料库与主线保护器（2026-10-25 第二批交付）

### 13.1 资料库（让外部模型能读项目文档正文）

```powershell
python 资料发布.py --file <路径> --category report --stage 6   # 单份
python 资料发布.py --manifest                                   # 按 资料清单.json 批量
python 资料发布.py --list        / --status / --retry           # 查看 / 体检 / 重试
python 同步.py --docs                                           # 只跑资料发布
```

**公开读取（无需登录）**
```
GET /api/public/projects/<pid>/docs            资料索引（含 text/raw/download 三个地址）
GET /api/public/docs/<doc_id>                  元数据 + 全部版本
GET /api/public/docs/<doc_id>/text             正文（text/plain，模型直接读）
GET /raw/<doc_id>[?v=n]                        原文件内联（图片/PDF 浏览器直接看）
GET /download/<doc_id>[?v=n]                   原文件下载（attachment）
POST /api/internal/docs                        上传（Bearer + 拒绝隧道来源）
```

**四个已经验证过的行为**（见 `_测试_资料库.py` 39 项）
```
· 去重：内容 sha256 与最新版相同 → unchanged，不产生新版本
· 版本：同路径内容变化 → v+1，旧版本仍可下载（最多留 10 版）
· 正文：只对文本/代码提取；图片/PDF 不伪造文本，text 接口返回 404 并指向 raw/download
· 兜底：发布失败进 data/docs_queue.json，同步循环自动重试
```

**自动触发**：`同步.py --watch` 每 2 秒比对「清单 mtime + 清单内文件最新 mtime」，
一变就发布（发布端再按 sha256 去重，所以不会重复上传）。改 `资料清单.json` = 改自动发布名单。

### 13.2 主线保护器（防跑偏）

```powershell
python 主线保护.py --evaluate <node_id>            # 评估单个任务
python 主线保护.py --evaluate-all --project <pid>  # 批量
python 主线保护.py --blocked                       # 暂缓池（等人工放行）
python 主线保护.py --approve <node_id> --note "…"  # 人工放行
python 主线保护.py --recheck --project <pid>       # 里程碑完成时批量重评 C/D
```

**分类与纪律**
```
A 主线必要  → execute_now  永不自动拦
B 主线加速  → accelerate   永不自动拦
C 未来待办  → defer        标记 + 进暂缓池，人工 approve 才进当前批次
D 探索消遣  → explore      同上
E 风险阻断  → human        不自动放行也不自动拦，一律转人工
```

**一票否决**：命中 `projects.forbidden_scope` 任一条 → 直接转人工（E）。
**已完成（status=DONE）的任务只留档，不参与拦截。**

**数据结构**：`nodes` 加 3 个空列（`guard_class` / `guard_cost` / `guard_recheck`），
新建 `guard_cards` 表存评估卡（含 goal_link / milestone_link / blocks_mainline / benefit /
cost_lo / cost_hi / uncertainty / critical_path / derivatives / can_defer / risk /
auto_blocked / reason / approved）。**每条评估必须写 reason，不允许只给分数。**

**小批量试点结果（10 条，全部 pending=1 待人确认）**
```
A 9 条（7 条已完成留档 + g-nav-04/g-nav-10 属当前阶段）
C 1 条（g-nav-09，被标进暂缓池 → 人工 approve 后放行）
guard_cards 10 张，graph.db integrity_check=ok
```

### 13.3 本批次修掉的三个真 bug（都会让数据"看起来正常实际是错的"）

```
① 提前 return 不读 body → HTTP/1.1 keep-alive 残留污染下一个请求
   症状：一批请求里后面的全部 400 Bad request syntax ('{"project_id":...')
   修法：do_POST 顶部统一 _read_body() 一次读完

② 服务端"同 revision 内容一致"只比 goal/roadmap_version/next_action
   症状：任务列表全变了仍判 unchanged → 公开页长期 tasks_total=0
   修法：比较键加入 tasks_total / tasks_pending_confirm / task_status_dist / tasks_brief；
         客户端检测到 unchanged 且本地指纹不同 → 升 revision 重推；409 同版本不同内容同样升版本重推

③ pending_sync 只看 projects.revision
   症状：任务状态变了但项目字段没变 → 永远不推
   修法：加「该项目下节点的 updated_at > 上次成功同步时间」条件
```

---

## 十四、插件界面（2026-10-25 第三批交付）

### 14.1 做了什么

复用既有悬浮窗入口（`conversation.input.right` 按钮 + `shell.overlay` 浮卡，照 dsh-purge 形态），
在面板里加**页签条**，把原来单一「概览」拆成三个视图：

| 页签 | 内容 | 数据源 |
|:--|:--|:--|
| 概览 | 项目目标/进度/阶段条/预警/待确认变更/路线图/任务/历史（原有内容，一行未删） | 9134 |
| **资料** | 资料数量、名称、类型、版本、大小、更新时间；点名称看正文；图片直接显示；↗ 原窗口打开；⭳ 下载 | 9180 `/api/nav/docs`、`/api/nav/doc-text` |
| **暂缓池** | 评估卡（A–E 分类 + 判定理由 + 目标关联 + 里程碑 + 预计耗时 + 决策状态）；「待人工/全部」筛选；**人工放行按钮真写库** | 9180 `/api/nav/guard`、`/api/nav/guard/approve` |
| 底栏常驻 | 同步状态条：`同步 ✓ 正常 · 已发 r13 / 本地 r13` + 最近成功时间(ms) + 最近失败原因 + 刷新 | 9180 `/api/nav/sync-state` |

三页签共用同一 `project_id`（来自本对话绑定），**没有任何全局项目数据混入**。

### 14.2 为什么不用改 host 半

host 半已有一条 `/api/taskcenter/nav/*` 通用通路（GET/POST → `127.0.0.1:9180/api/nav*`，
9180 侧只认回环 + 拒隧道回源）。本批次新增的四个接口挂在同一前缀下，**插件 host 半一行未改**。

图片走 9180 的 `/raw/<doc_id>` 绝对地址（`<img>` 不受同源限制），不走代理 —— 代理层会把二进制
当 utf8 字符串处理，会坏。

### 14.3 新增/修改文件

```
新增  项目导航/_测试_插件界面.py                   数据链路验收 42 项
修改  项目导航/导航API.py                          +4 路由：docs / doc-text / guard / guard/approve
修改  plugins/dsh-taskcenter-ui/client/taskcenter-client.js   +DocsTab +GuardTab +SyncBar +页签条 +CSS
修改  项目导航/资料清单.json                        11 → 15 项（+导航API.py/测试/client.js/图片）
修改  项目导航/PROJECT_NAVIGATION_SYSTEM.md          本文件
备份  导航API.py.bak-资料与暂缓-20261025-0620
      taskcenter-client.js.bak-资料与暂缓-20261025-0620
      资料清单.json.bak-加图片与导航API-20261025-0630
```

### 14.4 统一重启验收清单（重启后逐条打勾）

重启命令：`I:\DSHHome\DSH-Desktop-Start.cmd`

| # | 验收项 | 通过判据 |
|:--|:--|:--|
| 1 | 「📈 进度」入口 | 输入框右侧按钮在，点击浮卡出现 |
| 2 | 当前项目与版本 | 顶部显示「本对话项目 · DSH 项目导航系统」+ `目标 v2 · 路线图 v2 · 修订 rN` |
| 3 | 资料页签 | 显示 15 份，角标数字 15 |
| 4 | 文本正文 | 点「项目控制文档」→ 下方出现可滚动的 Markdown 原文（1 万多字） |
| 5 | 图片 | 点「任务图谱单项目页截图」→ 图片直接显示在浮卡里 |
| 6 | 下载 | 点 ⭳ 或「下载原文件」→ 浏览器下载到本地 |
| 7 | 暂缓池 | 显示 10 张卡、分类分布、每条判定理由 |
| 8 | 人工放行 | 点任一未放行卡的「人工放行」→ 提示成功，卡片变「已放行」，刷新后仍为已放行 |
| 9 | 同步状态条 | 底部显示 `同步 ✓ 正常 · 已发 rN / 本地 rN` + 最近成功时间 |
| 10 | 隔离 | 切到另一个对话，浮卡显示的是那个对话绑定的项目（不是本项目） |

> 前 9 项的数据侧已由 `_测试_插件界面.py`（42 项）覆盖；**第 10 项只有重启后才能真验**。

### 14.5 观察模式下的判定稳定性（实测，属于任务书要求的「误判记录」）

`_核对` 结论：**10 张卡的 project_id / 节点存在性 / 判定理由 / 放行事件 全部一致，无 auto_blocked。**

但同时暴露**两个真实问题，如实记录、未修改判定规则**：

| # | 现象 | 证据 | 建议 |
|:--|:--|:--|:--|
| 1 | **同一任务短时间内分类翻烧饼** | `g-nav-07/08`：06:05:41 判 C → 06:05:58 判 A（17 秒内）；`g-nav-09`：06:05:41 C → 06:06:08 人工放行 → 06:14:05 又评回 C → 06:14:18 A | 判定输入含「兄弟任务/当前阶段状态」，状态一变结论就变。**建议给 classify 加「分类抖动抑制」**：同一 node 在 N 分钟内分类不变则不重写事件，或只在 C↔D→A/B 单向升级时记事件。**未实施**，等观察样本量够了再改 |
| 2 | **人工放行后仍会被重评覆盖分类** | `g-nav-09` approved=1 之后，06:14:05 仍发生 `guard_evaluate C->A` | 放行标记保留（approved 不会被清），但 `guard_class` 会被改写。语义上「放行的是当时的分类」。**建议**：approved=1 的卡后续 evaluate 只追加不覆盖，或另存 `class_at_approve`。**未实施** |

附带说明（自检留痕）：`_测试_插件界面.py` 三次运行对 `g-nav-10` 做了临时放行，**每次都还原**，
events 里留下 3 组 `guard_approve` + 3 组 `guard_selftest_restore`，属预期痕迹，不是数据污染。
其中 `guard_selftest_restore` 的时间戳用的是 SQLite UTC（比本地少 8 小时），是还原脚本的瑕疵，如实标注。


---

## 十五、导航网页原型、插件职责分离与 V3 登记（2026-10-25 第四批）

### 15.1 两种动态网页视觉方案（已交付，真浏览器验收 25 项全过）

| 方案 | 本机 | 公网 |
|:--|:--|:--|
| A · 纵向主线（深色，目标卡 + 10 阶段纵向主线，点击展开/收起） | `http://127.0.0.1:9180/ui/a` | `https://nav.1319766413.lifestyle/ui/a` |
| B · Flow 图谱（React Flow，默认只显示目标 + 阶段，点开下一级，可缩放平移） | `http://127.0.0.1:9180/ui/b` | `https://nav.1319766413.lifestyle/ui/b` |

- 数据源全部是真接口：`/api/public/projects/p-b0e5dcc0`、`/roadmap`、`/status`。**没有演示数据。**
- 技术栈：React 19.2.6 + `@xyflow/react` **12.11.0** + `@dagrejs/dagre` + Vite 5.4.21，**复用 `任务图谱/web/node_modules`（零新增下载）**。
- 服务端：`服务器.py` 新增 `_serve_ui()` 与 `/ui*` 路由（MIME、assets 长缓存、index no-store、目录穿越防护）。
- 验收脚本：`web/_验_视觉.mjs`（ego 浏览器真跑），截图在 `web/_验收/`。

**布局关键决定**：Flow 用 **LR（从左到右）**。用 TB 时 10 个阶段横排约 2200px 宽，`fitView` 被压到 minZoom 0.25，文字缩成 3px 不可读；LR 后初始缩放 0.822、有效字号 10.7px。**这是实测数据，不是估计。**

### 15.2 职责分离原则（本批次确立，V3 必须遵守）

| | DSH 进度插件 | 项目总导航网页 |
|:--|:--|:--|
| 视角 | **本对话局部** | **项目全局** |
| 显示 | 当前阶段、局部任务、下一步、异常、同步状态、**跳总网页入口** | 锁定目标、总体路线、总体进度、**阶段依赖**、**各对话汇总**、历史资料 |
| 禁止 | **不把项目级总体进度塞进小浮窗** | 不承担对话级交互 |

当前三页签（资料/暂缓池/同步条）属项目级信息 —— **V3 要把它们迁到 `/ui/`，浮窗只留局部导航**。

### 15.3 V3 规划已登记（未实施）

`graph.db` 新增 **1 行**：`g-nav-v3`，`status=PLANNED`、`stage_no=-1`、`pending=1`。
名称：《DSH 项目导航系统 V3：多项目隔离、会话专属小导航、独立后台监督、动态总导航与旧项目接管》。

- **只登记这一条**：未创建开发子任务，未改路线图，未改其它任务进度，未改表结构。
- `stage_no=-1` 表示不属于当前 10 个阶段，**因此不影响当前进度百分比**。
- `status='PLANNED'` 不在四值（DONE/ACTIVE/INBOX/BLOCKED）内；**任何只认四值的统计应视其为 INBOX**，不得计入已完成。
- 实证：登记后同步器在 2 秒内把公网快照从 **r17 推到 r18**。

### 15.4 本批次新增文件

| 文件 | 作用 |
|:--|:--|
| `web/`（package.json / vite.config.js / index.html / src/main.jsx / src/App.jsx / src/styles.css） | 两套视觉方案 |
| `web/_验_视觉.mjs` | 25 项真浏览器验收（含缩放、平移、可读性） |
| `web/_验收/*.png` | 4 张截图 |
| `报告.py` | 报告生成 + 发布 + 回读校验（元数据头 / 四节正文 / sha256） |
| `V3_HANDOFF.md` | V3 交接资料（12 节） |
| `_登记_V3.py` | 幂等登记 V3 一行（已执行） |

### 15.5 待人工确认

1. 两种视觉方案**哪一种作为正式界面**（本机/公网都能开，需人眼比较）。
2. 插件三页签**视觉点验**（需一次 DSH 重启）。
3. 任务书写"七个阶段"，**真实路线图是 10 个阶段** —— 原型按真实数据显示；若确需 7 个，属路线图重构，需明确指示。


## 十六、ChatGPT 导航员协议登记与本轮交付（2026-10-25 第六批）

### 16.1 协议登记

| 项 | 值 |
|:--|:--|
| 协议名 | ChatGPT AI 项目导航员工作协议 |
| 版本 | **V1** |
| 登记时间 | 2026-10-25T13:21:32+08:00 |
| 本地文件 | `项目导航/CHATGPT_NAVIGATOR_PROTOCOL.md`（12,680 B，原文逐字保存，未删减） |
| document_id | `25dfa3ed2a5470b1` |
| 公开正文 | https://nav.1319766413.lifestyle/api/public/docs/25dfa3ed2a5470b1/text |
| 生效范围 | 只约定「用户定方向 / ChatGPT 定路线 / DSH 开车 / 导航系统记账」的协作流程 |
| **未改动** | 最终目标、10 阶段路线、全局 T0/T1 规则、任何正在执行的开发任务 |

### 16.2 本轮七份文档（全部公网可读、已回读验字）

| 名称 | 文件 | 公开正文 |
|:--|:--|:--|
| ChatGPT 导航员工作协作协议 V1 | `CHATGPT_NAVIGATOR_PROTOCOL.md` | [25dfa3ed…](https://nav.1319766413.lifestyle/api/public/docs/25dfa3ed2a5470b1/text) |
| 导航系统当前真实状态 | `NAV_CURRENT_STATE.md` | [44d3c57f…](https://nav.1319766413.lifestyle/api/public/docs/44d3c57fe69ef4e0/text) |
| 目标与十阶段路线校准报告 | `GOAL_ROADMAP_AUDIT.md` | [71a7e155…](https://nav.1319766413.lifestyle/api/public/docs/71a7e1554d6a6c5f/text) |
| 进度插件会话绑定调查 | `SESSION_BINDING_AUDIT.md` | [e430f03f…](https://nav.1319766413.lifestyle/api/public/docs/e430f03f2edc65de/text) |
| 自动报告发布与回读验证 | `NAV_REPORT_VERIFY.md` | [1debde3b…](https://nav.1319766413.lifestyle/api/public/docs/1debde3b4b15ec10/text) |
| V3 第一批实施方案 | `V3_PHASE1_PLAN.md` | [2f7701c2…](https://nav.1319766413.lifestyle/api/public/docs/2f7701c256179bd1/text) |
| ChatGPT 导航摘要 | `CHATGPT_NAV_BRIEF.md` | [685dfe75…](https://nav.1319766413.lifestyle/api/public/docs/685dfe75f79d478d/text) |

资料索引：https://nav.1319766413.lifestyle/api/public/projects/p-b0e5dcc0/docs
导航摘要（给外部模型的最短入口）：https://nav.1319766413.lifestyle/api/public/docs/685dfe75f79d478d/text

### 16.3 本轮实测结论（摘要，详见各文档）

| 项 | 结论 |
|:--|:--|
| 阶段数 | **真实 10 个**，不是 7 个；7 个只是口头粒度，映射建议见 `GOAL_ROADMAP_AUDIT.md` §六，**未实施** |
| 进度算法 | `overall` = Σ(pct×weight)/Σweight，本轮复算 97.70% 与库内 97.7 一致 → **是算出来的，不是手填** |
| A/B 视图 | 同一 SPA，按 pathname 分流，页头可互切；本机 440ms / 公网 1.0–1.1s，静态资源 428 KB |
| 会话绑定 | 插件传**真实 session_id**（前端注入 → `?sid=`）；但**不带 sid 时会回落到 9180 进程自己的 DSH_SESSION_ID** —— 这是真实隐患，属 V3 P0 |
| 报告去重 | 机制已修（固定 slug）；索引里仍有 2 条改前的历史冗余，`active=false`，保留不删 |
| 公网读取 | **Python urllib 被 Cloudflare TLS 指纹挡住（60s 超时）**；PowerShell/浏览器栈 850–1420ms 正常 → 外部模型用浏览器栈可读，本地脚本必须换栈或走本机 9180 |

### 16.4 本轮未完成 / 待人工

1. **插件界面视觉与交互未验** —— 需重启 DSH，本轮按要求未重启。
2. **V3 第一批未实施** —— 方案已出（`V3_PHASE1_PLAN.md`），等复核与批准。
3. 报告自动触发（批次结束自动发）未实现，当前仍需手动跑脚本。
4. 公网第三方网络（手机 4G）未复核，本轮只证明经 CF 边缘回源成功。

### 16.5 上一版 next_action 保留

重启 DSH（`I:\DSHHome\DSH-Desktop-Start.cmd`）后按 §14.4 十项清单逐条点验插件界面；通过后阶段 3 置 100%。

---

## 十七、导航信号链路校准与最小补齐（2026-10-25 第八批）

> 本批定位：**不是新功能，而是校准「信号能否被读到」**。结论是现有链路已够用，**未新增任何接口**。

### 17.1 核心结论

| 判断 | 结果 | 依据 |
|:--|:--|:--|
| 公网报告可读 | ✅ | `/api/public/docs/<id>/text` 公网 200、12,870 字符 |
| 公网**实时**接口可读 | ✅ | `/api/public/projects` 与 `/status` 公网 200，`revision=30 / overall=97.7 / stage=2` 与本地**逐字段相同** |
| 本机可用 ⇒ 外部 AI 能读 | ❌ **不成立** | 本机无法模拟外部客户端栈，标为「无法验证」（V-09） |
| 需要新增 `/api/hub` | ❌ **不需要** | 八项必要字段 **7 项已有**，缺的 1 项属运维诊断而非导航需求 |

### 17.2 9180 门牌修正（本批唯一代码外改动）

| 项 | 值 |
|:--|:--|
| 文件 | `项目门牌/门牌库/9180.json` |
| 备份 | `9180.json.bak-curated-20261025-144645`（832 B，含改前草稿） |
| 方式 | `POST http://127.0.0.1:9121/api/plate`（现有写牌 API） |
| 改前 | `confidence=auto`、`category=未分类`、purpose 写「**待润色 —— 用它之前先核实**」、endpoints 空 |
| 改后 | `confidence=curated`、`category=任务/看板`、9 条 endpoints、6 条实测 gotchas、`project_id=p-b0e5dcc0` |
| 存活 | 扫描器 14:18 轮次后**未冲回草稿**（源码 L214/L252：curated 只回写 status，永不覆盖内容） |
| 回滚 | 覆盖回备份文件即可，9121 现读不缓存，**无需重启** |

### 17.3 验收（12 项，三态标注）

**实测通过 8**：V-01 门牌准确 / V-03 未绑定不串项目 / V-04 进度版本时间一致 / V-05 健康四态可区分 / V-06 索引正文一致 / V-07 三服务未破坏 / V-08 无意外写库 / V-11 公网无令牌路径。
**部分通过 2**：V-02（只建了 9180↔p-b0e5dcc0 一条关联，另 3 项目未建，不擅自制造）/ V-12（9121 正确，9122 首页因分类白名单归入「未分类」）。
**无法验证 1**：V-09 外部 AI（ChatGPT）实际读取 —— 复现方法见报告 §六。
**未验证 1**：V-10 重启后恢复（改动不需重启，随 D4 一并做）。

### 17.4 五项缺陷（只记录，未修）

| # | 缺陷 | 影响 | 修复成本 | 需批准 |
|:--|:--|:--|:--:|:--:|
| D1 | 项目↔服务端口映射缺失 | 知进度不知服务是否活着 | 中 | 是 |
| D2 | 9122 `CAT_ORDER` 白名单仅 6 类，实际 14 类 → **约 10 类被埋进「未分类」** | 首页看不清 | 小（改表+重启 3 秒） | 是 |
| D3 | 门牌库 `45479.json`/`64035.json` 的 `start` 含 **cloudflared tunnel token 明文 JWT** | `/api/all` 原样返回（绑回环不对外；`/llms.txt` 不输出 start） | 小 | 是 |
| D4 | 9180 计划任务名「(开机)」但触发器实为 `LogonTrigger` | 开机未登录则服务与公网全断 | 小 | 是（本批禁止改开机策略） |
| D5 | `/api/public/health` 404 | 无实质影响（`/health` 等价） | — | **建议不做** |
| D6 | `overall=97.7` 无对外计算依据 | 外部无法复核 | 小 | 是 |

### 17.5 本批文件清单

```
新增  项目导航\报告\nav-signal-calibration.md（14,561 B，document_id 6e37b070531cebcf，v1）
新增  项目门牌\门牌库\9180.json.bak-curated-20261025-144645（备份）
修改  项目门牌\门牌库\9180.json（自动草稿 → curated 精牌）
修改  本文件（追加第十七章）
未改  服务器.py / 导航API.py / 导航库.py / 资料库.py / 同步.py / 报告.py / 运维.py
未改  graph.db / 快照库 schema / 9122 代码 / 9134 / 101 / DNS / 隧道 / 记忆管家 / 开机策略
```

### 17.6 本批报告（公网可读）

| 名称 | document_id | 公开正文 |
|:--|:--|:--|
| 导航信号链路校准与最小补齐（第八批） | `6e37b070531cebcf` | https://nav.1319766413.lifestyle/api/public/docs/6e37b070531cebcf/text |

回读校验：公网索引 count=39 含本报告；正文 HTTP 200、10 节全在、`p-b0e5dcc0`/`v2`/`r30`/`97.7`/`无法验证` 全部命中。

### 17.7 下一步（等 ChatGPT 复核，不自行扩大）

1. **主人做一次 V-09 外部读取验证**（新开 ChatGPT 粘贴 `/api/public/projects`，要求复述 revision 与 overall）—— 唯一无法在本机闭合的环节。
2. 批准 **D3**（token 打码）→ 安全性优先。
3. 批准 **D2**（扩 9122 分类表）→ 让 10 类项目不再被埋。
4. D1 / D4 / D6 视需要排期；**D5 建议不做**（避免两套健康口径）。
5. **不上 101、不建第二套诊断平台、不开局域网、不改开机策略** —— 等复核后再定。
