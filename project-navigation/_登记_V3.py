# -*- coding: utf-8 -*-
"""登记 V3 下一阶段规划为一条独立任务（pending=1，待人确认）。
不创建子任务、不改现有任务进度、不动 stage_plan。幂等：已存在则只更新说明。"""
import sqlite3
import json
from datetime import datetime

DB = r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\任务图谱\graph.db"
PID = "p-b0e5dcc0"
NID = "g-nav-v3"

TITLE = "DSH 项目导航系统 V3：多项目隔离、会话专属小导航、独立后台监督、动态总导航与旧项目接管"

BODY = """【状态】PLANNED / NOT_STARTED —— 下一阶段规划，本批次不实施。
【登记时间】2026-10-25
【归属】p-b0e5dcc0（DSH 项目导航系统），stage_no=-1（不属于当前 10 个阶段，故不改变当前进度）

V3 目标（用户已定名，细节待 ChatGPT 按总目标校准）：
1. 多项目隔离：各项目数据、资料、报告互不混淆。
2. 会话专属小导航：每个对话只看到自己的局部导航（当前阶段/局部任务/下一步/异常/同步状态/跳转总网页）。
3. 独立后台监督：主线保护与偏航监督不再依附于对话，具备独立运行与告警能力。
4. 动态总导航：总网页展示锁定目标、路线、总体进度、阶段依赖、相关对话汇总与历史资料。
5. 旧项目接管：把历史项目与历史任务逐步纳入统一导航。

【本次登记的边界】
- 只登记这一条，不创建开发子任务。
- 不修改当前路线图、不修改当前任务进度、不覆盖当前任务书。
- 不实施 V3 的任何数据库迁移或会话绑定重构。

【职责分离原则（本批次即生效，影响当前原型设计）】
- DSH 进度插件 = 只显示当前对话的局部导航；不塞入所有项目的总体进度。
- 项目总导航网页 = 显示锁定目标、总体路线与进度、阶段依赖、各对话汇总、历史资料。

【下游兼容说明】
status 取值为 PLANNED（不在 DONE/ACTIVE/INBOX/BLOCKED 四值内）。
若某处统计只认四值，应把本条件视为 INBOX（未开始），不得视为 ACTIVE 或计入已完成的进度。"""

now = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
c = sqlite3.connect(DB)
c.row_factory = sqlite3.Row

ex = c.execute("SELECT id, status FROM nodes WHERE id=?", (NID,)).fetchone()
if ex:
    c.execute(
        "UPDATE nodes SET title=?, body=?, owner_notes=?, tags=?, updated_at=? WHERE id=?",
        (TITLE, BODY, "V3 下一阶段规划：PLANNED / NOT_STARTED，本批次不实施",
         json.dumps(["V3", "PLANNED", "NOT_STARTED", "下一阶段"], ensure_ascii=False), now, NID),
    )
    print("已存在，已刷新说明:", NID, "旧 status =", ex["status"])
else:
    c.execute(
        """INSERT INTO nodes
        (id,title,body,status,priority,category,progress,blocking_reason,icon,tags,
         is_focus,pending,origin_turn,evidence,actor,created_at,updated_at,is_deleted,
         owner_notes,session_id,area,project_id,stage_no,task_type,
         guard_class,guard_cost,guard_recheck)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            NID, TITLE, BODY, "PLANNED", "P1", "项目规划", 0, None, None,
            json.dumps(["V3", "PLANNED", "NOT_STARTED", "下一阶段"], ensure_ascii=False),
            0, 1, "turn-10",
            "用户补充指令：登记 V3 为下一阶段规划，状态 PLANNED/NOT_STARTED，不自动创建开发子任务",
            "agent", now, now, 0,
            "V3 下一阶段规划：PLANNED / NOT_STARTED，本批次不实施",
            "", "", PID, -1, "sub",
            "", "", "",
        ),
    )
    print("已新增:", NID)

c.commit()

print("\n=== 本项目任务现状 ===")
for r in c.execute(
    "SELECT id,title,status,stage_no,pending FROM nodes WHERE project_id=? AND is_deleted=0 ORDER BY id", (PID,)
):
    print(f"  {r['id']:<12} {r['status']:<9} stage={r['stage_no']:>2} pending={r['pending']} {r['title'][:40]}")

print("\n=== 完整性检查 ===")
print(" ", c.execute("PRAGMA integrity_check").fetchone()[0])
c.close()
