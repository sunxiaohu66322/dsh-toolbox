import sqlite3, json, sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
db = r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\任务图谱\graph.db"
con = sqlite3.connect(db); con.row_factory = sqlite3.Row

cols = [r["name"] for r in con.execute("PRAGMA table_info(nav_log)")]
print("nav_log 列:", cols)
n = con.execute("SELECT COUNT(*) c FROM nav_log").fetchone()["c"]
print("总行数:", n)

print("\n=== 最近 10 条 ===")
for r in con.execute("SELECT * FROM nav_log ORDER BY rowid DESC LIMIT 10"):
    d = dict(r)
    keep = {k: d.get(k) for k in ("ts","action","result","project_id","session_id","duration_ms","error_code","evidence_ref","detail") if k in d}
    print(" ", json.dumps(keep, ensure_ascii=False)[:280])

print("\n=== import.* 全部 ===")
for r in con.execute("SELECT * FROM nav_log WHERE action LIKE 'import%' ORDER BY rowid DESC LIMIT 8"):
    d = dict(r)
    print(" ", json.dumps(d, ensure_ascii=False)[:320])

print("\n=== 按 result 统计 ===")
for r in con.execute("SELECT result, COUNT(*) c FROM nav_log GROUP BY result"):
    print(f"   {r['result']:<14} {r['c']}")
con.close()
