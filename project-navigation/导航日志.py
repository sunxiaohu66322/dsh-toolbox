"""导航系统操作日志（B1–B3 / B7 / B8）。

设计原则
─────────
1. **增量迁移**：只在 graph.db 里新增一张 `nav_log` 表，不改任何既有表、列、行。
2. **四态分清**：result 只能是 ok / fail / skip / unverifiable —— 分别对应
   「执行成功 / 执行失败 / 未执行 / 无法验证」。**不允许把 skip 写成 ok。**
3. **不落敏感**：写入前按 SENSITIVE 模式做替换，detail 只保留摘要，不保留完整提示词。
4. **写失败要出声**：任何一次 append 失败都会返回 ok=False 并附带原因，
   调用方必须把失败告知用户，不能假装成功（B8）。
5. **可查**：按会话 / 项目 / action / result / 时间范围筛选，支持导出 JSONL。

字段（任务书要求的最小子集 + detail）
    ts, event_id, session_id, project_id, action, result,
    duration_ms, error_code, evidence_ref, detail
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import time
import uuid
from typing import Any

DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "任务图谱", "graph.db")

# 四态：严格遵守，不合并
RESULT_OK = "ok"
RESULT_FAIL = "fail"
RESULT_SKIP = "skip"              # 未执行（被跳过 / 前置条件不满足 / 用户取消）
RESULT_UNVERIFIABLE = "unverifiable"  # 无法验证（缺环境、缺证据、跑不了）
VALID_RESULTS = (RESULT_OK, RESULT_FAIL, RESULT_SKIP, RESULT_UNVERIFIABLE)

# 不落盘的敏感内容：命中即替换为 ***
# 注意：detail 常常是 JSON 序列化后的字符串（形如 "token": "abc"），
# 所以键名与冒号之间可能夹引号 —— 正则必须容忍 "key" : "value" 这种形态，
# 否则脱敏会静默失效（自测实测踩到过：token 原样落库）。
SENSITIVE = re.compile(
    r"""["']?(token|secret|password|passwd|pwd|cookie|authorization|api[_-]?key|bearer)["']?\s*[=:]\s*['"]?[^\s"',}]{1,200}""",
    re.I,
)
# 完整提示词/长正文不进 detail（只留前 120 字）
LONG_FIELD = re.compile(r"^\s*#{0,3}\s*", re.M)

DDL = """
CREATE TABLE IF NOT EXISTS nav_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          TEXT NOT NULL,
    event_id    TEXT NOT NULL,
    session_id  TEXT,
    project_id  TEXT,
    action      TEXT NOT NULL,
    result      TEXT NOT NULL,
    duration_ms INTEGER,
    error_code  TEXT,
    evidence_ref TEXT,
    detail      TEXT
);
CREATE INDEX IF NOT EXISTS idx_nav_log_ts      ON nav_log(ts DESC);
CREATE INDEX IF NOT EXISTS idx_nav_log_session ON nav_log(session_id, ts DESC);
CREATE INDEX IF NOT EXISTS idx_nav_log_project ON nav_log(project_id, ts DESC);
CREATE INDEX IF NOT EXISTS idx_nav_log_action  ON nav_log(action, ts DESC);
"""


def _connect(db: str | None = None) -> sqlite3.Connection:
    con = sqlite3.connect(db or DB, timeout=8)
    con.row_factory = sqlite3.Row
    return con


def ensure(db: str | None = None) -> dict:
    """建表（幂等）。任何调用方在写日志前都可以先调一次。"""
    try:
        con = _connect(db)
        try:
            con.executescript(DDL)
            con.commit()
            return {"ok": True}
        finally:
            con.close()
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def _scrub(v: Any, limit: int = 1200) -> str:
    """脱敏 + 截断。detail 只留摘要，不保留完整提示词。"""
    if v is None:
        return ""
    if not isinstance(v, str):
        try:
            v = json.dumps(v, ensure_ascii=False)
        except Exception:
            v = str(v)
    v = SENSITIVE.sub(lambda m: m.group(1) + "=***", v)
    v = v.strip()
    if len(v) > limit:
        v = v[:limit] + f"…（已截断，原长 {len(v)}）"
    return v


def log(action: str, result: str = RESULT_OK, *, session_id: str = "",
        project_id: str = "", duration_ms: int | None = None,
        error_code: str = "", evidence_ref: str = "",
        detail: Any = "", event_id: str = "", db: str | None = None) -> dict:
    """写一条操作日志。

    返回 {"ok": True, "event_id": ...} 或 {"ok": False, "error": ...}。
    **写失败必须由调用方上报**，不得静默吞掉（B8）。
    """
    if result not in VALID_RESULTS:
        # 传错态就拒绝，避免"非四态"混进统计
        return {"ok": False, "error": f"result 必须是 {VALID_RESULTS} 之一，收到 {result!r}"}
    if not action:
        return {"ok": False, "error": "action 不能为空"}
    eid = event_id or uuid.uuid4().hex[:12]
    ts = time.strftime("%Y-%m-%dT%H:%M:%S")
    try:
        con = _connect(db)
        try:
            con.executescript(DDL)
            con.execute(
                "INSERT INTO nav_log(ts,event_id,session_id,project_id,action,result,"
                "duration_ms,error_code,evidence_ref,detail) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (ts, eid, session_id or "", project_id or "", action, result,
                 duration_ms, error_code or "", evidence_ref or "", _scrub(detail)),
            )
            con.commit()
            return {"ok": True, "event_id": eid, "ts": ts}
        finally:
            con.close()
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def query(*, session_id: str = "", project_id: str = "", action: str = "",
          result: str = "", since: str = "", limit: int = 200,
          db: str | None = None) -> dict:
    """按条件查日志（B2）。空条件 = 最近 N 条。"""
    lim = max(1, min(int(limit or 200), 1000))
    where, vals = [], []
    if session_id:
        where.append("session_id=?"); vals.append(session_id)
    if project_id:
        where.append("project_id=?"); vals.append(project_id)
    if action:
        # 前缀匹配：action 形如 "plugin.open" / "import.apply"，允许按 "import." 查
        where.append("action LIKE ?"); vals.append(action.rstrip("%") + "%")
    if result:
        if result not in VALID_RESULTS:
            return {"ok": False, "error": f"result 必须是 {VALID_RESULTS} 之一"}
        where.append("result=?"); vals.append(result)
    if since:
        where.append("ts>=?"); vals.append(since)
    sql = ("SELECT ts,event_id,session_id,project_id,action,result,duration_ms,"
           "error_code,evidence_ref,detail FROM nav_log")
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id DESC LIMIT ?"
    vals.append(lim)
    try:
        con = _connect(db)
        try:
            con.executescript(DDL)  # 首次查询也能自愈建表
            rows = [dict(r) for r in con.execute(sql, vals)]
            total = con.execute("SELECT COUNT(*) FROM nav_log").fetchone()[0]
            by_result = {r[0]: r[1] for r in con.execute(
                "SELECT result, COUNT(*) FROM nav_log GROUP BY result")}
            return {"ok": True, "rows": rows, "returned": len(rows),
                    "total": total, "by_result": by_result}
        finally:
            con.close()
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def export_jsonl(path: str, **kw) -> dict:
    """导出为 JSONL（便于外部 AI 阅读 / 长期留档）。"""
    r = query(limit=kw.pop("limit", 1000), **kw)
    if not r.get("ok"):
        return r
    try:
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            for row in r["rows"]:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        return {"ok": True, "path": path, "count": r["returned"]}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


if __name__ == "__main__":
    import sys
    argv = sys.argv[1:]
    cmd = argv[0] if argv else "query"
    if cmd == "ensure":
        print(json.dumps(ensure(), ensure_ascii=False))
    elif cmd == "query":
        kw = {}
        for a in argv[1:]:
            if "=" in a:
                k, v = a.split("=", 1)
                kw[k] = v
        print(json.dumps(query(**kw), ensure_ascii=False, indent=2))
    else:
        print("用法: python 导航日志.py [ensure|query [session_id=X] [project_id=Y] [result=fail] [limit=50]]")
