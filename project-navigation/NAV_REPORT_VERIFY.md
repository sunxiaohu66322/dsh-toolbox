# 自动报告发布与回读验证（NAV_REPORT_VERIFY）

> 生成时间：2026-10-25T13:01:40+08:00 ｜ 本节按任务书 §七 五个场景逐条实测

## 一、报告系统组成（读代码确认）

| 环节 | 实现 | 位置 |
|:--|:--|:--|
| 元数据头 | 12 字段 YAML 块（project_id / report_id / report_type / generated_at / timezone / goal_version / roadmap_version / state_revision） | `报告.py` L37 `meta_block()` |
| 正文四节 | 本次完成 / 验证结果 / 未完成与阻塞 / 下一步 | `报告.py` L49 `write_report()` |
| 文件名 | `REPORT_DIR / f"{slug}.md"` ← **固定名，不含时间戳** | L59 |
| report_id | `f"{slug}-{ts}"` ← 只有 ID 带时间戳，路径不带 | L63 |
| 内容哈希 | `sha256_of(path)` 写入资料库 | L29 |
| 发布 | 复用 `资料发布.publish()`，category=`report` | L97 |
| 回读校验 | `verify_public()` 逐字比对（忽略空白） | L109 |
| 失败重试 | 资料发布侧失败入 `docs_queue.json`，同步器重试 | 同步.py |

## 二、场景 A：同一报告更新 → **部分通过**

**期望**：产生新版本，不新建文档。
**实测**：索引里有 3 条同名文档：

| document_id | path | version | active | 时间 |
|:--|:--|--:|:--|:--|
| `938ffc369677627e` | `报告/20261025-1141-visual-prototype.md` | 1 | **false** | 11:41:31 |
| `30650bd3860acad3` | `报告/20261025-1143-visual-prototype.md` | 1 | **false** | 11:43:51 |
| `7c31943e8a2cc1bb` | `报告/visual-prototype.md` | 1 | **true** | 11:45:22 |

**判读**：前两条是**修改命名策略之前**的调试运行（当时 slug 带时间戳 → 每次新文档），已正确置 `active=false`；第三条是改后产物，名字固定。
**结论**：**机制已修正**（现行路径固定），但**历史噪音未清**（2 条已停用的冗余文档仍在索引里，可读但 `active=false`）。
**本轮动作**：不清除（清除属破坏性操作，且它们记录了真实历史）。**新报告从本轮起一律使用固定 slug**。

## 三、场景 B：不同项目报告 → **通过**

- 资料索引按 `project_id` 过滤：`/api/nav/docs?id=XXX` 只返回该项目的文档。
- 本轮实测：`p-b0e5dcc0` 索引 25 份，**无一条属于其他项目**（上货台/抖音/换脸各自独立清单：`上货台资料清单.json`、`抖音资料清单.json`、`换脸资料索引.json`）。
- 服务端 `ALLOW_FIELDS` + `project_id` 双约束，写入时按 pid 归档目录。

## 四、场景 C：发布失败 → 通过（机制存在，本轮未触发真实失败）

- 失败路径：`资料发布.publish()` 抛错 → `同步.py` 写 `data/docs_queue.json` → 下轮重试并标记 `sync_state='error'` + `sync_note` 记原因。
- **本轮未制造真实失败**（不为了验收而故意破坏生产状态）。该路径的可信度依据是代码路径 + 上一批遗留的 `docs_queue.json` 结构，**属"代码存在、未实测触发"**，如实标注。

## 五、场景 D：公网回读 → **通过**

实测（本轮）：
```
GET https://nav.1319766413.lifestyle/api/public/docs/7c31943e8a2cc1bb/text  → 200
回读比对：body_identical_ignoring_whitespace = true
元数据头 6 项（project_id / goal_version / roadmap_version / state_revision / generated_at / report_type）全部存在
```

## 六、场景 E：外部 AI 交接 → 已生成 `CHATGPT_NAV_BRIEF.md`

摘要含 11 项：project_id、正式目标、当前阶段、进度及计算依据、最近验收、阻塞、下一步、最新报告地址、资料索引、更新时间、目标/路线版本。

**必须说清的限制**：
- **ChatGPT 只在实际读取网页后才获得新状态**，上传本身不会通知任何外部模型；
- 摘要里的 `state_revision` 是**生成那一刻**的值，之后若状态变化，读到的就是旧的 —— 因此摘要头部固定写明 revision 与时间，供读者判断是否过期。

## 七、未通过 / 待补

| 项 | 状态 |
|:--|:--|
| 场景 A 历史冗余清理 | 未做（2 条 active=false 保留） |
| 场景 C 真实失败注入 | 未做（不破坏生产） |
| 报告自动触发（批次结束自动发） | **未实现** —— 当前需手动跑 `报告.py`。属 V3 待办 |
