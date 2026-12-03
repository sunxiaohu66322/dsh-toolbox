import sys, io, os
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.path.insert(0, r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\项目导航")
import 导航库 as NL
print("  GRAPH_DB =", NL.GRAPH_DB)
print("  存在 =", os.path.exists(NL.GRAPH_DB), " 大小 =", os.path.getsize(NL.GRAPH_DB) if os.path.exists(NL.GRAPH_DB) else 0)
import sqlite3
con = sqlite3.connect(NL.GRAPH_DB); con.row_factory = sqlite3.Row
tabs = sorted(r["name"] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'"))
print("  表(%d): %s" % (len(tabs), ", ".join(tabs)))
print()
rows = con.execute("SELECT id,name,revision,overall,current_stage,is_deleted,is_public,updated_at FROM projects ORDER BY updated_at DESC").fetchall()
print(f"  项目共 {len(rows)} 个:")
for r in rows:
    print(f"    {r['id']}  rev{r['revision']:<3} {float(r['overall'] or 0):>5.1f}%  del={r['is_deleted']} pub={r['is_public']}  {r['name'][:32]}  {r['updated_at']}")
print()
print("  会话绑定:")
for r in con.execute("SELECT session_id,project_id,batch,bound_by,created_at FROM session_bind ORDER BY created_at DESC LIMIT 8"):
    print(f"    {r['session_id'][:44]} -> {r['project_id']}  batch={r['batch']} by={r['bound_by']}")
con.close()
