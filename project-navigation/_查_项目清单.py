import sqlite3, json, sys, io, os
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
db = r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\项目导航\graph.db"
con = sqlite3.connect(db); con.row_factory = sqlite3.Row
rows = con.execute("SELECT id,name,revision,overall,current_stage,is_deleted,is_public,updated_at FROM projects ORDER BY updated_at DESC").fetchall()
print(f"  共 {len(rows)} 个项目")
for r in rows:
    print(f"    {r['id']}  rev{r['revision']:<3} {float(r['overall'] or 0):>5.1f}%  "
          f"del={r['is_deleted']} pub={r['is_public']}  {r['name'][:34]}  {r['updated_at']}")
print()
print("  会话绑定：")
for r in con.execute("SELECT session_id,project_id,batch,bound_by,created_at FROM session_bind ORDER BY created_at DESC LIMIT 10"):
    print(f"    {r['session_id'][:46]} -> {r['project_id']}  batch={r['batch']} by={r['bound_by']}")
con.close()
