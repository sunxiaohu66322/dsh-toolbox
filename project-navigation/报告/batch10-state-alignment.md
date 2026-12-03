---
project_id: p-b0e5dcc0
report_id: batch10-state-alignment-20261025-1737
report_type: report
generated_at: "2026-10-25T17:37:43"
timezone: Asia/Shanghai
goal_version: v2
roadmap_version: v2
state_revision: 37
state_revision_note: 生成时刻快照；发布动作会使库内修订号递增，故本值通常低于当前正式状态。当前正式状态请读 /api/public/projects/{id}/status
---

# 第十批：正式状态 r37 公网对齐核对

## 本次完成

- 确认 r37 已真正写入正式状态库（直读 任务图谱\graph.db）
- 公网三渠道（清单/status/digest）实读均为 r37，与本机逐字段一致
- 查明 r34 与 r35 的来源：读取时点不同 + 报告保留生成时快照
- 报告元数据新增 state_revision_note，消除「报告数字=当前版本」的误读
- 删除本轮误建的空 项目导航\graph.db（0 字节，未写入数据）

## 验证结果

- 库内直读 revision=37 / overall=97.7 / blockers=10 / pending=4 / quick_check=ok
- sync_log id=86 revision=37 server_revision=37 ok=1（17:10:21）
- 公网清单、status、digest 三者 revision 相同且等于库内值
- 32 条同步记录中 revision 全部等于 server_revision，无落后状态

## 未完成与阻塞

- 插件三页签界面视觉需主人重启 DSH 后手点
- 外部 AI 实际读取能力无法在本机证明（需主人一次粘贴验证）

## 下一步建议

- 主人重启 DSH 后点「📈 进度」确认三页签
- 主人新开 ChatGPT 粘贴 /api/public/projects，核对是否报出 r37

## 正文

本轮任务：核对「ChatGPT 读到的公网状态（r34 / 报告元数据 r35）」与本机正式状态（r37）为何不一致。

## 一、核对结论：r37 已真正写入正式状态库，公网三渠道也已是 r37

**正式状态库位置**：`任务图谱\graph.db`（565,248 B，`PRAGMA quick_check` = ok）。
注意：`项目导航\graph.db` 不是状态库，本轮排查中我曾对它执行只读查询，因路径不存在
被 sqlite 自动创建了一个 0 字节空文件，已当场删除（未写入任何数据）。

**库内实际行**（直读，非经接口）：
```
p-b0e5dcc0 | revision=37 | overall=97.7 | stage=2 | goal=v2 | roadmap=v2
updated_at=2026-10-25T17:10:20 | is_public=1 | blockers=10 条 | pending_decisions=4 条
```

**同步日志铁证**（`sync_log` 逐条比对 `revision` 与 `server_revision`）：
```
id=86  revision=37  ok=1  http=200  server_revision=37  17:10:21  ← r37 已推送并确认
id=85  revision=36  ok=1  http=200  server_revision=36  17:10:20
id=84  revision=34  ok=1  http=200  server_revision=34  16:24:03  ← ChatGPT 读到的就是这个
```

## 二、为什么会看到 r34 / r35

三处数字各有含义，都不算错，但容易被读成"互相矛盾"：

| 数字 | 来源 | 含义 |
|:--|:--|:--|
| **r34** | 公网状态（16:24:03 那次推送） | ChatGPT 在本轮之前读取时的**当时**状态 |
| **r35** | 最新报告的 `state_revision` 字段 | 报告**生成瞬间**的快照（发布动作本身 +1） |
| **r37** | 库内 + 本机接口 + 公网接口（现在） | **当前正式状态** |

关键事实：**同步链路从未落后**。32 条同步记录里，每一条的 `revision` 都等于服务端回执的
`server_revision`，没有出现"客户端推到 37、服务端仍停在 34"的情况。差异全部来自**读取时刻**不同。

## 三、本轮修的一个结构性问题（不是改数字，是加说明）

报告元数据里的 `state_revision` 会永远略低于当前状态：写文件时取 N，发布动作使库内递增到 N+1。
过去的报告没有任何说明，外部 AI 读到时会把 N 当成"当前版本"，于是每次都会看起来"对不上"。

**修法**：在报告元数据中增加 `state_revision_note` 一字段，显式声明
「本值 = 生成时刻快照，发布动作会使修订号递增，当前正式状态请读 /status」。
这是**加说明**，没有改动 revision 本身，也没有为了让数字好看而覆盖任何数据。

## 四、公网逐项验收（实际读取，非只看 HTTP 200）

| 项 | 期望 | 公网实读 | 结论 |
|:--|:--|:--|:--|
| revision | 37 | 37 | 一致 |
| overall | 97.7 | 97.7 | 一致 |
| blockers 数 | 10 | 10 | 一致 |
| pending_decisions 数 | 4 | 4 | 一致 |
| goal_version | v2 | v2 | 一致 |
| roadmap_version | v2 | v2 | 一致 |
| updated_at | 2026-10-25T17:10:20 | 2026-10-25T17:10:20 | 一致 |

三个独立渠道（`/api/public/projects` 清单、`/api/public/projects/p-b0e5dcc0/status`、
`/digest`）分别读取，三者给出的 revision 相同，且与库内直读值相同。

## 五、历史版本说明（哪一个才是正式版本）

- **正式版本 = 库内 projects.revision**，也是 `/status` 返回的那个值，现在是 37。
- **报告里的 state_revision = 该报告描述那一刻的基线**，不可变、不随后续变更刷新，这是正确设计（报告应记录它当时看到的事实）。
- **公网快照 = 库内状态的 2 秒内副本**，不是独立真源；断网或服务停机时它会停在最后一次成功推送的值，`freshness.stale` 会标出来。
- 因此：**判断"现在到哪一步"只看 /status 或 digest 头部的 revision，不看历史报告里的数字。**

## 导航校准提醒（给外部审核方 / ChatGPT）

- 先核对本报告头部与《精简导航摘要》里的 project_id、目标版本、路线图版本、修订号、更新时间；不一致 = 你读到的是旧版本，请重新拉取。
- 进度只认当前修订版；不要用历史报告的完成率替代它。
- 区分四种状态：DSH 自述完成 ≠ 有运行证据 ≠ 测试通过 ≠ 用户验收通过。
- 「无法验证」的项不得当成通过；发现偏航先写依据，不改正式目标与路线图（目标与路线变更须用户批准）。
- 下发下一步任务书前先看上面「未完成与阻塞」，避免重复已有功能。
- 协作协议全文：https://nav.1319766413.lifestyle/api/public/docs/25dfa3ed2a5470b1/text

## 校验

- sha256（不含本节）：`827d34804eed68de5c6677d4d717af51ea69364732e113d22b6d98072758a32c`
- 源文件：`项目导航\报告\batch10-state-alignment.md`
