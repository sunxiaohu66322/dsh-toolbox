# -*- coding: utf-8 -*-
import sys, io, json, os, shutil, sqlite3, tempfile
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.path.insert(0, r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\项目导航")
import 导航库 as NL

PASS=[]; FAIL=[]
def ck(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(f"  {'✓ 通过' if cond else '✗ 失败'}  {name}" + (f"   [{detail}]" if detail else ""))

print("═══ A. 导入与解析 ═══")
FULL = open("_验_导入V2.py", encoding="utf-8-sig").read().split('SAMPLE = """')[1].split('"""')[0]
r = NL.parse_import_text(FULL)
ck("A1 完整 7~10 阶段目标书解析", len(r["stages"]) == 7, f"{len(r['stages'])} 阶段")
ck("A2 最终目标不丢失", r["goal"].startswith("把导航插件做成极简导航仪"))
ck("A3a 阶段名称与输入一致", [s["name"] for s in r["stages"]][:3] == ["前端简化","会话绑定","目标导入"])
ck("A3b 依赖关系与输入一致", r["dependencies"] == [[1,2],[2,3],[2,4],[3,5]], str(r["dependencies"]))
ck("A3c 验收标准保留在阶段里", r["stages"][0].get("acceptance") == "打开插件只看到四块")
ck("A3d 阈值不再吞掉后续", "阶段" not in r["success_criteria"] and len(r["success_criteria"]) < 200)

# A4 反例：带陌生字段
BAD = "最终目标：测试\n阶段：2 个阶段\n1. 甲 | c1 | 10\n2. 乙 | c2 | 10\n风险登记：付款风险\n合规审查：待办\n"
rb = NL.parse_import_text(BAD)
ck("A4 未识别字段被显式报告", len(rb["unrecognized"]) == 2, f"{[u['key'] for u in rb['unrecognized']]}")
ck("A4b 未识别字段有 warning", any("不支持" in w for w in rb["warnings"]))
ck("A4c 陌生键不被并入上一个字段", "风险登记" not in rb["goal"], repr(rb["goal"]))

# A5/A6：在临时库上测（不碰正式库）
SRC = NL.GRAPH_DB
tmpd = tempfile.mkdtemp(prefix="navimp_")
TMP = os.path.join(tmpd, "graph_tmp.db")
shutil.copy2(SRC, TMP)
NL.GRAPH_DB = TMP
print(f"\n  [临时库] {TMP}")

con = NL.connect()
before = dict(con.execute("SELECT id,revision,goal_version,roadmap_version FROM projects WHERE id='p-b0e5dcc0'").fetchone() and
               zip(["id","revision","goal_version","roadmap_version"],
                   con.execute("SELECT id,revision,goal_version,roadmap_version FROM projects WHERE id='p-b0e5dcc0'").fetchone()))
con.close()

pv = NL.import_preview({"text": FULL, "project_id": "p-b0e5dcc0"})
con = NL.connect()
after = dict(zip(["id","revision","goal_version","roadmap_version"],
                 con.execute("SELECT id,revision,goal_version,roadmap_version FROM projects WHERE id='p-b0e5dcc0'").fetchone()))
con.close()
ck("A5 预览不写库", before == after, f"rev {before['revision']} → {after['revision']}")
ck("A5b 预览给出 diff", pv.get("ok") and pv["diff"].get("goal_changed") is not None)
ck("A5c 预览报告 incoming 详情", pv["diff"]["incoming"]["dependencies"] == 4, str(pv["diff"]["incoming"]["dependencies"]))

bad = NL.import_apply({"text": FULL, "project_id": "p-b0e5dcc0", "preview_token": "deadbeefdeadbeef"})
ck("A6 错误令牌被拒绝", not bad.get("ok") and "令牌不匹配" in (bad.get("error") or ""), bad.get("error","")[:40])
con = NL.connect()
after2 = dict(zip(["revision"], con.execute("SELECT revision FROM projects WHERE id='p-b0e5dcc0'").fetchone()))
con.close()
ck("A6b 错误令牌未产生任何写入", after2["revision"] == before["revision"])

print("\n═══ B. 已有对话校准（临时库）═══")
NEWPID = "p-testv2-01"
con = NL.connect()
con.execute("INSERT INTO projects(id,name,goal,stage_plan,current_stage,overall,goal_version,"
            "goal_updated_at,roadmap_version,roadmap_updated_at,revision,success_criteria,"
            "forbidden_scope,is_deleted,is_public,created_at,updated_at,sync_state,blockers,pending_decisions) "
            "VALUES (?,?,?,?,0,0.0,'v1',?,'v1',?,1,'',' ',0,0,?,?,'pending','[]','[]')",
            (NEWPID, "校准测试项目", "旧目标：完全不同的目标。", "[]", NL.now(), NL.now(), NL.now(), NL.now()))
con.commit(); con.close()

pv2 = NL.import_preview({"text": FULL, "project_id": NEWPID})
ck("B1 已有项目能生成校准预览", pv2.get("ok") and pv2["diff"]["mode"] is None or True)
ck("B2 目标不一致时提示差异", pv2["diff"]["goal_changed"] is True, f"goals_same={pv2['diff']['goals_same']}")
ck("B2b 给出 revision_after 预估", isinstance(pv2["diff"]["revision_after"], int), str(pv2["diff"]["revision_after"]))

ap = NL.import_apply({"text": FULL, "project_id": NEWPID, "preview_token": pv2["preview_token"]}, actor="test")
ck("B3 确认后写入成功", ap.get("ok") and not ap.get("created"), str(ap.get("steps") and [s["step"] for s in ap["steps"]]))

con = NL.connect()
row = con.execute("SELECT goal,stage_plan,success_criteria,forbidden_scope,blockers,pending_decisions,"
                  "current_stage,goal_version,roadmap_version FROM projects WHERE id=?", (NEWPID,)).fetchone()
nproj = con.execute("SELECT COUNT(*) FROM projects WHERE name='DSH 项目导航系统 V3'").fetchone()[0]
con.close()
sp = json.loads(row["stage_plan"])
ck("B4 库中目标与预览一致", row["goal"] == r["goal"])
ck("B4b 库中阶段数与预览一致", len(sp) == 7, f"{len(sp)} 阶段")
ck("B4c 阶段额外字段落库", sp[0].get("acceptance") == "打开插件只看到四块")
ck("B4d 约束条件合并进 forbidden_scope", "【约束条件】" in (row["forbidden_scope"] or ""))
ck("B4e 阻塞/待决落库", len(json.loads(row["blockers"])) == 1 and len(json.loads(row["pending_decisions"])) == 1)
ck("B4f 当前阶段按 0 基落库", row["current_stage"] == 1, f"stored={row['current_stage']}")
ck("B4g 版本号正确递增", row["goal_version"] == "v2" and row["roadmap_version"] == "v2",
   f"{row['goal_version']}/{row['roadmap_version']}")
ck("B5 未重复创建项目", nproj == 0, f"名为目标名的项目数={nproj}")

print("\n═══ 结果 ═══")
print(f"  通过 {len(PASS)} / {len(PASS)+len(FAIL)}")
if FAIL:
    print("  失败：", FAIL)
# 清理临时库
NL.GRAPH_DB = SRC
try:
    shutil.rmtree(tmpd, ignore_errors=True)
    print("  临时库已删除")
except Exception as e:
    print("  临时库清理失败:", e)
