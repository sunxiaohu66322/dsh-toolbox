"""把 10 条归属证据明确的任务挂到导航项目（小批量试点）。

任务书约束：
  · 先挑 10 条归属证据明确的，验证正确后再考虑扩大范围
  · 不得为了生成漂亮的进度百分比而强行归类
  · AI 创建的任务一律 pending=1（铁律 15），转正只能人在画布上点接受

这 10 条全部是本次及上一批次**实际做过并留有文件/接口证据**的工作，
不是凭标题猜归属。stage_no 对应 projects.stage_plan 的下标。
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
GRAPH = os.path.abspath(os.path.join(HERE, "..", "任务图谱", "graph.db"))
PID = "p-b0e5dcc0"

# (id, title, status, stage_no, task_type, body/证据)
TASKS = [
    ("g-nav-01", "项目导航系统控制文档与数据库迁移", "DONE", 1, "sub",
     "PROJECT_NAVIGATION_SYSTEM.md 13KB；projects/nodes 加列 + 4 张新表；graph.db 迁移前已备份。"),
    ("g-nav-02", "公共状态服务器上线（9134 只读代理 + 隧道回源加固）", "DONE", 5, "sub",
     "服务器.py 9180；外网 403 内部接口；国内直连 3/3 次 200。"),
    ("g-nav-03", "本地自动同步程序（事件驱动 + 90 秒兜底比对）", "DONE", 5, "sub",
     "同步.py --watch；实测改库后 9 秒内服务端 r7→r8。"),
    ("g-nav-04", "对话级导航插件改造（悬浮窗 + 会话绑定）", "ACTIVE", 2, "sub",
     "dsh-taskcenter-ui client 加绑定头；lib/index.js 加 /nav/* 转发；待 DSH 重启验证。"),
    ("g-nav-05", "多项目多对话隔离验收", "DONE", 8, "sub",
     "两会话各读各项目、改绑 409、未绑定只给候选不按标题猜。"),
    ("g-nav-06", "端到端验收（安全 24 项 + 全链 23 项）", "DONE", 8, "sub",
     "_测试_服务器安全.py 24/24；_测试_端到端.py 23 通过 0 失败 1 需人工。"),
    ("g-nav-07", "主线保护器设计与增量迁移", "ACTIVE", 6, "sub",
     "设计草案 30KB；迁移_guard.py 加 3 列 + guard_cards 表；integrity ok。"),
    ("g-nav-08", "项目资料库（文档发布 + 公开读取）", "ACTIVE", 6, "sub",
     "资料库.py + 资料发布.py；_测试_资料库.py 39/39 通过（含公网读取）。"),
    ("g-nav-09", "资料自动同步接入结算事件", "INBOX", 6, "sub",
     "待做：把 结算/验收 事件接到 资料发布.py --manifest。"),
    ("g-nav-10", "插件内资料索引展示", "INBOX", 2, "sub",
     "待做：client 加「资料」tab；需等 DSH 重启窗口。"),
]


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def main() -> int:
    con = sqlite3.connect(GRAPH, timeout=15.0)
    con.row_factory = sqlite3.Row
    try:
        p = con.execute("SELECT * FROM projects WHERE id=? AND is_deleted=0", (PID,)).fetchone()
        if not p:
            print(json.dumps({"ok": False, "error": "项目不存在", "project_id": PID},
                             ensure_ascii=False))
            return 1
        plan = json.loads(p["stage_plan"] or "[]")
        n_stage = len(plan)

        created, skipped = [], []
        for nid, title, status, stage_no, ttype, body in TASKS:
            if stage_no >= n_stage:
                skipped.append({"id": nid, "why": f"stage_no {stage_no} 超出阶段数 {n_stage}"})
                continue
            exists = con.execute("SELECT id FROM nodes WHERE id=?", (nid,)).fetchone()
            if exists:
                skipped.append({"id": nid, "why": "已存在（幂等跳过）"})
                continue
            progress = 100 if status == "DONE" else 0
            con.execute(
                "INSERT INTO nodes(id,title,body,status,priority,category,progress,"
                "tags,x,y,is_focus,pending,origin_turn,evidence,actor,created_at,"
                "updated_at,is_deleted,owner_notes,session_id,area,project_id,"
                "stage_no,task_type) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (nid, title, body, status, "P1", "项目导航", progress,
                 json.dumps(["项目导航", "小批量试点"], ensure_ascii=False),
                 None, None, 0, 1, "batch-doc-guard",
                 "本批次实际产物（文件/接口可核）", "agent", now(), now(), 0,
                 "", "", "", PID, stage_no, ttype))
            con.execute(
                "INSERT INTO events(ts,node_id,actor,kind,from_val,to_val,payload) "
                "VALUES (?,?,?,?,?,?,?)",
                (now(), nid, "agent", "create_node", "", status,
                 json.dumps({"project_id": PID, "stage_no": stage_no,
                             "pending": 1, "why": "小批量试点（10 条，归属证据明确）"},
                            ensure_ascii=False)))
            created.append({"id": nid, "title": title, "status": status,
                            "stage_no": stage_no, "stage_name": plan[stage_no]["name"]
                            if isinstance(plan[stage_no], dict) else ""})
        con.commit()

        total = con.execute("SELECT COUNT(*) FROM nodes WHERE project_id=? AND is_deleted=0",
                            (PID,)).fetchone()[0]
        by_stage = [dict(r) for r in con.execute(
            "SELECT stage_no, COUNT(*) n FROM nodes WHERE project_id=? AND is_deleted=0 "
            "GROUP BY stage_no ORDER BY stage_no", (PID,))]
        print(json.dumps({
            "ok": True, "project_id": PID, "project_stage_count": n_stage,
            "current_stage": p["current_stage"],
            "created": created, "skipped": skipped,
            "nodes_in_project": total, "by_stage": by_stage,
            "note": "全部 pending=1，需人在画布上点接受才转正（铁律 15）",
        }, ensure_ascii=False, indent=2))
        return 0
    finally:
        con.close()


if __name__ == "__main__":
    raise SystemExit(main())
