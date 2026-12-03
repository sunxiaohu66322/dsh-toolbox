import sqlite3, json, sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
db = r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\项目导航\graph.db"
con = sqlite3.connect(db); con.row_factory = sqlite3.Row
# 找日志表
tabs = [r["name"] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]
logt = [t for t in tabs if 'log' in t.lower()]
print("  日志表:", logt)
for t in logt:
    cols = [r["name"] for r in con.execute(f"PRAGMA table_info({t})")]
    n = con.execute(f"SELECT COUNT(*) c FROM {t}").fetchone()["c"]
    print(f"\n  [{t}]  {n} 行   列: {cols[:12]}")
    for r in con.execute(f"SELECT * FROM {t} ORDER BY rowid DESC LIMIT 6"):
        d = dict(r)
        keep = {k: d.get(k) for k in ("ts","action","result","project_id","session_id","duration_ms","error_code","detail","evidence_ref") if k in d}
        print("    ", json.dumps(keep, ensure_ascii=False)[:300])
con.close()
