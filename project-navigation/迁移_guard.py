"""主线保护器增量迁移（幂等，可重复执行）。

做三件事，全部只增不改：
  1. nodes 表加 3 个空列：guard_class / guard_cost / guard_recheck
  2. 新建 guard_cards 表（评估卡，一任务一卡，可重评覆盖）
  3. 备份 → 加列 → 校验 → 打印回滚命令

约束：
  · 不加索引以外的任何约束，不删不改任何现有列与数据
  · 迁移前后各跑一次 integrity_check
  · 备份文件名带时间戳，回滚 = 覆盖回去
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
GRAPH = os.path.abspath(os.path.join(HERE, "..", "任务图谱", "graph.db"))

NEW_COLS = [
    ("guard_class", "TEXT DEFAULT ''"),      # A/B/C/D/E，空 = 未评估
    ("guard_cost", "TEXT DEFAULT ''"),       # 预计耗时区间，如 "2-4h"
    ("guard_recheck", "TEXT DEFAULT ''"),    # 重评条件，如 "M3 完成后" / "2026-11-01"
]

DDL_CARDS = """
CREATE TABLE IF NOT EXISTS guard_cards(
    id            TEXT PRIMARY KEY,      -- 与 nodes.id 相同（一任务一卡）
    project_id    TEXT NOT NULL,
    node_id       TEXT NOT NULL,
    guard_class   TEXT NOT NULL,         -- A 必要 / B 加速 / C 待办 / D 探索 / E 风险
    decision      TEXT NOT NULL,         -- execute_now / accelerate / defer / explore / human
    goal_link     TEXT DEFAULT '',       -- 与最终目标的关系（理由，不写分数）
    milestone_link TEXT DEFAULT '',      -- 与当前里程碑的关系
    blocks_mainline INTEGER DEFAULT 0,   -- 不做是否阻塞主线
    benefit       TEXT DEFAULT '',       -- 预期收益
    cost_lo       REAL DEFAULT 0,        -- 预计工时下限（小时，0 = 未知）
    cost_hi       REAL DEFAULT 0,        -- 上限
    uncertainty   REAL DEFAULT 0.5,      -- 不确定性 0-1
    critical_path INTEGER DEFAULT 0,     -- 是否在关键路径上
    derivatives   TEXT DEFAULT '[]',     -- 衍生工作（JSON 数组）
    can_defer     INTEGER DEFAULT 1,     -- 可否延后
    risk          INTEGER DEFAULT 0,     -- 是否风险阻断类
    auto_blocked  INTEGER DEFAULT 0,     -- 1 = 被规则自动拦下（仅 C/D）
    reason        TEXT NOT NULL,         -- 完整理由（人类可读，必填）
    decided_by    TEXT DEFAULT 'agent',  -- agent | human
    approved      INTEGER DEFAULT 0,     -- 人工批准放行（C/D 转正用）
    recheck_at    TEXT DEFAULT '',
    created_at    TEXT,
    updated_at    TEXT
)
"""


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    con = sqlite3.connect(GRAPH, timeout=15.0)
    con.row_factory = sqlite3.Row
    return con


def cols(con, table: str) -> list[str]:
    return [r[1] for r in con.execute(f"PRAGMA table_info({table})")]


def main() -> int:
    if not os.path.exists(GRAPH):
        print(json.dumps({"ok": False, "error": "graph.db 不存在", "path": GRAPH},
                         ensure_ascii=False))
        return 1

    con = connect()
    try:
        before_ok = con.execute("PRAGMA integrity_check").fetchone()[0]
        existing = cols(con, "nodes")
        need = [(c, d) for c, d in NEW_COLS if c not in existing]
        has_cards = bool(con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='guard_cards'"
        ).fetchone())

        if not need and has_cards:
            print(json.dumps({"ok": True, "already": True,
                              "columns": [c for c, _ in NEW_COLS],
                              "nodes_count": con.execute(
                                  "SELECT COUNT(*) FROM nodes").fetchone()[0],
                              "integrity": before_ok}, ensure_ascii=False, indent=2))
            return 0

        # 备份（只在真要动手时做，避免重复迁移刷出一堆备份）
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        bak = f"{GRAPH}.bak-guard-{stamp}"
        con.close()
        con = None
        shutil.copy2(GRAPH, bak)

        con = connect()
        for name, decl in need:
            con.execute(f"ALTER TABLE nodes ADD COLUMN {name} {decl}")
        con.execute(DDL_CARDS)
        con.commit()

        after_ok = con.execute("PRAGMA integrity_check").fetchone()[0]
        n_nodes = con.execute("SELECT COUNT(*) FROM nodes").fetchone()[0]
        n_cards = con.execute("SELECT COUNT(*) FROM guard_cards").fetchone()[0]
        final_cols = cols(con, "nodes")

        print(json.dumps({
            "ok": after_ok == "ok",
            "added_columns": [c for c, _ in need],
            "guard_cards_created": not has_cards,
            "nodes_count": n_nodes,
            "guard_cards_count": n_cards,
            "integrity_before": before_ok,
            "integrity_after": after_ok,
            "backup": bak,
            "rollback": f'copy "{bak}" "{GRAPH}"  (需先停 9134)',
            "all_guard_columns": [c for c in final_cols if c.startswith("guard_")],
        }, ensure_ascii=False, indent=2))
        return 0 if after_ok == "ok" else 1
    finally:
        if con is not None:
            con.close()


if __name__ == "__main__":
    raise SystemExit(main())
