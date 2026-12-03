# 主线保护器设计草案 + 公开文档读取能力调查

> 状态：**设计草案，未实施**
> 撰写：2026-10-25
> 项目：p-b0e5dcc0「DSH 项目导航系统」（沿用，未新建项目）
> 约束遵守：本批次**零代码改造**、**零 DDL 执行**、**零服务重启**、**未覆盖** `PROJECT_NAVIGATION_SYSTEM.md`、**未改** 服务器/Cloudflare/DNS/隧道
> 标注约定：`[事实]` = 已在本机核实；`[设计]` = 建议，尚未实现

---

## 0. 一页结论

**公开文档读取**：现在**只能读状态快照，不能读文档**。`architecture` 是结构化模块/流 JSON，不是 Markdown。要发布设计文档，最小增量是**扩白名单、不新增端点**（内嵌进现有快照），成本约 2 小时；独立端点方案约 4 小时。`[事实]`

**同时发现一个真实防泄露缺口**：字段白名单 `ALLOW_FIELDS` 挡住了 `token / session_id / xmind_path / cwd / db_path`，但**不拦绝对路径正文**——一旦开始发布文档，正文里的 `G:\Users\Administrator\...` 会原样公开。**这是"先修再开文档"的前置条件。** `[事实]`

**主线保护器**：不需要新系统。做成现有导航流程里的**一个评估步骤 + 三个可空列**。复用 `projects.success_criteria / forbidden_scope / stage_plan / current_stage` 与 `changesets` 的人工闸门；分类判 A–E，只有 C/D/E 会被拦，A/B 永不拦（防误伤主线）。成本 6–10 小时。`[设计]`

---

## 1. 当前系统已有能力（已核实）

### 1.1 projects 表（29 列，全部可读）

```
id, name, goal, stage_plan, current_stage, overall, xmind_path, sync_state, sync_note,
session_id, is_deleted, created_at, updated_at,
goal_version, goal_updated_at, roadmap_version, roadmap_updated_at, revision,
next_action, blockers, pending_decisions, evidence_summary, last_verified_at,
success_criteria, forbidden_scope, architecture, is_public, public_slug, last_synced_revision
```
`[事实]` 全部取自 `PRAGMA table_info(projects)`。

**主线保护器直接可用的现成字段：**

| 字段 | 现状 | 对保护器的价值 |
|:--|:--|:--|
| `goal` + `goal_version` | v2，264 字完整目标 | 判断任务与最终目标的关系 |
| `success_criteria` | 10 条编号验收条件 | **A 类判定的锚点**：任务是否直接消解某一条 |
| `forbidden_scope` | 10 条禁止事项 | **一票否决源**：命中即拒，不进分类 |
| `stage_plan` | JSON `[{name, cond, weight, pct, brief, branches}]` | 里程碑、依赖、权重 |
| `current_stage` | 2 | 判断"是否当前该做" |
| `next_action` | 已有明确下一步 | 与之冲突的任务优先级更低 |
| `blockers` / `pending_decisions` | JSON 数组 | 判断是否在等人工 |
| `revision` | 9 | **评估卡新鲜度锚点** |

### 1.2 nodes 表可用字段

```
id, title, body, status, priority, category, progress, blocking_reason, icon, tags,
x, y, is_focus, pending, origin_turn, evidence, actor, created_at, updated_at,
is_deleted, owner_notes, session_id, area, project_id, stage_no, task_type
```
`[事实]`

实测分布：
- `task_type`：**147 条全部为 `'sub'`** —— 该列语义已占用，**不建议复用为分类**。
- `priority`：P0=1 / P1=2 / P2=144 / P3=0 —— P0–P3 是"紧急度"，与"是否服务主线"是两回事，**不应混用**。
- `evidence`：自由文本（存原话），不是结构化证据等级。
- `project_id`：**147 条全为空字符串** —— 现有真实项目 `p-b0e5dcc0` 名下**挂载任务数为 0**。

⚠️ **这条是保护器的硬前提**：`_recalc_stage_pcts()` 靠 `nodes.stage_no` 算阶段完成度；现在一个都没挂，所以 `overall=96` 是 `set_progress()` 手工设的，不是算出来的。`[事实]` 保护器要判"是否服务当前阶段"，**必须先把任务挂上 `project_id` + `stage_no`**，否则只能靠语义判断，失准。

### 1.3 结算与人工闸门（既有，可复用）

`项目管理.py` `[事实]`：
- `EVIDENCE_LEVELS = ["verified","agent","implemented","planned","unknown"]`，权重 verified=1.0 / agent=0.8 / implemented=0.6 / planned=0.3 / unknown=0
- `DONE 但证据不足 → progress 封顶 95`（不得错误标记完成）
- `HIGH_RISK_KINDS = {stage_complete, stage_rollback, goal_change, ...}` → 落 `changesets.status='needs_confirm'`
- `changesets` 实测 4 条，`risk='high'`，3 条 `applied`、1 条 `needs_confirm` —— **人工闸门 tabla 是活的**。

**结论：保护器不需要自己再造审批表，直接写 `changesets`（沿用 `risk` + `status` 语义）。** `[设计]`

### 1.4 版本与可追溯（既有）

- `project_versions`：12 行，`kind` 区分 goal / roadmap 变更，存完整旧版 payload
- `prompt_batches`：1 行，含 `goal_version / roadmap_version / revision / content_hash`
- `session_bind`：5 行（1 条真实 + 4 条 e2e 残留），字段 `session_id / project_id / batch / bound_by / confidence`

**结论：保护器的"决策必须可追溯"这条需求，现有表已经满足 90%——只需在评估卡里带 `goal_version + roadmap_version + revision`。** `[设计]`

---

## 2. 公开文档读取能力调查结果

### 2.1 现在能给出什么 `[事实]`

**公开端点（无需登录）：**

| 路径 | 内容 |
|:--|:--|
| `GET /api/public/projects` | 项目清单（slug / name / overall / updated_at） |
| `GET /api/public/projects/{id}` | 完整快照（白名单字段） |
| `GET .../{id}/roadmap` | `stage_plan` + `roadmap_version` |
| `GET .../{id}/status` | 进度 / 阻塞 / 下一步 / 新鲜度 |
| `GET .../{id}/history` | 有限公开变更历史（保留 60 条） |
| `GET .../{id}/digest` | 精简导航摘要（纯文本，给读不了网页的模型） |

**公开页面：** `/`（项目索引）、`/p/{slug}`（项目详情页）、`/health`

**内部端点：** `POST /api/internal/sync`（Bearer token + 拒绝隧道回源，双闸门）

### 2.2 有没有文档发布机制 —— **没有** `[事实]`

证据三条：
1. `data/public/` 目录只有 `index.json`、`{pid}.json`、`{pid}.history.jsonl`，**没有 docs 目录**。
2. `ALLOW_FIELDS`（服务端二次白名单，27 个字段）里**没有任何文档类字段**。
3. `do_GET` 路由表只有上面 6 条 + `/p/` 页面，**没有 `/doc/`、`/docs/`、`/*.md`**。

`architecture` 字段虽然存在，但它是 `{layers:[{name,modules:[...]}], flows:[...]}` 结构 —— 是**架构图的数据源**，不是可读报告。

**所以：能读"这个项目到哪一步了"，不能读"这个项目是怎么设计的"。**

### 2.3 版本 / 更新时间 / 项目 ID / 访问控制 `[事实]`

| 需求 | 现状 |
|:--|:--|
| 版本 | ✅ `goal_version` / `roadmap_version` / `revision` 三套，且有历史表 |
| 更新时间 | ✅ `updated_at` / `last_verified_at` / `generated_at` |
| 项目 ID | ✅ `id`（`^[A-Za-z0-9_-]{1,64}$`）+ `public_slug`（`^[a-z0-9_-]{1,64}$`） |
| 访问控制 | ⚠️ **只有"公开 / 不公开"二元**（`is_public`），**没有 per-document 权限** |

### 2.4 只支持快照，还是也支持文档 —— **只支持快照** `[事实]`

### 2.5 ChatGPT 通过域名能直接访问哪些路径 `[事实]`

全公开路径（`/api/public/*`、`/p/*`、`/health`）**都能**，实测 GPTBot / OAI-SearchBot 返回 200。
`/api/internal/*` 返回 403（已修：隧道回源 + token 双闸门）。
带 `Python-urllib/x` 默认 UA 的请求被 Cloudflare Browser Integrity Check 拦 403（已在运维脚本里带自定义 UA 绕过）。

### 2.6 如何避免 A 项目文档被 B 项目错误引用 `[设计]`

三层，都不需要新技术：
1. **物理隔离**：文档存进 `data/public/{pid}.json` 的 `docs[]` 数组内 → 路径天然带 project_id，`/api/public/projects/A` 永远只吐出 A 的文档。
2. **回执校验**：文档对象内嵌 `project_id` 字段，服务端在 `sanitize()` 时比对，不一致直接丢弃。
3. **引用方自检**：`digest` 与提示词生成时带 `project_id + goal_version`，任何一个对不上即标 `stale`。

### 2.7 如何防止内部路径 / 密钥 / 聊天记录被公开

**已挡住的** `[事实]`：
- `FORBID_PAT = ("token","secret","password","passwd","cookie","session_id","xmind_path","cwd","db_path")` —— 出现这些**键名**的字段一律丢弃
- 上传端 `PUBLIC_PROJECT_FIELDS` + 服务端 `ALLOW_FIELDS` 双层白名单
- `sanitize()` 二次过滤
- 内部端点拒绝隧道来源 + Bearer token

**没挡住的（真实缺口）** `[事实]`：
- **绝对路径正文**：`FORBID_PAT` 只看**键名**，不看**值**。`next_action` 里现在就有 `I:\\DSHHome\\DSH-Desktop-Start.cmd`（已经被公开在网上了，本轮实测 `/api/public/projects/p-b0e5dcc0` 可读）。
- **内容层面的敏感串**：一旦允许发布 Markdown 文档，正文里必然出现盘符路径、`127.0.0.1:端口`、内网 IP、`sk-`/`cfk_` 前缀密钥。

### 2.8 最小增量方案（两档，均未实施）`[设计]`

#### 方案 D1 · 零新端点（推荐，最小）

**做法：** 在 `ALLOW_FIELDS` 里加一个 `docs` 字段，文档随快照一起上传；`/api/public/projects/{id}` 已能返回，**服务器路由一行不改**。

```jsonc
// 快照内新增
"docs": [
  {
    "doc_id": "design-mainline-guard",     // ^[a-z0-9_-]{1,64}$
    "title": "主线保护器设计草案",
    "kind": "design",                       // design | report | spec | changelog
    "project_id": "p-b0e5dcc0",             // 必须与外层一致，否则丢弃
    "goal_version": "v2",
    "version": 1,
    "updated_at": "2026-10-25T05:40:00",
    "sha256": "…",                          // 内容指纹，防篡改/判断变化
    "size": 18432,                          // 字节，服务端校验上限
    "body": "…markdown 正文…"               // 纯文本，不解析、不执行
  }
]
```

- **改动范围**：`服务器.py` 的 `ALLOW_FIELDS` 加 1 项 + `sanitize()` 加 1 个文档级过滤分支（约 30 行）
- **端点**：0 个新增
- **限流**：沿用现有 `RATE_MAX_PUBLIC=240/分钟`
- **体积**：`MAX_BODY=512KB` 上限已存在，单项目文档总量建议限 200KB
- **优点**：路由表不变 → **不需要重启 9134**，只需重启 9180
- **缺点**：文档一多，快照变大；每次同步都全量重传

#### 方案 D2 · 独立端点

`GET /api/public/projects/{id}/doc` （清单）与 `.../doc/{doc_id}`（单篇）。
- 改动约 60 行，文档存 `data/public/docs/{pid}/{doc_id}.md`
- 优点：不撑大快照、支持 `If-None-Match`
- 缺点：新增文件系统写入路径 → **必须做路径穿越防护**（`doc_id` 白名单正则 + `realpath` 前缀校验）

#### 两个方案共同的前置修复（必须先做）

**新增值级泄露扫描**（约 20 行，加在 `sanitize()` 里递归执行）：

```python
LEAK_PATTERNS = [
    r"[A-Za-z]:\\\\",              # 盘符绝对路径  G:\...  / I:\...
    r"\\\\\\\\[A-Za-z0-9_.-]+\\\\", # UNC 路径    \\host\share
    r"file:///",
    r"\b(?:sk|cfk|ghp|xoxb)-[A-Za-z0-9_-]{16,}\b",   # API key 前缀
    r"\bsync_token\b",
    r"\b127\.0\.0\.1:\d+\b",       # 回环端口（可选：改写成 <内部服务>）
    r"\b(?:10|172\.(?:1[6-9]|2\d|3[01])|192\.168)\.\d+\.\d+\b",  # 内网 IP
]
```

命中策略分两级：`path` / `token` → **整字段替换为 `"[已屏蔽]"` 并记日志**；`port` / `intranet_ip` → 保留但记 `warn`。

> ⚠️ 这条会**改变现有公开内容**（`next_action` 里的 `I:\DSHHome\...` 会被屏蔽），属于对外可见变化，**需用户批准**。

---

## 3. 主线保护器：分类与决策规则

### 3.1 定位

> **它不是新系统，是现有导航流程里的一个"进入权"检查点。**
> 位置：任务从 `INBOX / pending` 变成 `ACTIVE` 之前。
> 不替代 `settle()`（结算管"做完了没有"），只管"该不该现在做"。

### 3.2 五类定义

| 类 | 名称 | 判据（必须同时满足） | 默认动作 |
|:--|:--|:--|:--|
| **A** | 主线必要 | ① 直接消解一条未满足的 `success_criteria`；② 或阻塞当前 `current_stage` 的验收；③ 且不命中 `forbidden_scope` | 立即可执行，不打扰人 |
| **B** | 主线加速 | 不做主线也能推进，但能明显缩短关键路径（压缩 ≥1 个后续任务的前置等待） | 排到 A 之后，同一批次可做 |
| **C** | 未来待办 | 与目标有间接因果，但当前里程碑不做也不影响验收 | 入待办池，里程碑完成时**批量重评** |
| **D** | 探索与消遣 | 与最终目标无因果链，或只服务个人兴趣/技术好奇 | 不派活，仅记录 |
| **E** | 风险阻断 | 涉及安全漏洞、数据丢失、不可逆操作、对外可见破坏 | **不论其他条件，一律人工**（且优先于 A） |

**关键平衡**：**A 和 B 永不被自动拦**。保护器只拦 C/D，E 转人工。这样即使判错，代价是"多做了点活"，而不是"主线被卡死"。

### 3.3 判定流程（可编程，纯规则、零模型）

```
输入：任务 n（title, body, project_id, stage_no, priority, tags, body 文本）
     项目 p（goal, success_criteria[], forbidden_scope[], stage_plan[], current_stage, next_action, revision）

Step 0  归属校验
        若 n.project_id ≠ p.id  →  拒绝评估（返回 UNBOUND，提示先绑定）
        ← 这是多项目隔离的硬闸门，防止 A 项目任务按 B 项目标准判

Step 1  一票否决（forbidden_scope）
        文本相似度 or 关键词命中 forbidden_scope 任一条  →  REJECT
        例：「把 DSH 管理接口暴露到公网」「擅自购买服务」

Step 2  风险判定（E 类优先于一切）
        命中 risk_flags（数据丢失 / 安全 / 不可逆 / 对外可见）
        →  class=E, decision=ASK_HUMAN，reason 写清风险点

Step 3  主线锚定（A 类）
        a) 文本命中某条 success_criteria（关键词重叠 ≥ 2 个实词）
           ∧ 该条当前状态未满足
           ∧ (n.stage_no == p.current_stage 或 n.stage_no < 0 但语义属当前阶段)
           →  class=A, decision=EXECUTE_NOW
        b) n 阻塞了 §3.4 定义的"当前阶段验收任务"
           →  class=A

Step 4  加速判定（B 类）
        在关键路径上（见 §3.4）  ∧  est_hours ≤ 4
        →  class=B, decision=EXECUTE_AFTER_A

Step 5  待办（C 类）
        与某条 success_criteria 有因果（服务于它，但不是它本身）
        ∨ 依赖未就绪（前置任务未 DONE）
        ∨ est_hours > 4 且非关键路径
        →  class=C, decision=DEFER, defer_until=当前里程碑结束

Step 6  兜底（D 类）
        以上皆不命中  →  class=D, decision=RECORD_ONLY

Step 7  写卡
        落 guard_card（JSON）+ changesets（kind='mainline_guard'，risk 见 §3.5）
```

### 3.4 关键路径与依赖判定（复用现有 edges 表）

`edges` 表已有 `src / dst / kind / label`。`[事实]`

`[设计]` 约定两种 kind：
- `blocks` —— src 不做完，dst 无法开始（**强依赖，进关键路径**）
- `relates_to` —— 相关但不阻塞（**不关键路径**）

**关键路径判据**：从当前任务出发，沿 `kind='blocks'` 反向遍历，若能到达「`stage_no == current_stage` 且 `task_type` 属验收项」的任务，则 `critical_path = true`。

⚠️ 现况：`edges` 43 条，绝大多数是 `relates_to`。**保护器上线初期关键路径基本为空**，此时应退化为"只按 success_criteria 文本锚定判 A"，避免因缺数据误判 C。`[事实+设计]`

### 3.5 人工闸门的复用

| 场景 | 复用方式 |
|:--|:--|
| E 类任务 | `changesets(kind='mainline_guard', risk='high', status='needs_confirm')` |
| 目标 / 路线图变更 | 已有 `HIGH_RISK_KINDS`，不变 |
| 单任务预估 > 8 小时 | `risk='high'`，需人工确认排期 |
| A/B 类 | `risk='low', status='applied'`，自动应用，只在事件流留痕 |

**沿用铁律 15**：AI 提议一律 `pending=1`；保护器的分类结论**也是提议**，不改变任务的 `pending` 属性。

### 3.6 批量重评触发点

`[设计]` 三个触发点，不新增定时器：
1. 阶段完成（`stage_complete` 变更集 `applied` 后）
2. `roadmap_version` 变化（`project_versions` 有新行）
3. 用户手动：`POST /api/guard/review?project_id=X`（幂等，只重评 `class IN ('C','D')` 的任务）

---

## 4. 任务评估卡的数据结构

### 4.1 存储位置（最小变更）

**建议：`nodes` 表新增 3 个可空列**（`[设计]`，**未执行**）：

```sql
ALTER TABLE nodes ADD COLUMN guard_class TEXT DEFAULT '';   -- A|B|C|D|E|''
ALTER TABLE nodes ADD COLUMN guard_card  TEXT DEFAULT '';   -- JSON 评估卡
ALTER TABLE nodes ADD COLUMN guard_at    TEXT DEFAULT '';   -- 评估时间
```

**为什么不复用现有列** `[事实+设计]`：
- `task_type` 147 条全是 `'sub'`，语义已占
- `priority` 是紧急度（P0–P3），不是主线相关性
- `owner_notes` 是给人看的备注，塞 JSON 会破坏可读性

**迁移风险**：`ALTER TABLE ADD COLUMN` 在 SQLite 是 O(1) 元数据操作，不重写表；三个都是可空带默认值 → **旧代码完全不受影响**。
**回滚**：`ALTER TABLE nodes DROP COLUMN guard_class`（SQLite ≥3.35）+ 迁移前 `graph.db` 备份。实测本机 Python 自带 SQLite 支持 DROP COLUMN。
**执行前置**：改前 `PRAGMA integrity_check`，改后复检，且必须先备份（本次导航系统迁移已验证该流程）。

### 4.2 评估卡 JSON（完整字段）

```jsonc
{
  // ── 身份与版本（可追溯） ──
  "task_id":       "n-xxxxxxxxxx",
  "project_id":    "p-b0e5dcc0",
  "goal_version":  "v2",
  "roadmap_version": "v2",
  "revision":      9,
  "evaluated_at":  "2026-10-25T05:40:00",

  // ── 关系（任务书要求的 9 个评估维度） ──
  "relation":      "serves_criterion",   // serves_criterion | enables_dependency | indirect | none
  "criterion_ref": "3. 多项目、多对话绑定可靠，切换对话不会串数据",
  "blocks_mainline": false,
  "blocks_what":   "",
  "expected_gain": "high",               // high | medium | low | none
  "est_hours":     [0.5, 2.0],           // 区间，不是点估计
  "uncertainty":   "low",                // low | mid | high
  "critical_path": true,
  "new_deps":      ["先补挂 nodes.project_id（现为 0 条）"],
  "defer_until":   "",                   // 非空 = 延后到哪个里程碑之后
  "risk_flags":    [],                   // data_loss | security | irreversible | public_visible

  // ── 结论 ──
  "class":         "A",
  "decision":      "EXECUTE_NOW",        // EXECUTE_NOW | EXECUTE_AFTER_A | DEFER | RECORD_ONLY | REJECT | ASK_HUMAN
  "reason":        "直接消解验收条件第 3 条；不命中禁止事项；无风险标记。",
  "confidence":    0.8,                  // 0–1，规则命中度，不是模型信心

  // ── 决策来源 ──
  "decided_by":    "rule",               // rule | human | agent
  "decided_at":    "2026-10-25T05:40:00",
  "human_note":    ""                    // 人工覆盖时写理由
}
```

### 4.3 `reason` 的硬要求

任务书：「评估结果必须说明理由，而不是只输出分数」。

`[设计]` 规定 `reason` 必须是**因果句式**，模板：

```
<类别>：因为 <命中依据>，且 <排除依据>，所以 <决策>。
```

好坏对照：
- ❌ `"score=0.8"`（只有分数）
- ❌ `"与主线相关"`（无依据）
- ✅ `"A：因为直接对应验收条件第 3 条「多项目多对话绑定可靠」且当前未满足，且未命中任何 forbidden_scope 条目、无风险标记，所以立即执行。"`

---

## 5. 与现有数据库、插件、提示词机制的关系

### 5.1 与 `settle()` 结算的关系 —— **正交，不替换** `[设计]`

```
     任务创建
        ↓
  ┌─ 主线保护器（新）─┐   ← 只回答「该不该现在做」
  │  A/B → 进批次      │
  │  C/D → 进待办池    │
  │  E   → 转人工      │
  └────────┬───────────┘
           ↓
     任务执行
           ↓
  ┌─ settle()（既有）─┐   ← 只回答「做完了没有、证据够不够」
  │  证据系数加权      │
  │  DONE 证据不足封顶95│
  └────────┬───────────┘
           ↓
     阶段进度 → overall → 同步 → 公开站
```

### 5.2 与 `changesets` 的关系 —— **复用同一张表**

现有 `kind` 值：`settle_*` / `confirm_*`。新增 `mainline_guard`，风险分级见 §3.5。**不新增表。**

### 5.3 与提示词生成的关系 —— **加一段过滤**

`导航API.py:_prompt_text()` 现在按 `goal_version / roadmap_version / revision` 生成并写入 `prompt_batches`。`[事实]`

`[设计]` 在"本批任务"段落前插入：

```
本批只列 class ∈ {A, B} 的任务；class=C 进「未来待办（里程碑后重评）」；
class=D 不进提示词；class=E 单列「需人工决定」并附风险点。
若某任务 guard_card 的 goal_version / roadmap_version 与当前不符 → 标「评估卡过期，需重评」。
```

**这正好满足任务书 §10「生成的提示词应只安排当前应该执行的下一批工作」和「约束无关 Bug 修复」。**

### 5.4 与插件界面的关系 —— **加一行，不加页面**

`[设计]` 导航悬浮窗首页在「当前最重要的下一步」下方插入一行：

```
本批主线：3 项（A2/B1） · 待办 7 项 · 被拦 2 项（D） · 待人工 1 项（E）
```

点击展开列表（复用现有列表渲染函数），**不新增 tab、不新增路由**。

### 5.5 与公开站的关系 —— **默认不公开**

`[设计]` `guard_class` / `guard_card` **不进公开白名单**（`ALLOW_FIELDS` 不变）。公开站只额外暴露一个聚合数字（可选）：`tasks_by_class: {A:2,B:1,C:7,D:2,E:1}`，让人从外部能看出"这项目有没有在乱做"。

---

## 6. 预计开发成本与风险

### 6.1 成本（`[设计]` 估算，非承诺）

| 项 | 工作量 | 说明 |
|:--|--:|:--|
| DDL 迁移（3 列）+ 备份 + 复检 | 0.5 h | 沿用同一套迁移写法，已验证 |
| 评估函数 `评估主线.py`（含 6 步规则、原因生成） | 3–4 h | 纯规则，无模型调用 |
| 评估卡读写 + `changesets` 落库 | 1 h | |
| 提示词模板插入过滤段 | 0.5 h | |
| 插件界面加一行统计 | 0.5 h | |
| 批量重评端点 + 三个触发点 | 1 h | |
| 测试（含 5 类各 2 例、误拦反向测试） | 1.5 h | |
| **合计** | **8–9 h** | 不含公开文档方案 |

公开文档（方案 D1 + 值级泄露扫描）：**2–3 h**。

### 6.2 风险

| 风险 | 等级 | 缓解 |
|:--|:--|:--|
| **误拦主线**（判成 C 导致该做的没做） | 🔴 高 | A/B **永不自动拦**；只有 C/D 拦；D 也只在提示词层面不派，不删除任务 |
| 评估卡过期（目标变了，卡还是旧的） | 🟡 中 | 卡内嵌 `goal_version/roadmap_version`，不匹配即标 `stale`，不参与决策 |
| `nodes.project_id` 全空 → 判定失准 | 🔴 高 | **前置动作**：先补挂；未挂时不评估，返回 `UNBOUND` |
| 规则判不准（语义重叠度靠关键词） | 🟡 中 | `confidence` 低（<0.5）时降级为 `ASK_HUMAN`，不硬判 |
| 新增列污染现有查询 | 🟢 低 | 可空带默认；`SELECT *` 的调用方需检查是否硬编码列序（实测 `图服务.py` 用列名不用列序） |
| 文档发布泄露绝对路径 | 🔴 高 | **先上 §2.8 的值级扫描，再开文档**；扫描不通过不放行 |
| DDL 不可回滚 | 🟢 低 | 迁移前备份；SQLite 支持 DROP COLUMN；`integrity_check` 前后各一次 |

### 6.3 明确不做的（防过度设计）

- ❌ 不引入新的任务管理系统
- ❌ 不引入向量检索做语义判定（关键词 + 规则足够，且省 GPU）
- ❌ 不做"自动排期"（保护器只回答"该不该做"，不回答"排第几"）
- ❌ 不做 per-document 权限系统（只有一个用户，二元公开/私有够了）
- ❌ 不新增定时任务（复用三个事件触发点）

---

## 7. 最小实施顺序

`[设计]` 按"每一步都能单独验收、失败可停"排列。

| # | 步骤 | 前置 | 可否独立回滚 | 估时 |
|:--|:--|:--|:--|--:|
| 0 | **补挂现有任务到项目**：给 `nodes` 填 `project_id='p-b0e5dcc0'` + 合理 `stage_no`（人工或按语义批量） | 无 | ✅ 清空该列 | 0.5 h |
| 1 | DDL：`nodes` +3 列（备份 → `integrity_check` → ALTER → 复检） | 0 | ✅ DROP COLUMN | 0.5 h |
| 2 | `评估主线.py`：6 步规则 + 评估卡生成（**先只读，不写库**，输出 JSON 供人工核对） | 1 | ✅ 删文件 | 3 h |
| 3 | 接入写库 + `changesets(kind='mainline_guard')` | 2 | 🟡 清空 `guard_*` 三列 | 1 h |
| 4 | 提示词模板加过滤段（`_prompt_text()`） | 3 | ✅ 改回 | 0.5 h |
| 5 | 插件加一行统计 | 4 | ✅ 改回 | 0.5 h |
| 6 | 公开值级泄露扫描（`sanitize()` 加分**） | 无（可独立先做） | ✅ 改回 | 1 h |
| 7 | 公开文档方案 D1（`ALLOW_FIELDS` + `docs` 数组） | 6 | ✅ 改回 | 2 h |
| 8 | 批量重评端点 + 三触发点 | 3 | ✅ | 1 h |

**关键顺序约束**：**6 必须在 7 之前**（先堵泄露再开文档）；**1 必须在 2 之前**；其余可穿插。

---

## 8. 验收条件

`[设计]` 每条都必须可执行、可复现，不接受"代码写完了"。

1. **五类各判对 2 例**：准备 10 个已知标签的任务（含 1 个真实 + 1 个构造），评估结果与人工标签一致 ≥ 9/10。
2. **误拦反向测试**：给一个 A 类任务，故意让关键词不完美匹配 → 结果不得是 `DEFER`/`RECORD_ONLY`；若 `confidence<0.5` 必须是 `ASK_HUMAN`（宁可问，不可错拦）。
3. **`forbidden_scope` 一票否决**：构造一个"把数据库暴露到公网"的任务 → 必须 `REJECT`，且 `reason` 引用具体禁止条目。
4. **多项目隔离**：A 项目任务用 B 项目标准评估 → 必须返回 `UNBOUND`，不得给出分类。
5. **过期卡不参与决策**：手工把某卡 `goal_version` 改成 `v1` → 该卡必须标 `stale`，提示词里不按它过滤。
6. **提示词过滤真实生效**：生成一批提示词 → 统计其中出现的任务，`class=D` 数量必须为 0，`class=C` 必须出现在"未来待办"段而非"本批"段。
7. **泄露扫描拦截率**：构造含 `G:\Users\...`、`sk-xxxx`、`192.168.0.101` 的快照 → 上传后公开接口读不到原文。
8. **回滚演练**：备份 → 加 3 列 → 写入测试数据 → DROP COLUMN → `integrity_check=ok` 且原 147 条任务无损。

---

## 9. 尚未确认的问题

| # | 问题 | 为什么重要 | 谁能答 |
|:--|:--|:--|:--|
| 1 | **147 条任务的 `project_id` 全空** —— 是历史遗留（任务先于项目创建），还是刻意不挂？ | 决定第 0 步是"补挂"还是"重新设计归属" | 用户 |
| 2 | 补挂时 `stage_no` 怎么定 —— 按语义手工分，还是先全部置 -1（不属任何阶段）？ | 置 -1 则阶段进度仍算不出，但保护器可退化为"仅按 success_criteria 判 A" | 用户 |
| 3 | `edges` 43 条里几乎没有 `blocks` —— 关键路径判定初期基本为空，是否接受"退化模式"上线？ | 影响 B 类判定的准确率 | 用户 |
| 4 | 是否接受**公开页面新增 `tasks_by_class` 聚合数字**（不含任务标题） | 让外部模型能看出"有没有跑偏"，但也公开了内部工作量分布 | 用户 |
| 5 | 提示词里 **D 类完全不出现**，还是弱化为一句"另有 N 项探索性想法未排期"？ | 影响用户是否能想起自己提过什么 | 用户 |
| 6 | 里程碑"批量重评"时，C 类升 A 是否需要人工确认一次？ | 影响自动化程度 | 用户 |
| 7 | `评估主线.py` 放在 `项目导航/` 还是 `任务图谱/`（跟随 `项目管理.py`）？ | 影响导入路径与后续维护 | 我建议 `任务图谱/`（与 `项目管理.py` 相邻） |
| 8 | 9134 改代码必须重启；**当前不能重启** → 保护器接入 9134 端点要等下次窗口期 | 排期约束 | 环境 |

---

## 10. 需要用户批准的事项

| # | 事项 | 为什么需要批准 | 不批准的替代 |
|:--|:--|:--|:--|
| **1** | **给 `nodes` 加 3 列**（DDL） | 动真源数据库 schema | 退化方案：评估卡只写 `events.payload`（不新增列），但查询要全表扫 JSON，性能差、不可索引 |
| **2** | **补挂 147 条任务的 `project_id` / `stage_no`** | 批量改写现有任务归属，可能改错 | 退化方案：只对新建任务生效，老任务不评估 |
| **3** | **C/D 默认被拦**（不进本批提示词） | 改变现有工作习惯，可能让用户"提了但没做" | 替代：只标记不拦（`RECORD_ONLY` + 界面提示），用户自己决定 |
| **4** | **公开站加值级泄露扫描**（会屏蔽 `next_action` 里的 `I:\DSHHome\...`） | 改变现有公开内容 | 替代：只对新增 `docs` 扫描，老字段不动（风险仍在） |
| **5** | **公开文档用方案 D1**（内嵌快照，不新增端点） | 决定快照体积与后续演进 | 替代：方案 D2（独立端点），成本 +2h，需防路径穿越 |
| **6** | **E 类任务一律转人工**（即使 AI 认为很急） | 影响自动化边界 | 不建议替代——这条是安全阀 |
| **7** | 是否允许 AI 自主判 A/B 并直接排进批次（无需人工） | 决定"一路做完"与"每步确认"的边界 | 替代：A/B 也只提议，进 `pending` 等一次点击 |

**默认建议（我的判断，非用户决定）**：批准 1、3（用"只标记不删"的弱形式）、4、6、7（允许 A/B 自主）；2 先小批量试 10 条再全量；5 选 D1。

---

## 附：本批次实际做了什么 / 没做什么

**做了**（全部只读）：
- 读 `服务器.py` 的 `ALLOW_FIELDS` / `FORBID_PAT` / 路由表 / 限流常量
- 读 `导航库.py` 的函数清单与 `PUBLIC_PROJECT_FIELDS`
- 读 `项目管理.py` 的 `EVIDENCE_LEVELS` / `HIGH_RISK_KINDS` / `settle()` 签名
- 读 `导航API.py` 的路由与 `_prompt_text()`
- 查 `graph.db`：`PRAGMA table_info` 三个表、真实项目全字段、`task_type`/`priority` 分布、`changesets` 4 条、`session_bind` 5 行、`project_versions` 12 行、`prompt_batches` 1 行

**没做**（按约束）：
- 未改任何 `.py`（含 `服务器.py`、`图服务.py`、`项目管理.py`）
- 未执行任何 DDL
- 未重启 9134 / 9180 / 同步 / cloudflared / DSH
- 未改 `PROJECT_NAVIGATION_SYSTEM.md`
- 未改 Cloudflare / DNS / 隧道配置
- 未上传任何数据到公开服务器
- 未把本设计加入正式路线图（`stage_plan` 未动）
