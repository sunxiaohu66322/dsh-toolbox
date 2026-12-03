# -*- coding: utf-8 -*-
import sys, io, json, os, shutil, tempfile
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.path.insert(0, r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\项目导航")
import 导航库 as NL
PASS=[]; FAIL=[]
def ck(n, c, d=""):
    (PASS if c else FAIL).append(n); print(f"  {'✓ 通过' if c else '✗ 失败'}  {n}" + (f"   [{d}]" if d else ""))

FULL = open("_验_导入V2.py", encoding="utf-8-sig").read().split('SAMPLE = """')[1].split('"""')[0]
r = NL.parse_import_text(FULL)

SRC = NL.GRAPH_DB
tmpd = tempfile.mkdtemp(prefix="navimp_"); TMP = os.path.join(tmpd, "g.db")
shutil.copy2(SRC, TMP); NL.GRAPH_DB = TMP
print(f"═══ B. 已有对话校准（临时库 {os.path.basename(TMP)}）═══")

NEWPID = "p-testv2-01"
con = NL.connect()
con.execute("INSERT INTO projects(id,name,goal,stage_plan,current_stage,overall,goal_version,"
            "goal_updated_at,roadmap_version,roadmap_updated_at,revision,success_criteria,"
            "forbidden_scope,is_deleted,is_public,created_at,updated_at,sync_state,blockers,pending_decisions) "
            "VALUES (?,?,?,?,0,0.0,'v1',?,'v1',?,1,'','',0,0,?,?,'pending','[]','[]')",
            (NEWPID,"校准测试项目","旧目标：完全不同的目标。","[]",NL.now(),NL.now(),NL.now(),NL.now()))
con.commit(); con.close()

pv2 = NL.import_preview({"text": FULL, "project_id": NEWPID})
d = pv2["diff"]
ck("B1 已有项目能生成校准预览", pv2.get("ok") and "current" in d and "incoming" in d)
ck("B2 目标不一致时提示差异", d["goal_changed"] is True, f"goals_same={d['goals_same']}")
ck("B2b revision_after 预估", isinstance(d["revision_after"], int), str(d["revision_after"]))
ck("B2c 显示新旧阶段数对比", d["current"]["stages"]==0 and d["incoming"]["stages"]==7,
   f"{d['current']['stages']} → {d['incoming']['stages']}")

ap = NL.import_apply({"text": FULL, "project_id": NEWPID, "preview_token": pv2["preview_token"]}, actor="test")
ck("B3 确认后写入成功", ap.get("ok") and not ap.get("created"),
   str([s.get("step") for s in (ap.get("steps") or [])]))

con = NL.connect()
row = dict(zip(["goal","stage_plan","success_criteria","forbidden_scope","blockers","pending_decisions",
                "current_stage","goal_version","roadmap_version"],
               con.execute("SELECT goal,stage_plan,success_criteria,forbidden_scope,blockers,"
                           "pending_decisions,current_stage,goal_version,roadmap_version "
                           "FROM projects WHERE id=?", (NEWPID,)).fetchone()))
nproj = con.execute("SELECT COUNT(*) FROM projects WHERE name='DSH 项目导航系统 V3'").fetchone()[0]
vers = con.execute("SELECT COUNT(*) FROM project_versions WHERE project_id=?", (NEWPID,)).fetchone()[0]
con.close()
sp = json.loads(row["stage_plan"])
ck("B4 库中目标与预览一致", row["goal"] == r["goal"])
ck("B4b 阶段数一致", len(sp) == 7, f"{len(sp)}")
ck("B4c 阶段额外字段落库", sp[0].get("acceptance") == "打开插件只看到四块" and sp[0].get("tasks"))
ck("B4d 约束条件合并进 forbidden_scope", "【约束条件】" in (row["forbidden_scope"] or ""))
ck("B4e 阻塞/待决落库", len(json.loads(row["blockers"]))==1 and len(json.loads(row["pending_decisions"]))==1)
ck("B4f 当前阶段 1基→0基", row["current_stage"]==1, f"stored={row['current_stage']}")
ck("B4g 版本递增 v1→v2", row["goal_version"]=="v2" and row["roadmap_version"]=="v2",
   f"{row['goal_version']}/{row['roadmap_version']}")
ck("B5 未重复创建项目", nproj==0, f"同名新建数={nproj}")
ck("B6 旧版本已存档", vers>=2, f"{vers} 条 version 记录")

print("\n═══ 结果 ═══")
print(f"  通过 {len(PASS)} / {len(PASS)+len(FAIL)}")
if FAIL: print("  失败：", FAIL)
NL.GRAPH_DB = SRC; shutil.rmtree(tmpd, ignore_errors=True)
print("  临时库已删除，正式库未触碰")
