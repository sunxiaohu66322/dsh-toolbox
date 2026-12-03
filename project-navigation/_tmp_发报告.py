# -*- coding: utf-8 -*-
import sys, json, io
sys.path.insert(0, r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\项目导航")
sys.stdout.reconfigure(encoding="utf-8")
import 报告

body = """
## 一、结论摘要

本轮为**重启后验收**，共 22 项检查：**接口/自动化通过 14 项**、**无法亲验 4 项**、**新发现缺陷 4 项**。

必须分清三类结果（任务书要求）：

| 类别 | 数量 | 含义 |
|:--|--:|:--|
| 已通过（接口/自动化实测） | 14 | 有明确响应或数值证据 |
| 未能亲验（需人工点击） | 4 | 插件界面渲染、A/B 渲染与交互 |
| 本轮新发现问题 | 4 | 见第五节 |

**不存在"已亲自点击验证"项** —— 本轮 CDP 调试端口（9222）未运行，本模型也无法读取截图，所有界面级确认均标记为待人工。

---

## 二、已通过（接口/自动化，附实测值）

| # | 检查 | 结果 |
|:--|:--|:--|
| 1 | 9180 导航服务 | `/health` → ok，4 项目 / 89 文档 |
| 2 | 9134 图服务 | `{"status":"ok","db":true,"dist":true}` |
| 3 | 公网 /health | 200 · 1043ms |
| 4 | 公网 /ui/a | 200 · 746ms |
| 5 | 公网 /ui/b | 200 · 738ms |
| 6 | 公网 /p/dsh-navigation | 200 · 10,852B · 789ms |
| 7 | 会话绑定（真实 sid） | `ok:true` → p-b0e5dcc0 · overall 97.7 · rev 26 · batch-1 · bound_by=human |
| 8 | 无 sid | `ok:false` + `缺少会话标识` + candidates 空，**不返回任何项目** |
| 9 | 未知 sid | `ok:false` + `该会话尚未绑定项目` + **4 个候选但绝不自动选** |
| 10 | 资料索引 | `count=35`，index_updated_at 13:27:32 |
| 11 | 暂缓池 | `mode=observe` · cards=10 · auto_blocked=0 |
| 12 | 路线图阶段数 | **10 阶段**（pct 100/100/85/100/100/100/100/100/92/100） |
| 13 | 公开状态 | tasks_total=11 · dist {PLANNED:1, DONE:8, ACTIVE:1, INBOX:1} |
| 14 | 公开快照泄密复核 | tasks_brief 仅 7 字段（id/title/status/progress/stage_no/task_type/blocked），**无会话信息；本机绝对路径 0 处** |

---

## 三、未能亲验（需用户点击）

| # | 项目 | 为什么不能亲验 |
|:--|:--|:--|
| 1 | 插件三页签实际渲染（导航/资料/暂缓池） | CDP 9222 未运行；本模型读不了截图。仅能证明**代码层已含三页签**（`DocsTab`×2、`GuardTab`×2、`资料`×11、`暂缓池`×5）与 host 半 `/nav/` 转发存在 |
| 2 | 资料页正文/图片/下载的界面可用性 | 接口层已验（35 份、图片 raw 可达），**界面按钮行为未验** |
| 3 | 人工放行按钮的界面点击 | 接口与写库路径上轮已验，本轮界面未验 |
| 4 | A/B 的展开收起、B 的缩放平移、半屏可读性 | 只能证明 200 + `/ui/assets/index-D4WwtZya.js` 可加载；渲染需浏览器实测 |

---

## 四、会话绑定调查（现实结论，修正上一批判断）

**代码事实**（`导航库.py`）：

```
L61 current_session(): --session=X  >  DSH_SESSION_ID 环境变量  >  空串
L74 _sess(sid):        (sid or current_session()).strip()
L123 resolve_session(): sid 为空 → {"ok":false,"error":"缺少会话标识"}
```

**插件侧**：`taskcenter-client.js` 走 `?sid=` 查询参数（L741），不发送 `X-DSH-Session` 头 —— 实测该头被服务端忽略。

**关键修正**：上一批报告称"不带 sid 会回退到 9180 进程会话"。本轮实测**无 sid 返回「缺少会话标识」，没有回退**。原因不是代码被改过，而是 **9180 的启动方式变了**：

- 上一批：9180 从 DSH 工具 shell 启动 → 继承 `DSH_SESSION_ID` → 回退取到该值
- 本轮：9180 由计划任务启动（环境干净）→ 取不到 → 返回"缺少标识"

**所以真实缺陷不是"必现回退"，而是"行为取决于启动环境"** —— 同一个请求，从不同方式启动的服务会得到不同答案。这比"必现 bug"更隐蔽。

**当前绑定**：`session-4f57cefc-5421-4a8e-b204-ccc1ab04be09` → `p-b0e5dcc0`（batch-1，human，2026-10-25T05:06:19）。

`session_bind` 共 5 条，其中 4 条是 E2E 测试残留（session-e2e-*），已隔离在测试项目上，不污染正式项目。

---

## 五、本轮新发现问题（4 项）

### D1 · 重启后 9180 与 cloudflared 均未启动（严重）

```
重启后实测：9180 无监听、cloudflared 无进程 → 公网全断
计划任务「DSH项目导航 (开机)」：
  LastRun = 11/30/1999 00:00:00   ← 从未运行
  LastTaskResult = 267011          ← 0x41303「任务尚未运行」
  Trigger = MSFT_TaskLogonTrigger  ← 登录时触发，不是开机触发
```

**后果**：只要不是"注销后重新登录 Windows"，导航服务与公网链路都不会自动起来。本轮是手工 `Start-ScheduledTask` 恢复的（9180 pid 37040、cloudflared pid 50928）。

**建议**：触发器改「开机 + 登录」双触发，或加 DSH 启动钩子；并补一条健康自愈（探活失败重启，参考 vlm 的 `ensure_up` 思路）。

### D2 · 无 sid 行为依赖启动环境（见第四节）

### D3 · 项目表残留大量测试项目

19 个项目中约 13 个是 `验收-*` / `页面验收-*` / `E2E测试*` 残留（如 p-146be8ad、p-687d1ba1、p-26140c51）。当前候选列表靠"goal 非空"过滤到 4 个，但库内仍脏，长期会干扰统计与候选。

**建议**：加 `is_test` 标记或软删除（`is_deleted=1`），不动数据本身。

### D4 · `/api/public/projects/{id}` 顶层 `freshness` 恒为 null

快照接口返回 `freshness: null`，该字段只在 `/status` 接口里有值。若前端按顶层取值会得到空。

---

## 六、V3 最小修复方案（只调查，未实施）

### P1 · 是否新增会话绑定状态字段

**建议：不新增表；可选加 1 列。**
- 现状：`session_bind` 已有 session_id / project_id / batch / bound_by / confidence / note / created_at / updated_at
- 缺口：无法回答"这个会话最后一次活跃是什么时候"
- 最小增量：加 `last_seen_at TEXT`（1 列，全 NULL，零破坏），在 `resolve_session` 命中时顺手 UPDATE
- 回滚：`UPDATE session_bind SET last_seen_at=NULL` + 可留空列（SQLite 删列需重建，不建议）

### P2 · 无 sid 时改为明确报错（去掉回退）

**建议：做。优先级最高。**
- 改动：`resolve_session()` 入口不再调用 `_sess(None)` 而是要求显式 sid；`_sess()` 的空值回退仅保留给 CLI（脚本用 `--session=`）
- 范围：`导航库.py` 约 3–5 行 + `导航API.py` 入口校验
- **兼容性关键**：插件**总是**带 `?sid=`（L741），所以改服务端**不会破坏现有插件** —— 上一批担心的"必须同批上线"可以放宽为"服务端先改即可"
- 回滚：备份后覆盖回原文件 + 重启 9180（约 10 秒）
- 测试：无 sid → 400/`缺少会话标识`；真实 sid → 同一项目；未知 sid → 候选列表
- 需重启：**只需重启 9180，不需重启 DSH**

### P3 · 插件与服务端协调上线

- 因 P2 不影响现有插件，可采用"服务端先上、插件后跟"
- 需同步改的是**界面文案**：未绑定时应明确写"本对话未绑定项目，请点选"，而非静默显示第一个项目（`taskcenter-client.js` L784 有 `|| list[0]` 兜底 —— 这是另一处隐患，建议一并去掉）

### P4 · 公开快照排除会话级任务

- **实测已满足**：`tasks_brief` 仅 7 个字段，无任何会话标识；本机路径 0 处
- 剩余动作：把"`tasks_brief` 字段白名单"写成显式常量并加一条断言测试，防止未来加字段时误带

---

## 七、仍需人工点击的清单（4 项）

1. 打开任意对话 → 点输入框右侧「📈 进度」→ 确认浮卡显示「DSH 项目导航系统」+ 目标 v2 / 路线图 v2 / 修订 r26
2. 依次点「资料」页签 → 15+ 份文档 → 点一份文本看正文、点一张图片看显示、点下载
3. 点「暂缓池」→ 确认 10 张卡与分类/理由显示；**不要真的点放行**（会写库）
4. 打开 `/ui/a` 与 `/ui/b` → 确认 10 个阶段可展开收起、B 可缩放平移、半屏文字可读

---

## 八、下一批建议

1. **【最高】修 D1**：计划任务改双触发 + 加探活自愈 —— 否则每次重启都要人工救一次
2. **【高】做 P2**：去掉无 sid 回退（含 `|| list[0]` 兜底）
3. **【中】清 D3**：测试项目软删除
4. **【中】修 D4**：`freshness` 提到顶层或前端只读 status
5. **【低】补 P1 的 last_seen_at**
"""

done = [
  "重启后恢复 9180（pid 37040）与 cloudflared（pid 50928）",
  "完成 22 项验收检查并分类记录",
  "查清会话绑定的真实行为并修正上一批的误判",
  "复核公开快照无会话信息、无本机绝对路径",
  "形成 V3 四项最小修复方案（未实施）",
]
verified = [
  "会话绑定：真实 sid → ok:true → p-b0e5dcc0（97.7% / rev 26）",
  "无 sid → 缺少会话标识，candidates 空",
  "未知 sid → 候选 4 个且不自动选",
  "路线图 10 阶段，数据库未被改成 7 阶段",
  "资料 35 份、暂缓池 10 卡 mode=observe auto_blocked=0",
  "公网 4 个地址全 200（738–1043ms）",
  "tasks_brief 无会话字段、绝对路径 0 处",
]
pending = [
  "【严重】9180/cloudflared 重启后不自启：计划任务 LastRun=1999（从未运行），触发器是登录而非开机",
  "【未验】插件三页签的界面渲染与点击 —— CDP 9222 不在，无法亲验",
  "【未验】A/B 的展开收起、缩放平移、半屏可读",
  "【缺陷】无 sid 行为取决于 9180 启动环境（代码 `_sess(None)` 回退仍在）",
  "【缺陷】19 个项目中约 13 个是测试残留",
  "【缺陷】/api/public/projects/{id} 顶层 freshness 恒为 null",
  "【隐患】taskcenter-client.js L784 有 `|| list[0]` 兜底，未绑定时会静默选第一个项目",
]
next_steps = [
  "修 D1：计划任务改「开机 + 登录」双触发 + 探活自愈脚本",
  "做 P2：去掉 resolve_session 的环境变量回退，无 sid 明确报错（只重启 9180，不动 DSH）",
  "清理 D3：测试项目软删除，不动数据",
  "修 D4：freshness 提到快照顶层",
  "人工点验插件三页签（4 项清单）",
]

path = 报告.write_report(
    slug="batch7-restart-acceptance",
    title="重启后导航系统验收报告（第七批）",
    kind="acceptance",
    body=body,
    goal_version="v2",
    roadmap_version="v2",
    revision=26,
    done=done, verified=verified, pending=pending, next_steps=next_steps,
)
print("[written]", path)
res = 报告.publish_report(path, name="重启后导航系统验收报告（第七批）", note="22 项验收 + 4 项新发现缺陷")
print("[publish]", json.dumps({k: v for k, v in res.items() if k != "doc"}, ensure_ascii=False)[:600])
vv = 报告.verify_public(path)
print("[verify]", json.dumps({k: (v if not isinstance(v, str) or len(v) < 120 else v[:120]) for k, v in vv.items()}, ensure_ascii=False)[:600])
