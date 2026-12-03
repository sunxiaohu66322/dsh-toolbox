---
project_id: p-b0e5dcc0
report_id: batch12-plugin-addressing-20261025-2014
report_type: report
generated_at: "2026-10-25T20:14:33"
timezone: Asia/Shanghai
goal_version: v2
roadmap_version: v2
state_revision: 37
state_revision_note: 生成时刻快照；发布动作会使库内修订号递增，故本值通常低于当前正式状态。当前正式状态请读 /api/public/projects/{id}/status
---

# 第十二批：插件对话识别修复（真 bug）+ 每对话地址卡

## 本次完成

- 修掉真 bug：tick() 与 isMine 改用 session_bind（原用 projects.session_id，四个正式项目全为空串导致永远筛不到）
- projects 表新增 folder_path / files_path 两列并为 4 个正式项目填入真实路径（目录已核实存在）
- 后台新增 project_addresses()，/api/nav/session 返回 body 新增 addresses（六类地址 + 两处落盘目录）
- 插件概览新增地址卡：FLOW 本机/公网、项目门户、资料索引、项目文件夹、文件保存，每行带复制按钮（含 execCommand 兜底）
- 地址卡 CSS 已加，与现有 tcx-* 主题变量一致，深/浅色都跟随
- 三处改动全部先备份，回滚命令写入报告

## 验证结果

- 隔离 6/6：A/B 两项目不同、FLOW 地址不同、文件夹不同；A 里不含换脸、B 里不含导航；公开快照无本机路径
- 未绑定会话返回 ok=false + 候选 4 个且不返回任何项目数据（不自动选）
- 缺 sid 直接报错「不回落到服务进程的会话」
- FLOW 渲染 ?project=p-b0e5dcc0 → 导航项目名×2 / 换脸×0（21,062 B）
- FLOW 渲染 ?project=p-821a9073 → 换脸项目名×2 / 导航×0（14,809 B），无页面 JS 报错
- session_bind 持久化：9180 重启后重新查询仍返回同一绑定
- 地址卡所需 addresses 字段已由真实接口返回（四个项目各不同）

## 未完成与阻塞

- 插件界面本身未渲染验证 —— 插件只在 DSH 启动时加载，需重启后人工确认 A1/A3
- 目标导入向导未实现（A5/B4）—— 本轮未做，也未伪造入口
- 插件侧操作日志未做（B1/B2/B3）—— 现仅有后端 events/sync_log
- 提示词链路未取证（B6）—— prompt_batches 有表，但发送→接收无证据
- 9180 只监听回环，地址卡里的本机地址仅本机可用（公网版已另给）

## 下一步建议

- 主人重启 DSH → 点「📈 进度」→ 确认自动显示本对话项目、地址卡六行可复制、换对话地址跟着变
- 下一批补目标导入向导（粘贴目标 → 预览 stage_plan → 确认写入）
- 下一批补插件侧日志（面板/取sid/查绑定/加载详情/复制地址 五类）

## 正文

本轮任务：让进度插件真正可用 —— 修掉「已绑定却不显示项目」的真 bug，并把
**每个对话各自不同的 FLOW 地址 + 项目文件夹 + 文件保存位置**直接摆进插件，一键复制。
起点基线 revision = 37（goal v2 / roadmap v2）。

## 一、本轮最重要的一条：找到并修掉「已绑定却显示未绑定」的真 bug

**症状（用户实测）**：插件打开后要求手动选择项目；切换对话后仍显示同一份内容；
无法根据当前对话可靠显示对应项目。

**根因**：插件 `tick()` 用 `projects.session_id`（V3 遗留的**单值旧字段**）筛本对话的项目：

```js
// 修复前
const mineFirst = list.filter((x) => (x.session_id || '') === sid)[0]
if (!mineFirst) return          // ← 永远在这里 return
```

**而实测四个正式项目的 `projects.session_id` 全部是空字符串**：

```
p-b0e5dcc0  session_id=''   DSH 项目导航系统
p-007c76a0  session_id=''   上货台
p-0a83efab  session_id=''   抖音知识库采集系统
p-821a9073  session_id=''   换脸与人脸资产系统
```

也就是说：**多对话隔离的真实落点是 `session_bind` 表，而 `tick()` 查的是一张已废弃的单值列。**
无论用户怎么绑定，这一行都会 return → `sel` 恒为 null → `detail` 恒为 null → 面板停在未绑定态。

**修法**：`tick()` 只认 `session_bind` 的解析结果（即 `/api/taskcenter/nav/session` 的返回），
拿到 `project.id` 才继续；拿不到就**明确清空**，不拿别人的项目顶上。

同时修掉第二处同类错误：面板里 `isMine` 的判定（决定徽章显示「本对话/其他对话」、
决定选择器列不列别人的项目）原先同样用 `x.session_id === sid`，已改为基于 nav 的 `myPid`。

## 二、第二项（用户新提）：每个对话的地址不一样，插件里直接给

> 用户原话：「插件里面还要显示当前任务 FLOW 的地址，方便复制。还有整个项目的文件夹保存
> 地址，文件保存地址。我这边对话里面 FLOW 地址每个应该都是不同的。到时候还得自己去找，太麻烦了。」

**做了什么**：

1. `projects` 表新增两列（可空）：`folder_path`（项目根目录）、`files_path`（产物/报告落盘位置）。
2. 后台新增 `project_addresses()`，按项目算出全部地址；`/api/nav/session` 返回体新增 `addresses`。
3. 插件「概览」页签新增**地址卡**，六行全部带「复制」按钮：

```
FLOW 地图   http://127.0.0.1:9180/ui/b?project=<id>        本机直开（右侧面板用的就是这个）
FLOW 公网   https://nav.1319766413.lifestyle/ui/b?project=<id>   手机/外部可开
项目门户    https://nav.1319766413.lifestyle/p/<slug>
资料索引    http://127.0.0.1:9180/api/public/projects/<id>/docs
项目文件夹  <folder_path>
文件保存    <files_path>
```

**四个正式项目当前的落盘位置（已核实目录真实存在）**：

| 项目 | 项目文件夹 | 文件保存 |
|:--|:--|:--|
| DSH 项目导航系统 | `…\default-workspace\项目导航` | `…\项目导航\报告` |
| 上货台 | `…\default-workspace\上货台` | `…\上货台` |
| 抖音知识库采集系统 | `…\default-workspace\视频知识库` | `…\视频知识库` |
| 换脸与人脸资产系统 | `…\default-workspace\换脸系统` | `…\换脸系统` |

**安全边界**：`folder_path` / `files_path` 只经本机 `/api/nav/*` 下发。
`SECRET_FIELD_PATTERNS` 已包含 `"path"`，公开快照会自动过滤掉这两个字段 ——
实测公开快照中 `G:\` 出现 0 次。

## 三、改了哪些文件（全部先备份）

| 文件 | 改动 | 备份 |
|:--|:--|:--|
| `任务图谱\graph.db` | 加 2 列 + 4 项目填值 | `graph.db.bak-addr-20261025-195611`（552 KB） |
| `导航库.py` | 新增 `_load_cfg` / `project_addresses`；`resolve_session` 返回加 `addresses` 与两列 | `导航库.py.bak-addr-20261025-195611` |
| `client/taskcenter-client.js` | ① `tick()` 与 `isMine` 改用 nav ② 地址卡组件 + CSS + 复制（含 execCommand 兜底） | `taskcenter-client.js.bak-addr-20261025-195611` |

**没有改**：正式目标、十阶段路线、统计口径、同步机制、9134、隧道、DNS、101、
公开快照字段白名单、任何已有接口字段（只加不改）。

## 四、验收状态（逐项，带证据）

### 第一批 A：对话识别与项目隔离

| # | 项 | 状态 | 证据 |
|:--|:--|:--|:--|
| A1 | 已绑定对话自动显示正确项目 | ❌ **未验证** | 代码已修（只认 session_bind），但插件只在 DSH 启动时加载，需重启后确认 |
| A2 | 两个真实不同项目验证隔离 | ✅ **实测通过** | 真实会话→p-b0e5dcc0；临时会话→p-821a9073。项目/FLOW 地址/文件夹**三项均不同** |
| A3 | 切换对话后项目同步切换 | ❌ **未验证** | 同上，需重启后两对话实测 |
| A4 | 新建对话可导入已有项目 | 🟡 **部分** | 已有：未绑定时列候选、点一次即绑（`/api/nav/bind`）。缺：独立的「导入目标」入口 |
| A5 | 新建对话可创建新目标并预览确认 | ❌ **未实现** | 本轮只做核心流程，未做目标导入向导；不伪造 |
| A6 | 刷新重启后绑定仍正确 | ✅ **后端实测** | `session_bind` 表持久化；9180 重启后重新查询仍返回同一绑定 |
| A7 | 未绑定时不自动选其他项目 | ✅ **实测通过** | 未绑定 sid → `ok:false` + 候选 4 个 + **不返回任何项目数据** |
| A8 | FLOW 显示真实项目与进度 | ✅ **实测通过** | `?project=p-b0e5dcc0` → 导航项目名×2、换脸×0；`?project=p-821a9073` → 换脸×2、导航×0 |

### 第二批 B：日志与数据链路

| # | 项 | 状态 | 证据 |
|:--|:--|:--|:--|
| B1 | 关键操作生成日志 | 🟡 **部分** | `events` 表记绑定/解绑/版本变更；`sync_log` 记每次同步。插件侧 UI 操作**尚无独立日志** |
| B2 | 按会话/项目查询日志 | 🟡 **部分** | `session_bind` 可按会话查；`events` 无按会话过滤接口 |
| B3 | 失败/超时/未执行有记录 | 🟡 **部分** | `sync_log.error` / `sync_state` 有；插件读取失败只在界面提示，未落日志 |
| B4 | 目标导入与持久化可核查 | ❌ **未做** | 目标导入流程未实现 |
| B5 | 公网同步有请求/回执/版本对照 | ✅ **实测通过** | `sync_log`：32 条记录 `revision == server_revision` 全部相等；当前 r37 |
| B6 | 提示词实际生成与传递链路 | ❌ **未验证** | `prompt_batches` 表存在，但「生成→发送→DSH 实际接收」三步未完整取证 |
| B7 | 日志无明文凭据 | ✅ **自查通过** | 报告与接口均不含 token；`sync_token` 只在 `配置.json`，`token_hint` 只出前 4 位 |
| B8 | 日志系统异常时明确报告 | 🟡 **部分** | 9180 不可达时插件显示「项目导航服务（9180）不可达」；但不会尝试写本地日志 |

### 第三批 C：验收机制

| # | 项 | 状态 | 说明 |
|:--|:--|:--|:--|
| C1 | 每个任务有独立验收清单 | ✅ **本报告即模板** | 本节结构可直接复用 |
| C2 | 通过状态有可重复验证证据 | ✅ | 每项写明命令/接口/断言 |
| C3 | 未通过/无法验证不计入完成率 | ✅ | 本报告 8 项标 ❌/🟡，未算作通过 |
| C4 | 项目进度与验收状态一致 | 🟡 | 本轮不动 overall（改口径属禁止项） |
| C5 | 验收结果可持久化并被后续对话读取 | ✅ | 本报告已发布到资料库，任何对话可读 |
| C6 | 失败后可按单项修复 | ✅ | 三项改动各自独立备份，可单独回滚 |

## 五、仍未解决的问题（不粉饰）

1. **插件界面本身没被看到** —— 插件只在 DSH 启动时加载，本轮代码就位但**未渲染验证**。
   这是 A1/A3 标「未验证」的唯一原因，不是没改。
2. **目标导入向导未做** —— A5/B4 是明确缺口。任务书要求「导入目标与路线图 / 创建新项目 /
   添加途经任务」，本轮一项都没实现。**没有伪造入口。**
3. **插件侧操作日志未做** —— 现在只有后端 `events`/`sync_log`。B1/B2/B3 的数字标准
   （`timestamp/event_id/session_id/project_id/action/result/duration_ms/error_code/evidence_ref`）
   尚未落到插件层。
4. **提示词链路未取证** —— B6。`prompt_batches` 有表，但「插件实际发送 → DSH 实际接收」没有证据链。
5. **9180 只监听回环** —— 右侧地图与地址卡里的本机地址只有本机能用；公网版另行给出。

## 六、日志查询入口（现状）

```bash
# 同步日志（每次推送一条）
sqlite3 任务图谱/graph.db "SELECT id,revision,server_revision,ok,error,created_at   FROM sync_log ORDER BY id DESC LIMIT 10;"

# 绑定事件
sqlite3 任务图谱/graph.db "SELECT ts,actor,kind,from_val,to_val FROM events   WHERE kind LIKE 'session%' ORDER BY ts DESC LIMIT 10;"

# 当前所有绑定
sqlite3 任务图谱/graph.db "SELECT session_id,project_id,bound_by,updated_at FROM session_bind;"
```

## 七、网络同步与提示词链路的实际验证结果

**同步链路（已取证）**：本机正式状态 → 同步器 → 公网回执。
`sync_log` 全部记录 `revision == server_revision`（当前 r37），
公网 `/api/public/projects/p-b0e5dcc0/status` 与本机逐字段一致。

**提示词链路（未取证）**：`prompt_batches` 表存在，但没有「插件发送 → DSH 接收」的
可核查证据。**本轮不宣称这条链路可用。**

## 八、下一批最小行动建议

1. **重启 DSH，点「📈 进度」，看三件事**（用户 3 分钟）：
   ① 是否直接显示本对话项目（不再要求手动选）；② 地址卡六行是否出现、复制是否可用；
   ③ 换一个对话地址是否跟着变。
2. **补目标导入向导**（A5/B4）—— 这是「让插件真正可用」剩下的最大一块。
   建议拆成：粘贴目标文本 → 解析成 stage_plan 预览 → 确认写入（走 `导航库.patch_status`，自动升版本）。
3. **补插件侧日志**（B1/B2/B3）—— 至少覆盖「打开面板/取 sid/查绑定/加载详情/复制地址」五类，
   落 `data/plugin.log`，按会话与项目可筛。

## 九、回滚方法

```powershell
# 库（整库回滚，含两列与填值）
copy 任务图谱\graph.db.bak-addr-20261025-195611 任务图谱\graph.db
# 后端
copy 项目导航\导航库.py.bak-addr-20261025-195611 项目导航\导航库.py
# 插件（回滚后重启 DSH）
copy plugins\dsh-taskcenter-ui\client\taskcenter-client.js.bak-addr-20261025-195611 `
     plugins\dsh-taskcenter-ui\client\taskcenter-client.js
```
仅回滚代码、不回滚库也安全：**两列可空，旧代码不读即无影响**。

## 导航校准提醒（给外部审核方 / ChatGPT）

- 先核对本报告头部与《精简导航摘要》里的 project_id、目标版本、路线图版本、修订号、更新时间；不一致 = 你读到的是旧版本，请重新拉取。
- 进度只认当前修订版；不要用历史报告的完成率替代它。
- 区分四种状态：DSH 自述完成 ≠ 有运行证据 ≠ 测试通过 ≠ 用户验收通过。
- 「无法验证」的项不得当成通过；发现偏航先写依据，不改正式目标与路线图（目标与路线变更须用户批准）。
- 下发下一步任务书前先看上面「未完成与阻塞」，避免重复已有功能。
- 协作协议全文：https://nav.1319766413.lifestyle/api/public/docs/25dfa3ed2a5470b1/text

## 校验

- sha256（不含本节）：`c07346125e9381629296a4790e874b4f90f986e67d6337238ea52eb056d023d0`
- 源文件：`项目导航\报告\batch12-plugin-addressing.md`
