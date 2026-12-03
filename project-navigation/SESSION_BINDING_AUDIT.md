# 进度插件会话绑定调查（SESSION_BINDING_AUDIT）

> 生成时间：2026-10-25T13:01:40+08:00 ｜ 本节全部结论来自读代码 + 打接口实测，不是推测。

## 一、插件如何拿到当前会话的 session_id

**链路（读代码确认）**：

```
DSH 注入 → injectedWorkspace.selection.getSnapshot().sessionId     [client L924]
         ↘ InputRightBtn 把 sessionId 传进浮窗                          [L933-957]
           ↘ loadNav(sidIn) = sidIn || currentSessionIdSafe() || lastSid.v  [L738]
             ↘ GET /api/taskcenter/nav/session?sid=<真实 id>              [L741]
               ↘ host 半通用代理 → 127.0.0.1:9180/api/nav/session?sid=…
                 ↘ 导航库.resolve_session(sid) → session_bind 表          [导航库 L121]
```

**结论：插件用的是真实 session_id，不是"全局当前项目"。** 依据：
- 前端显式拼 `?sid=`；
- 后端 `resolve_session(session_id)` 按 `session_bind.session_id` 精确查；
- 实测 `?sid=test-abc` → `{"ok":false,"error":"该会话尚未绑定项目","candidates":[...]}`，与不带 sid 的结果**完全不同**。

## 二、⚠️ 但存在一个真实隐患：不带 sid 时会回落到"进程自己的会话"

服务端 `current_session()` 优先级（导航库 L61-71）：

```
--session=X  >  环境变量 DSH_SESSION_ID  >  空串
```

`resolve_session(None)` 会用 `_sess(None)` → `current_session()` → **取 9180 进程自身环境里的 DSH_SESSION_ID**。

**实测证据**：`GET /api/nav/session`（不带 sid）返回
```
session_id: "session-4f57cefc-5421-4a8e-b204-ccc1ab04be09"
project: { id: p-b0e5dcc0, name: "DSH 项目导航系统", overall: 97.7, revision: 18 }
```
而 `GET /api/nav/session?sid=test-abc` 返回"尚未绑定"。

**含义**：
- 只要调用方带上真实 sid（插件正常路径会带），隔离成立 ✅
- **若某次前端取 sid 失败、退到 `lastSid.v`（上一次的值），或有人直接访问 `/api/nav/session`，就会拿到"服务进程那个会话"的项目** —— 在多对话场景下表现为"两个对话显示同一个项目"。

这就是任务书第 3 问（"同时打开两个不同项目对话，是否可能显示相同数据"）的**真实答案：可能，但只在取不到 sid 的退化路径上发生**。

## 三、现有绑定数据（实测 session_bind 全表）

| session_id | project_id | bound_by | updated_at |
|:--|:--|:--|:--|
| `session-4f57cefc-5421-4a8e-b204-cc` | `p-b0e5dcc0` | human | 2026-10-25T05:06:19 |
| `session-e2e-a-124b8e7b` | `p-33853693` | human | 2026-10-25T05:23:57 |
| `session-e2e-b-8d0fe53b` | `p-6b867736` | human | 2026-10-25T05:23:57 |
| `session-e2e-a-fd98acbb` | `p-26140c51` | human | 2026-10-25T05:24:49 |
| `session-e2e-b-86644592` | `p-6c9ca818` | human | 2026-10-25T05:24:49 |

## 四、逐问回答（任务书 §六 十问）

| # | 问题 | 实测答案 |
|:--|:--|:--|
| 1 | 如何知道当前 session_id | DSH 把 sessionId 注入 workspace selection；同时 shell 环境也有 `DSH_SESSION_ID` |
| 2 | 用真实 id 还是全局项目 | **真实 id**（正常路径）；退化路径会回落到进程级 id（见 §二） |
| 3 | 两对话是否可能显示相同数据 | **可能**，仅限取不到 sid 时；正常路径不会 |
| 4 | 同项目两对话能否各自显示局部任务 | **当前不能**：浮窗展示的是"项目级"数据，没有"本对话局部任务"这一层（V3 待开发） |
| 5 | 绑定数据存哪 | `graph.db` 的 `session_bind` 表（session_id / project_id / batch / bound_by / confidence / note / created_at / updated_at） |
| 6 | 项目切换是否覆盖旧绑定 | **不覆盖**：`bind_session` 发现已绑到别的项目时直接返回错误（"该会话已绑定到其它项目，未覆盖"），需显式 `overwrite=true` |
| 7 | 插件如何跳总导航网页 | 后端返回 `public_slug`，前端拼 `https://nav.1319766413.lifestyle/p/<slug>`（本轮未验证跳转按钮是否存在） |
| 8 | 是否依赖重启才有新版 | **是**。插件代码只在 DSH 启动时加载 |
| 9 | 已有能力 vs V3 待开发 | 已有：会话识别、绑定/改绑防串、未绑定给候选、资料/暂缓池/同步状态三页签。待开发：对话级局部任务视图、独立后台监督、多项目总览页、旧项目接管向导 |
| 10 | 未绑定时显示什么 | `ok:false` + `error:"该会话尚未绑定项目"` + `candidates`（最近更新 10 个项目，按 updated_at 倒序）—— **绝不自动选** |

## 五、改造方案（不改代码，仅方案）

| 优先级 | 改造 | 做法 | 风险 |
|:--|:--|:--|:--|
| P0 | 堵退化路径 | 前端取不到 sid 时**禁止发请求**，直接显示"无法识别会话"；后端无 sid 时返回 400 而不是回落 | 低（改 5 行） |
| P1 | 会话级局部任务 | `nodes` 增加 `session_scope`（可空），浮窗只显示 `project_id=X AND (session_scope IS NULL OR session_scope=本会话)` | 中（加列 + 前端筛选） |
| P2 | 独立后台监督 | 新增只读端点 `/api/nav/supervise` 汇总所有会话绑定与最近活动 | 低 |
| P3 | 多项目总览 | 浮窗加"切项目"入口，复用现有 `/api/nav/projects` | 低 |

**本轮不实施任何一条**（任务书明令禁止擅自重构会话绑定）。
