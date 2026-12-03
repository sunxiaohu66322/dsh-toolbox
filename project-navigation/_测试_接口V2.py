# -*- coding: utf-8 -*-
import sys, io, json, urllib.request, urllib.error
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.path.insert(0, r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\项目导航")
import 导航库 as NL
BASE="http://127.0.0.1:9181"     # 新代码实例（单实例已证）
def post(p,b,t=20):
    rq=urllib.request.Request(BASE+p,data=json.dumps(b).encode(),headers={"Content-Type":"application/json"},method="POST")
    try:
        with urllib.request.urlopen(rq,timeout=t) as r: return r.status,json.loads(r.read().decode())
    except urllib.error.HTTPError as e: return e.code,json.loads(e.read().decode())
def get(p,t=20):
    try:
        with urllib.request.urlopen(BASE+p,timeout=t) as r: return r.status,json.loads(r.read().decode())
    except urllib.error.HTTPError as e: return e.code,json.loads(e.read().decode())
PASS=[];FAIL=[]
def ck(n,c,d=""):
    (PASS if c else FAIL).append(n); print(f"  {'✓ 通过' if c else '✗ 失败'}  {n}"+(f"   [{d}]" if d else ""))

con=NL.connect(); binds=[dict(r) for r in con.execute("SELECT * FROM session_bind ORDER BY created_at DESC")]; con.close()
real=[b for b in binds if not str(b["session_id"]).startswith("session-e2e")]
A,B_=real[0],real[1]
print(f"会话A {A['session_id'][:40]} → {A['project_id']}")
print(f"会话B {B_['session_id'][:40]} → {B_['project_id']}\n")

print("═══ C. 会话隔离 ═══")
sA,rA=get(f"/api/nav/session?sid={A['session_id']}"); pA=rA.get("project") or {}
sB,rB=get(f"/api/nav/session?sid={B_['session_id']}"); pB=rB.get("project") or {}
ck("C1 A 只读到项目 A", rA.get("ok") and pA.get("id")==A["project_id"], f"{pA.get('id')} 《{pA.get('name')}》")
ck("C2 B 只读到项目 B", rB.get("ok") and pB.get("id")==B_["project_id"], f"{pB.get('id')} 《{pB.get('name')}》")
ck("C3 不串台", pA.get("id")!=pB.get("id"), f"{pA.get('id')} ≠ {pB.get('id')}")
ck("C4 名称/进度各自独立", pA.get("name")!=pB.get("name"), f"A={pA.get('overall')}% | B={pB.get('overall')}%")
sU,rU=get("/api/nav/session?sid=session-never-bound-0000")
ck("C5 未绑定不自动选", (not rU.get("ok")) or rU.get("project") is None, f"ok={rU.get('ok')} 候选={len(rU.get('candidates') or [])}")
sN,rN=get("/api/nav/session")
ck("C6 无 sid 明确报错不回退", not rN.get("ok"), str(rN.get("error"))[:34])

print("\n═══ A'. 接口级导入（新代码是否真生效）═══")
FULL=open("_验_导入V2.py",encoding="utf-8-sig").read().split('SAMPLE = """')[1].split('"""')[0]
s,pv=post("/api/nav/import-preview",{"text":FULL,"sid":A["session_id"]})
ck("A1' preview 200", s==200, f"HTTP {s}")
if s==200:
    p=pv["parsed"]
    ck("A2' 7 阶段", len(p["stages"])==7, f"{len(p['stages'])}")
    ck("A3' 依赖 4 条", len(p["dependencies"])==4, str(p["dependencies"]))
    ck("A4' 阶段子字段（任务/交付物/验收）",
       bool(p["stages"][0].get("tasks")) and bool(p["stages"][0].get("deliverables")) and bool(p["stages"][0].get("acceptance")),
       "tasks/deliverables/acceptance 齐")
    ck("A5' supported/unrecognized 字段齐备",
       "unrecognized" in p and len(p.get("supported_fields") or [])>=10,
       f"supported={len(p.get('supported_fields') or [])} unsupported={p.get('unsupported_fields')}")
    ck("A6' 阻塞/待决/当前阶段/进度已解析",
       len(p["blockers"])==1 and len(p["pending_decisions"])==1 and p["current_stage"]==2 and bool(p["progress_note"]),
       f"B={p['blockers']} P={p['pending_decisions']} cur={p['current_stage']}")
    ck("A7' 约束条件解析", bool(p["constraints"]), p["constraints"][:30])
    d=pv.get("diff") or {}
    ck("A8' diff 报告 incoming 详情", (d.get("incoming") or {}).get("dependencies")==4,
       f"incoming.dependencies={(d.get('incoming') or {}).get('dependencies')}")
    # 错误令牌
    s2,bad=post("/api/nav/import-apply",{"text":FULL,"project_id":A["project_id"],"preview_token":"0"*16,"sid":A["session_id"]})
    ck("A9' 错误令牌 → 400 拒绝", s2==400 and "令牌" in str(bad.get("error")), str(bad.get("error"))[:40])
    con=NL.connect(); rev=con.execute("SELECT revision FROM projects WHERE id=?",(A["project_id"],)).fetchone()[0]; con.close()
    ck("A10' 正式库零写入", rev==pA.get("revision"), f"{A['project_id']} rev={rev}")

print("\n═══ 日志可追溯 ═══")
s,lg=get("/api/nav/logs?limit=2&action=import.preview")
for it in (lg.get("items") or [])[:2]:
    d=it.get("detail") or {}
    print(f"  {str(it.get('ts',''))[:19]} {it.get('result')} stages={d.get('stages')} dep={d.get('dependencies')} "
          f"unrec={d.get('unrecognized')} fields={d.get('stage_fields')}")

print("\n═══ 结果 ═══")
print(f"  通过 {len(PASS)} / {len(PASS)+len(FAIL)}")
if FAIL: print("  失败：", FAIL)
