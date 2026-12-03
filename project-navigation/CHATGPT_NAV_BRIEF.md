# ChatGPT 导航摘要（CHATGPT_NAV_BRIEF）

> **这是给外部模型（ChatGPT）读的最短入口。读完这一份即可恢复导航位置。**
> 生成：2026-10-25T13:01:40+08:00

```yaml
project_id: p-b0e5dcc0
project_name: DSH 项目导航系统
goal_version: v2
roadmap_version: v2
state_revision: 18
overall: 97.7
current_stage: 2
stage_count: 10
last_verified_at: 2026-10-25T06:28:40
generated_at: "2026-10-25T13:01:40+08:00"
public_home: https://nav.1319766413.lifestyle/p/dsh-navigation
docs_index: https://nav.1319766413.lifestyle/api/public/projects/p-b0e5dcc0/docs
status_api: https://nav.1319766413.lifestyle/api/public/projects/p-b0e5dcc0/status
digest_api: https://nav.1319766413.lifestyle/api/public/projects/p-b0e5dcc0/digest
navigator_protocol_url: https://nav.1319766413.lifestyle/api/public/docs/25dfa3ed2a5470b1/text
```

## 一、这个项目最终要完成什么

建成一套可持续使用的「项目导航闭环」：用户与 ChatGPT 商定目标，DSH 执行并自动保存状态与证据，本地同步程序发布到自有域名，ChatGPT 读公开网页判断偏航并制定下一批任务。要求可靠、低成本、可恢复、多项目多对话严格隔离。

## 二、当前阶段与进度

- **正式路线：10 个阶段**（不是 7 个）
- **当前阶段**：第 3 个 —— 「实现对话级 DSH 导航插件」
- **整体进度 97.7%**，计算依据：`Σ(pct×weight)/Σweight`，本轮复算 = 97.70%，一致
- 阶段明细：

| # | 阶段 | 进度 |
|:--|:--|--:|
| 1 | 调查现有系统并确定复用方案 | 100.0% |
| 2 | 建立目标地图和路线校准能力 | 100.0% |
| 3 | 实现对话级 DSH 导航插件 | 85.0% |
| 4 | 实现本地托管的公共状态服务器 | 100.0% |
| 5 | 解决域名到本地的外网访问 | 100.0% |
| 6 | 实现自动上传与状态一致性 | 100.0% |
| 7 | 生成 ChatGPT 可读取的导航信息 | 100.0% |
| 8 | 自动生成下一批执行提示词 | 100.0% |
| 9 | 验证完整导航闭环 | 92.0% |
| 10 | 成本、可靠性与维护 | 100.0% |

## 三、最近验收结果（区分证据等级）

| 项 | 结果 | 等级 |
|:--|:--|:--|
| A/B 两视图可开、可互切 | 本机 + 公网全 200 | ② 实测 |
| 进度数字可复算 | 97.70% 与库内 97.7 一致 | ② 实测 |
| 资料公网可读 | 25 份，正文/图片/下载均 200 | ③ 测试通过 |
| 插件界面（三页签） | **未验**，需重启 DSH | — 待人工 |
| 报告同一更新场景 | 机制已修，2 条历史冗余保留（active=false） | ③ 部分 |

## 四、当前阻塞

**只有一个**：进度插件界面需重启 DSH 才能加载新代码并人工点验。服务端、同步、公网均不受影响。

## 五、下一步（按性价比）

1. 用户重启 DSH → 按控制文档 §14.4 十项清单点验 → 阶段 3 置 100%
2. 阶段 9 补两项证据（插件真人点验 + 两对话并发演示）
3. `g-nav-10` 从 INBOX 转 ACTIVE（已被 25 份资料实测支撑）
4. V3 第一批（会话定位与项目隔离）等复核后开工

## 六、待用户决定（3 项）

1. 是否批准 V3 加 1 列 `nodes.session_scope`
2. 是否批准 `/api/nav/session` 无 sid 改 400（破坏性，需与插件同批）
3. 七阶段归并：**保持 10 阶段**仅 UI 分组（推荐），或真要改路线图

## 七、怎么用这份摘要

**ChatGPT 侧只需一句话**：「读这个地址的摘要，然后告诉我项目现在到哪了、下一步该做什么」+ 上面的 `public_home` 或本文件的公开 URL。

⚠️ **不会自动通知**：DSH 发布报告后，ChatGPT 不会自己知道。必须有人把地址发给它、或让它重新读取。本文件头部的 `state_revision` 与 `generated_at` 就是给它判断"是否已过期"用的。
