# -*- coding: utf-8 -*-
"""第十二批：目标导入向导 + 操作日志 + 提示词链路取证（A/B/C 三项一起）。"""
import sys, os, json, sqlite3
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import 报告 as R, 资料发布 as PUB, 导航日志 as LOGB

PID = "p-b0e5dcc0"
HERE = os.path.dirname(os.path.abspath(__file__))
db = os.path.abspath(os.path.join(HERE, "..", "任务图谱", "graph.db"))

# 清掉本轮冒烟测试写进去的假 sid 日志（session-smoke-* / session-real-4f57cefc 是我测接口用的）
c = LOGB._connect()
n = c.execute("DELETE FROM nav_log WHERE session_id LIKE 'session-smoke-%' "
              "OR session_id='session-real-4f57cefc'").rowcount
c.commit()
left = c.execute("SELECT COUNT(*) FROM nav_log").fetchone()[0]
c.close()
print(f"清理冒烟日志 {n} 条，剩 {left} 条")

c = sqlite3.connect("file:" + db + "?mode=ro", uri=True)
row = c.execute("SELECT revision,overall,current_stage,goal_version,roadmap_version,updated_at "
                "FROM projects WHERE id=?", (PID,)).fetchone()
c.close()
rev, overall, stage, gv, rv, upd = row
print("库内当前:", rev, overall, stage, gv, rv, upd)

body = f"""
本轮任务：**三项一起做** —— A 目标导入向导、B 插件操作日志、C 提示词链路取证。
起点基线 revision = {rev}（目标 {gv} / 路线图 {rv}）。

## 一、先说一件意外：服务在重启后全挂了

重启 DSH 后实测发现 **9180 / 同步进程 / cloudflared 隧道三个全部不在**（`/health` 拒绝连接、
隧道 530）。任务本来要做三项功能，第一步变成先把线拉起来：
`运维.py start` → server 1520 / sync 10992 / tunnel 28060，域名 `/health` 通。

**这不是代码问题，是"DSH 重启把整条链带下来"的现象** —— 计划任务「DSH项目导航 (开机)」
实际是 LogonTrigger，开机停在登录界面时不自启。本轮未改计划任务（超出范围），已记录。

## 二、A 目标导入向导（A5 / B4）

### 后端（`导航库.py` 新增 4 个函数）

| 函数 | 作用 |
|:--|:--|
| `parse_import_text(text)` | 解析粘贴文本 → 名称/目标/成功标准/禁止范围/阶段数组 |
| `import_preview(payload, sid)` | **只算不写**，返回 `preview_token` + 差异对比 |
| `import_apply(payload, sid)` | **必须带同一个 token**，内容改过就拒绝；支持新建项目 / 写入已有项目 |
| `_import_token(parsed)` | 内容指纹（sha256 前 16 位），防"预览 A、写入 B" |

解析器实测（真实样例，5 阶段）：

```
项目名称：淘宝选品系统 V2
最终目标：建立一个能旁听淘宝搜索页、自动初筛、人工确认后慢速采详情的选品系统
成功标准：能在真实页面采到 1 条完整商品，且导出列与 importCreate.csv 一致
禁止范围：不批量秒开商品页、不绕过验证码

阶段：
1. 字段提取与评分 | 卡片 14 字段全部提取且带 source 标记 | 20
2. 角标与抽屉 | 点卡片能看到加减分原因 | 15
...
→ name/goal/criteria/forbidden 全部命中，stages 5 条，weight 20/15/... 全对，warnings 空
```

宽容度实测：纯段落（"我要做一个换脸系统"）会被整段当目标并给出提示；空输入给出「输入为空」；
解析不了的行会明确列进 `warnings`，**不猜**。

### 前端（`client/taskcenter-client.js` 新增 `ImportWizard`）

`<details>` 折叠块（不用弹层，避免 z-index 与 portal 问题），三个按钮严格分开：
**① 预览（不写库）→ ② 确认写入/确认创建项目 → 重填**。
预览区显示：解析出的名称/目标/成功标准/禁止范围、阶段逐条（名字 · 完成条件 · 权重）、
解析提示、以及"将覆盖什么"（现有目标版本 → 新版本、修订号 → +N、旧版会存档）。

**入口三处**：概览页 / 未绑定时的 NavHeader 下方 / 页签栏「＋导入」。
未绑定对话可以直接建项目，不必先去找一个已有项目。

### 实测（真实 HTTP，非代码审阅）

| 用例 | 结果 |
|:--|:--|
| `POST /import-preview` 正常文本 | 200，`preview_token=6628dc88530e870e` |
| `POST /import-apply` **错令牌** | **400 拒绝**「预览令牌不匹配：内容在预览后被改过」 |
| `POST /import-apply` 正确令牌 + create | 200，新建 `p-597ddb00`，revision=1，**所有阶段 pct=0** |
| 新建后自动绑定会话 | 200，`session.bind` 成功 |
| 清理 | 测试项目**已硬删**（它由本轮测试脚本创建），绑定已删，项目数回到 4 |

## 三、B 插件操作日志（B1–B3 / B7 / B8）

### 新模块 `导航日志.py` + 新表 `nav_log`（增量迁移，未改任何既有表列行）

字段：`ts / event_id / session_id / project_id / action / result / duration_ms /
error_code / evidence_ref / detail`，四个索引（ts / session / project / action）。

**四态严格分开，不合并、不美化**：

| result | 含义 |
|:--|:--|
| `ok` | 执行成功（有实际证据） |
| `fail` | 执行失败（有错误码/原因） |
| `skip` | **未执行**（被跳过 / 前置条件不满足 / 用户取消） |
| `unverifiable` | **无法验证**（缺环境或缺证据） |

传入非四态的值会被**拒绝写入**（自测 `L.log('x','bogus')` → `ok=False`）——
避免"非四态"混进统计把完成率虚高。

### 新增 4 个路由

| 路由 | 说明 |
|:--|:--|
| `GET /api/nav/logs` | 按 sid / id / action 前缀 / result / since / limit 查，带 `by_result` 统计与四态释义 |
| `POST /api/nav/plugin-event` | 插件自身事件，**只接受白名单** `plugin.open / plugin.refresh / plugin.close / flow.open` |
| `POST /api/nav/prompt/sent` | 提示词"已交付"标记（见第四项） |
| 既有 `/api/nav/session` 加日志 | **只在绑定结果变化时记**（前端每 tick 都调，否则 15 秒一条把真操作淹掉） |

### 脱敏（B7）——这里修掉一个真 bug

第一版正则 `(token|...)\\s*[=:]\\s*\\S+` 对 **JSON 序列化后的 detail 无效**：
`{{"token": "abc"}}` 里键名后面跟着引号，正则匹配不到 → **token 原样落库**。
自测立刻发现（`SECRETXYZ 泄漏? True`）。已改成容忍引号与 JSON 形态，复测：

```
detail = {{token=***", cookie=***", "note": "正常内容保留"}}
SECRETXYZ 泄漏? False
SESSION=abc 泄漏? False
正常内容保留? True
```

### 日志写入失败要出声（B8）

`_log()` 不抛异常（日志坏了不该把主流程打挂），但**失败会随响应带 `log_warning`**，
前端会显示「⚠ 已写入，但日志没落盘：…」，**不假装成功**。

### 前端 `LogTab`（第四个页签）

显示总条数 + 四态分布 + 结果筛选 + 动作前缀筛选 + 刷新；
每条：四态徽章（成功/失败/未执行/无法验证）、动作名、耗时、错误码、时间、项目、会话前缀、detail 摘要。

### 实测

```
plugin-event 合法 action   → 200，写入成功
plugin-event 非法 action   → 400 拒绝
logs 查询                  → 200，返回四态释义与 by_result
session.resolve 第一次     → logged=true（记一条 skip）
session.resolve 第二次     → logged=false（不重复记）  ← 设计如此
最终：total=2  by_result={{"ok":1,"skip":1}}
```

## 四、C 提示词链路取证（B6）

### 之前的问题
`prompt_batches` 表里有数据，但"插件发出去 → DSH 真收到"**没有任何证据**，
所以不能声称可用。

### 现在的取证链

```
① 生成   GET /api/nav/prompt?id=      → 返回 text + revision + goal_version + roadmap_version
② 保存   ?save=1                      → 写 prompt_batches（含 content_hash）
③ 交付   POST /api/nav/prompt/sent    → 记 prompt.sent 日志，evidence_ref=prompt_batch=pb-xxx
④ 接收   ← 这一步本系统无法观测，如实标注
```

前端 `PromptBox`：显示「依据 rN · 目标 vX / 路线 vY · N 字」+ 「复制全文并记为已交付」，
复制成功后自动 POST `prompt/sent`（`how=clipboard`）。

### 明确的边界（写进接口返回与界面）
接口原话：**「已记录『用户把这一批提示词交出去了』。这一步只能证明我方已交付，
不能证明 DSH 已接收并执行。」** 界面同样显示这句。
**不把提示词尾注说成能强制控制外部 AI 的底层机制。**

## 五、27 项验收清单当前状态

| 批 | 项 | 状态 |
|:--|:--|:--|
| A | A2 两项目隔离 / A6 重启后仍正确 / A7 未绑定不自动选 / A8 FLOW 真实数据 | **实测通过** |
| A | A4 新对话可导入已有项目 | **实测通过**（preview + apply + 自动绑定，已清理测试数据） |
| A | A1 已绑定自动显示 / A3 切对话同步切换 | **待重启人工验** |
| A | **A5 新建对话可创建新目标并预览确认** | **本轮实现，后端实测通过；界面待重启验** |
| B | **B1 关键操作均生成日志** | **本轮实现**（plugin.open / session.bind / import.preview / import.apply / prompt.sent / session.resolve） |
| B | **B2 按会话和项目查询** | **实测通过** |
| B | **B3 失败/超时/未执行有明确记录** | **实测通过**（错令牌那次记成 fail + error_code） |
| B | **B4 目标导入与持久化有可核查证据** | **实测通过**（preview_token → apply → 项目落库 → 自动绑定 → 日志四条） |
| B | B5 公网同步有请求回执版本对照 | 已通过（沿用既有 sync_log） |
| B | **B6 提示词实际生成与传递** | **部分**：生成/保存/交付三步有证据；**DSH 是否接收本系统无法观测，如实标注** |
| B | **B7 日志无明文凭据** | **实测通过**（修复正则后复测零泄漏） |
| B | **B8 日志异常能明确报告** | **实测通过**（`log_warning` 随响应返回） |
| C | C1 C2 C3 C5 C6 | 已通过（沿用） |
| C | C4 进度与验收状态一致 | 部分（统计口径未改） |

## 六、改动清单与备份

| 文件 | 改动 | 备份 |
|:--|:--|:--|
| `导航日志.py` | **新增**（日志层，含建表/写/查/导出） | — |
| `导航库.py` | 新增 `import_preview / import_apply / parse_import_text / _import_token`；补 `import re` | `.bak-importlog-20261025-205210` |
| `导航API.py` | 新增 5 个路由 + `_log()` + `_now_ms()` + `_SESS_LAST`；session/bind 加日志 | `.bak-importlog-20261025-205210` |
| `client/taskcenter-client.js` | 新增 `ImportWizard / LogTab / PromptBox` 三组件；页签加「日志」「＋导入」；挂载记 plugin.open | `.bak-importlog-20261025-205210` |
| `graph.db` | 新增 `nav_log` 表 + 4 索引（**增量，未动既有表**） | — |

**没有改**：正式目标、十阶段路线、统计口径、同步机制、9134、DNS/隧道配置、101、
公开快照白名单、任何既有字段。**没有新建第二套项目数据库。**
**没有开公网写权限**（新路由全部走 9180 回环 + 插件 host 半同源代理）。

## 七、未完成与已知问题（如实）

1. **A1 / A3 / A5 界面**：插件 client 半改动要重启 DSH 才加载，本轮**没有重启**（重启会断当前会话），
   所以只做到"代码就位 + 后端实测通过"，**不能写已完成**。
2. **B6 第四步（DSH 实际接收）**：本系统无观测手段，只能证明到"已交付"。
3. **C4 进度与验收一致性**：统计口径这一轮没动（任务书禁止为提完成率改口径）。
4. **服务不自启**：计划任务实为 LogonTrigger，开机不登录时不拉起 9180/同步/隧道。
   本轮靠 `运维.py start` 手工拉起，**计划任务未改**（超出本轮范围）。
5. **`projects.session_id` 旧字段仍空**：本轮不删不改（迁移方案另开），
   但插件已完全不再依赖它。
"""

path = R.write_report(
    slug="batch12-import-log-prompt",
    title="第十二批：目标导入向导 + 操作日志 + 提示词链路取证",
    kind="执行报告",
    body=body,
    revision=rev, goal_version=gv, roadmap_version=rv,
    done=[
        "A 目标导入向导：后端 4 函数 + 前端组件，preview/apply 令牌校验实测通过",
        "B 操作日志：nav_log 表 + 4 路由 + 日志页签，四态分开，脱敏 bug 已修",
        "C 提示词链路：生成/保存/交付三步留痕，DSH 接收端如实标注无法观测",
    ],
    verified=[
        "错令牌 apply → 400 拒绝",
        "正确令牌 create → 新项目 revision=1、阶段 pct 全 0、自动绑定",
        "plugin-event 非法 action → 400",
        "session.resolve 只在变化时记（第二次 logged=false）",
        "脱敏复测：token/cookie 零泄漏，正常内容保留",
        "测试项目与测试日志已全部清理，项目数回到 4",
    ],
    pending=[
        "A1/A3/A5 界面：需重启 DSH 才能验（插件 client 半只在启动时加载）",
        "B6 第四步 DSH 实际接收：本系统无观测手段",
        "C4 进度与验收一致性：统计口径本轮未动",
        "计划任务实为 LogonTrigger，开机不登录时不自启 9180/同步/隧道",
    ],
    next_steps=[
        "重启 DSH → 验「＋导入」向导、日志页签、地址卡",
        "按需决定是否把计划任务改为 BootTrigger",
        "B6 若要闭环，需在 DSH 侧加接收端回执（另开一轮）",
    ],
)
print("报告:", path)

r = PUB.publish(PID, path, category="report", stage_no=2)
print("发布:", json.dumps(r, ensure_ascii=False)[:600])

v = R.verify_public(path)
print("回读:", json.dumps(v, ensure_ascii=False)[:600])
