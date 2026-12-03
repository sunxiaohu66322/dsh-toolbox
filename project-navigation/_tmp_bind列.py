# -*- coding: utf-8 -*-
import sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.path.insert(0, r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\项目导航")
import 导航库 as NL
con = NL.connect()
print("session_bind 列：", [r[1] for r in con.execute("PRAGMA table_info(session_bind)")])
print("行数：", con.execute("SELECT COUNT(*) FROM session_bind").fetchone()[0])
for r in con.execute("SELECT * FROM session_bind"):
    d = dict(r); print("  ", d)
con.close()
