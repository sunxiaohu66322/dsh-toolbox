# -*- coding: utf-8 -*-
import json, sys, io, sqlite3, os
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.path.insert(0, r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\项目导航")
import 导航库 as NL

print("=== projects 表全部列 ===")
con = NL.connect()
cols = [r[1] for r in con.execute("PRAGMA table_info(projects)")]
for c in cols: print("  ", c)
print()
print("=== 现有项目与阶段结构样例 ===")
for p in con.execute("SELECT id,name,goal_version,roadmap_version,revision,current_stage,overall,stage_plan,success_criteria,forbidden_scope FROM projects WHERE is_deleted=0 LIMIT 3"):
    d = dict(zip(["id","name","gv","rv","rev","cur","overall","stage_plan","success_criteria","forbidden_scope"], p))
    print(f"  {d['id']}  {d['name']}  gv={d['gv']} rv={d['rv']} rev={d['rev']} cur={d['cur']} overall={d['overall']}")
    try:
        sp = json.loads(d["stage_plan"] or "[]")
        print(f"     stage_plan: {len(sp)} 阶段, 首条 keys={list(sp[0].keys()) if sp else []}")
        print(f"     首条 = {json.dumps(sp[0], ensure_ascii=False)[:200] if sp else ''}")
    except Exception as e:
        print("     stage_plan 解析失败:", e)
    print(f"     success_criteria 长度={len(d['success_criteria'] or '')}  forbidden 长度={len(d['forbidden_scope'] or '')}")
con.close()
