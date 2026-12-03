# V3 第一批实施方案（V3_PHASE1_PLAN）

> 生成时间：2026-10-25T13:01:40+08:00 ｜ **本方案不实施**，等用户与 ChatGPT 复核后决定是否开工。
> 依据：`g-nav-v3`（status=PLANNED，stage_no=-1）+ 本轮会话绑定调查（SESSION_BINDING_AUDIT）

## 一、批次定位

**唯一目标**：会话定位与项目隔离。
**不做**：多项目总览页、旧项目接管向导、独立后台监督进程（属第二批）。

## 二、需要修改的具体文件

| 文件 | 改什么 | 行数估计 |
|:--|:--|:--|
| `plugins/dsh-taskcenter-ui/client/taskcenter-client.js` | 取不到 sid 时禁止发请求；浮窗加"本对话局部任务"区块 | ~60 行 |
| `项目导航/导航API.py` | `/api/nav/session` 无 sid 返回 400；新增 `/api/nav/session/tasks` | ~40 行 |
| `项目导航/导航库.py` | 新增 `session_tasks(project_id, session_id)` 查询函数 | ~35 行 |
| `项目导航/服务器.py` | 无需改（已有通用 `/api/nav/*` 转发） | 0 |
| `项目导航/迁移_v3.py`（新增） | 给 nodes 加 `session_scope` 列 + 回滚脚本 | ~50 行 |

## 三、可复用的现有部分

- `session_bind` 表（已存在，含 bound_by/confidence/note）
- `resolve_session()` / `bind_session()` 的防串逻辑（已实现且实测有效）
- 未绑定时的 candidates 机制（已实现，绝不自动选）
- 浮窗三页签框架（资料/暂缓池/同步状态）
- `nodes.project_id` 已有索引（挂载逻辑复用 `挂载任务.py`）

## 四、需要新增的数据字段

```sql
-- 只加 1 列，可空，全 NULL 不影响任何现有查询
ALTER TABLE nodes ADD COLUMN session_scope TEXT DEFAULT NULL;
CREATE INDEX IF NOT EXISTS idx_nodes_sess ON nodes(project_id, session_scope);
```

语义：`session_scope = NULL` 表示"项目级可见"（所有会话都能看到）；非空表示"该会话专属"。

## 五、迁移与回滚

- **迁移**：备份 `graph.db.bak-v3-<ts>` → 执行 ALTER → `PRAGMA integrity_check` → 记录前后行数（应相等）
- **回滚**：SQLite 不支持 DROP COLUMN（旧版），回滚方式 = **恢复备份文件**（服务停 → 覆盖 → 启）
- **零风险论证**：新列全为 NULL，所有现有 SQL 都用显式列名或 `SELECT *`（后者多一列不影响逻辑），因此不加列也能跑，加了更安全

## 六、受影响的 API

| 端点 | 影响 |
|:--|:--|
| `GET /api/nav/session` | **行为变更**：无 sid 从"回落"改为 400（破坏性：调用方必须带 sid） |
| `GET /api/nav/session/tasks` | 新增 |
| `GET /api/nav/guard` | 不变 |
| `GET /api/public/*` | 不变（公开面不暴露会话） |

⚠️ 第 1 条是**唯一破坏性变更**，必须与插件前端同一批上线，否则旧前端会拿到 400。

## 七、受影响的插件界面

- 浮窗「概览」页增加"本对话任务"分区（只显示 `session_scope` 为空或等于本会话的任务）
- 未识别会话时显示明确错误："无法识别当前会话，请重开浮窗"，**不再显示任何项目数据**

## 八、同步服务兼容性

- 同步器只读 `projects` 快照，**不读 nodes 的 session_scope** → 无影响
- 公开快照的 `tasks_brief` 需决定：是否包含会话专属任务。**建议不含**（会话专属属内部视图）

## 九、测试方案

**跨项目隔离**（4 项）
1. A 会话绑项目 1，B 会话绑项目 2 → 各自查询只返回自己项目
2. A 会话尝试改绑项目 2 → 返回"已绑定到其它项目，未覆盖"
3. 显式 `overwrite=true` → 允许改绑且留事件
4. 无 sid 请求 → 400（不再回落）

**同项目多会话**（4 项）
5. A、B 同绑项目 1，各建 1 条 session_scope=A / =B 的任务
6. A 查询只见 A 专属 + NULL 项目级；B 同理
7. 项目级任务（NULL）两边都可见
8. 解绑后该会话专属任务仍在库中（不删数据），只是不可见

**未绑定会话**（2 项）
9. 新会话首次打开 → 显示 candidates，**不自动选**
10. 点一次候选 → 写入 session_bind + 事件留痕

## 十、需要用户批准的事项

1. **批准加 1 列** `nodes.session_scope`（不新表、可回滚）
2. **批准 `/api/nav/session` 无 sid 改 400**（破坏性变更，需与插件同批上线）
3. **批准重启 DSH 两次**（首次验现状、改完后验新版）
4. 决定公开快照是否包含会话专属任务（建议不含）

## 十一、与他人任务的冲突风险

| 风险 | 判断 |
|:--|:--|
| 其他对话正在改 `graph.db` schema | 有 4 个真实项目在用同一库；ALTER 期间应**避免长事务**，先 `PRAGMA busy_timeout` |
| 其他对话在改 `taskcenter-client.js` | 本轮未改；开工前须再确认 mtime |
| 9134 服务要重启才能加索引 | **冲突**：9134 当前有任务在用，需窗口期 |

## 十二、开工前的安全条件（gate）

1. 用户已批准上述 4 项；
2. `graph.db` 备份完成且 `integrity_check=ok`；
3. 没有任何对话正在写 `taskcenter-client.js` / `导航API.py`；
4. 有一个可用的 DSH 重启窗口；
5. 上一批（本轮）报告已发布并回读通过 —— **已满足**。
