# -*- coding: utf-8 -*-
"""迁移_v1.py —— 项目导航系统 · 数据库增量迁移（只加不删，幂等）

原则（对齐铁律 8 与任务书第四节）：
  · 只做 ALTER TABLE ADD COLUMN 与 CREATE TABLE IF NOT EXISTS，不改不删任何既有列/行；
  · 幂等：重复跑不报错、不重复加列；
  · 可回滚：跑之前自动落一份 graph.db.bak-导航迁移-<时间戳>；
  · 可验证：跑完打印每张表的列清单与行数，供人工核对。

用法：
    python 迁移_v1.py            # 执行
    python 迁移_v1.py --check    # 只检查现状，不改
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
GRAPH_DB = os.path.abspath(os.path.join(HERE, "..", "任务图谱", "graph.db"))

# ── projects 表要补的列 ────────────────────────────────────────────────
# 命名对齐任务书§6 的快照字段，避免二次翻译
PROJECT_COLUMNS = [
    # 目标版本与路线图版本（任务书§2.2、§6）
    ("goal_version",        "TEXT DEFAULT 'v1'"),
    ("goal_updated_at",     "TEXT DEFAULT ''"),
    ("roadmap_version",     "TEXT DEFAULT 'v1'"),
    ("roadmap_updated_at",  "TEXT DEFAULT ''"),
    # 修订号：每次实质变更 +1，服务器据此拒绝旧版本覆盖新版本（任务书§6）
    ("revision",            "INTEGER DEFAULT 0"),
    # 快照必需的业务字段
    ("next_action",         "TEXT DEFAULT ''"),
    ("blockers",            "TEXT DEFAULT '[]'"),           # JSON 数组
    ("pending_decisions",   "TEXT DEFAULT '[]'"),           # JSON 数组
    ("evidence_summary",    "TEXT DEFAULT '{}'"),           # JSON 对象
    ("last_verified_at",    "TEXT DEFAULT ''"),
    # 验收边界（任务书§2.2 成功条件与禁止事项）
    ("success_criteria",    "TEXT DEFAULT ''"),
    ("forbidden_scope",     "TEXT DEFAULT ''"),
    # 架构图数据（任务书§5C，从实际结构生成而非静态图）
    ("architecture",        "TEXT DEFAULT '{}'"),           # JSON
    # 对外公开开关与稳定 slug
    ("is_public",           "INTEGER DEFAULT 0"),
    ("public_slug",         "TEXT DEFAULT ''"),
    # 最近一次成功同步的版本号（与 sync_log 互相印证）
    ("last_synced_revision", "INTEGER DEFAULT 0"),
]

# ── 新表 ──────────────────────────────────────────────────────────────
NEW_TABLES = {
    # 目标/路线图版本历史：改版本必须留旧值（任务书§9 验收第12条）
    "project_versions": """
        CREATE TABLE IF NOT EXISTS project_versions(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id TEXT NOT NULL,
            kind TEXT NOT NULL,           -- goal | roadmap | criteria
            version TEXT NOT NULL,        -- v1 / v2 ...
            payload TEXT NOT NULL,        -- 该版本的完整内容 JSON
            note TEXT DEFAULT '',         -- 为什么改
            actor TEXT DEFAULT 'agent',
            created_at TEXT
        )""",
    # 会话 ↔ 项目绑定（任务书§5E 多对话隔离的落点）
    "session_bind": """
        CREATE TABLE IF NOT EXISTS session_bind(
            session_id TEXT PRIMARY KEY,  -- DSH 稳定会话标识
            project_id TEXT NOT NULL,
            batch TEXT DEFAULT '',        -- 当前工作批次标识
            bound_by TEXT DEFAULT 'human',-- human | agent-suggest
            confidence REAL DEFAULT 1.0,
            note TEXT DEFAULT '',
            created_at TEXT,
            updated_at TEXT
        )""",
    # 同步日志：每次上传尝试留痕（任务书§6 失败原因与重试状态）
    "sync_log": """
        CREATE TABLE IF NOT EXISTS sync_log(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id TEXT NOT NULL,
            revision INTEGER NOT NULL,
            action TEXT NOT NULL,         -- push | retry | pull_check | manual
            ok INTEGER NOT NULL,          -- 1 成功 / 0 失败
            http_status INTEGER DEFAULT 0,
            server_revision INTEGER DEFAULT 0,
            bytes INTEGER DEFAULT 0,
            error TEXT DEFAULT '',
            duration_ms INTEGER DEFAULT 0,
            created_at TEXT
        )""",
    # 提示词批次：生成下一批执行提示词必须可追溯（任务书§10）
    "prompt_batches": """
        CREATE TABLE IF NOT EXISTS prompt_batches(
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            batch_no INTEGER NOT NULL,
            goal_version TEXT DEFAULT '',
            roadmap_version TEXT DEFAULT '',
            revision INTEGER DEFAULT 0,
            content TEXT NOT NULL,
            content_hash TEXT DEFAULT '',
            created_at TEXT
        )""",
}

INDEXES = [
    "CREATE INDEX IF NOT EXISTS idx_versions_proj ON project_versions(project_id, kind)",
    "CREATE INDEX IF NOT EXISTS idx_sync_log_proj ON sync_log(project_id, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_prompt_proj ON prompt_batches(project_id, batch_no)",
    "CREATE INDEX IF NOT EXISTS idx_bind_project ON session_bind(project_id)",
]


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def table_columns(cur, table: str) -> set:
    try:
        return {r[1] for r in cur.execute(f"PRAGMA table_info({table})")}
    except sqlite3.Error:
        return set()


def main() -> int:
    check_only = "--check" in sys.argv
    if not os.path.exists(GRAPH_DB):
        print(f"[FAIL] 找不到 graph.db: {GRAPH_DB}")
        return 2

    if not check_only:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        bak = GRAPH_DB + f".bak-导航迁移-{stamp}"
        shutil.copy2(GRAPH_DB, bak)
        print(f"[备份] {os.path.basename(bak)}  {os.path.getsize(bak)} B")

    con = sqlite3.connect(GRAPH_DB, timeout=15)
    cur = con.cursor()

    # 1) projects 补列
    have = table_columns(cur, "projects")
    added, skipped = [], []
    for col, ddl in PROJECT_COLUMNS:
        if col in have:
            skipped.append(col)
            continue
        if check_only:
            added.append(col + "(待加)")
            continue
        cur.execute(f"ALTER TABLE projects ADD COLUMN {col} {ddl}")
        added.append(col)

    # 2) 新表
    for name, ddl in NEW_TABLES.items():
        if check_only:
            exists = cur.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
            ).fetchone()
            print(f"[表] {name}: {'已存在' if exists else '待创建'}")
            continue
        cur.execute(ddl)

    # 3) 索引
    if not check_only:
        for ddl in INDEXES:
            cur.execute(ddl)

    if not check_only:
        con.commit()

    # 4) 验证输出
    print("\n=== projects 新增列 ===")
    print("  已加/待加:", ", ".join(added) if added else "(无，全部已存在)")
    print("  跳过(已存在):", ", ".join(skipped) if skipped else "(无)")

    print("\n=== 表清单与行数 ===")
    tables = [r[0] for r in cur.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    for t in tables:
        try:
            n = cur.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
        except sqlite3.Error as e:
            n = f"ERR {e}"
        print(f"  {t:28s} {n}")

    print("\n=== projects 最终列 ===")
    cols = sorted(table_columns(cur, "projects"))
    print("  " + ", ".join(cols))

    # 5) 完整性检查
    try:
        ok = cur.execute("PRAGMA integrity_check").fetchone()[0]
    except sqlite3.Error as e:
        ok = f"ERR {e}"
    print(f"\n=== integrity_check: {ok} ===")

    con.close()
    print("\n[完成]" + ("（只检查，未改动）" if check_only else " 迁移已应用"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
