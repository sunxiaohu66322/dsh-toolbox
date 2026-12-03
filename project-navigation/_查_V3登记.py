# -*- coding: utf-8 -*-
"""查 graph.db 里本项目任务与 nodes 结构，为登记 V3 规划做依据。只读。"""
import sqlite3

DB = r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\任务图谱\graph.db"
c = sqlite3.connect(DB)
c.row_factory = sqlite3.Row

print("=== nodes 列 ===")
for r in c.execute("PRAGMA table_info(nodes)"):
    print(f"  {r['name']:<22} {r['type']:<8} {'NOTNULL' if r['notnull'] else 'null'}  dflt={r['dflt_value']}")

print("\n=== nodes 建表语句 ===")
row = c.execute("SELECT sql FROM sqlite_master WHERE name='nodes'").fetchone()
print(row[0] if row else "(none)")

print("\n=== 有 project_id 的项目 ===")
for r in c.execute("SELECT project_id, COUNT(*) n FROM nodes WHERE project_id<>'' GROUP BY project_id"):
    print(" ", r["project_id"], r["n"])

print("\n=== 本项目(p-b0e5dcc0)任务 ===")
for r in c.execute(
    "SELECT id,title,status,stage_no,pending,task_type,progress FROM nodes "
    "WHERE project_id='p-b0e5dcc0' ORDER BY id"
):
    print(f"  {r['id']:<12} {r['status']:<8} stage={r['stage_no']} pending={r['pending']} {r['title'][:34]}")

print("\n=== status 取值分布 ===")
for r in c.execute("SELECT status, COUNT(*) n FROM nodes GROUP BY status ORDER BY n DESC"):
    print(" ", r["status"], r["n"])

print("\n=== 是否已有 V3 相关节点 ===")
for r in c.execute("SELECT id,title,status FROM nodes WHERE title LIKE '%V3%' OR id LIKE '%v3%'"):
    print(" ", dict(r))

c.close()
