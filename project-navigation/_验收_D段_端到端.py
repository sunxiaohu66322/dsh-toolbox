# -*- coding: utf-8 -*-
"""D 段端到端：预览 -> 写入 -> 落库校验 -> 绑定 -> 状态 -> FLOW -> 公网 -> 软删
   安全约束：用【隔离测试 sid】，绝不使用真实会话 sid，避免覆盖真实绑定。"""
import json, sys, io, sqlite3, time, urllib.request
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

BASE   = "http://127.0.0.1:9180"
PUBLIC = "https://nav.1319766413.lifestyle"
DB     = r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\任务图谱\graph.db"
REAL_SID = "session-4f57cefc-5421-4a8e-b204-ccc1ab04be09"
TEST_SID = "session-e2e-importv2-" + str(int(time.time()))[-6:]

def post(path, payload, timeout=30):
    req = urllib.request.Request(BASE + path,
        data=json.dumps(payload, ensure_ascii=False).encode("utf8"),
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf8"))
    except Exception as e:
        return -1, {"error": repr(e)}

def get(url, timeout=20):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf8"))
    except urllib.error.HTTPError as e:
        return e.code, {"_raw": e.read()[:200].decode("utf8", "replace")}
    except Exception as e:
        return -1, {"error": repr(e)}

SAMPLE = """项目名称：__验收_导入V2_端到端
最终目标：验证目标导入 V2 的完整链路：预览不写库、确认才写入、字段全部落库、自动绑定会话、状态与 FLOW 可持续读取。
成功标准：
1. 14 项结构化字段全部落库
2. 阶段依赖与阶段内任务/交付物/验收可查
3. 预览阶段 revision 不变
约束条件：仅用于验收，验收后软删
禁止事项：不得影响正式项目
阶段：3 个阶段
1. 预览 | 只算不写 | 40
   任务：解析完整目标书
   交付物：parsed 结构
   验收：revision 前后一致
2. 写入 | 确认后落库 | 40
   任务：apply 写入
   交付物：projects 行
   验收：字段逐项比对
3. 验证 | 绑定与读取 | 20
   任务：读 session / status / FLOW
   交付物：验收报告
   验收：三处一致
阶段依赖：
1 -> 2
2 -> 3
当前阶段：1
阻塞问题：无
待决事项：无
"""

out = []
def chk(name, ok, ev=""):
    out.append((name, ok, ev))

# ── 0 基线：真实绑定先记下 ──
con = sqlite3.connect(DB); con.row_factory = sqlite3.Row
before_bind = con.execute("SELECT project_id FROM session_bind WHERE session_id=?", (REAL_SID,)).fetchone()
before_proj = con.execute("SELECT revision,goal,stage_plan FROM projects WHERE id='p-b0e5dcc0'").fetchone()
base = {"bind": before_bind["project_id"] if before_bind else None,
        "rev": before_proj["revision"], "stages": len(json.loads(before_proj["stage_plan"] or "[]"))}
con.close()
chk("0 基线记录", True, f"真实绑定={base['bind']} rev={base['rev']} 阶段={base['stages']}")

# ── 1 预览（不写库）──
st, r = post("/api/nav/import-preview", {"sid": TEST_SID, "text": SAMPLE})
parsed = r.get("parsed") or {}
token = r.get("preview_token")
chk("1 预览成功", st == 200 and bool(token), f"stages={len(parsed.get('stages') or [])} token={str(token)[:8]}…")
chk("1b 预览含依赖", any(x.get("depends_on") for x in (parsed.get("stages") or [])),
    json.dumps([x.get("depends_on") for x in (parsed.get("stages") or []) if x.get("depends_on")], ensure_ascii=False))
chk("1c 预览含约束", "仅用于验收" in str(parsed.get("constraints") or ""), str(parsed.get("constraints"))[:40])

# ── 2 预览后 revision 未变 ──
con = sqlite3.connect(DB); con.row_factory = sqlite3.Row
p2 = con.execute("SELECT revision FROM projects WHERE id='p-b0e5dcc0'").fetchone(); con.close()
chk("2 预览不写库", p2["revision"] == base["rev"], f"{base['rev']} -> {p2['revision']}")

# ── 3 写入（create）──
st, r = post("/api/nav/import-apply", {"sid": TEST_SID, "text": SAMPLE,
                                       "preview_token": token, "create": True})
newpid = r.get("project_id")
chk("3 写入成功", st == 200 and r.get("ok") and bool(newpid), f"pid={newpid} revision={r.get('revision')}")

if newpid:
    # ── 4 落库逐字段核对 ──
    con = sqlite3.connect(DB); con.row_factory = sqlite3.Row
    row = con.execute("SELECT * FROM projects WHERE id=?", (newpid,)).fetchone()
    d = dict(row) if row else {}
    stages_db = json.loads(d.get("stage_plan") or "[]")
    chk("4a name 落库", d.get("name") == "__验收_导入V2_端到端", str(d.get("name")))
    chk("4b goal 落库", "完整链路" in (d.get("goal") or ""), (d.get("goal") or "")[:40])
    chk("4c 阶段数=3", len(stages_db) == 3, f"{len(stages_db)} 个")
    chk("4d 阶段任务落库", bool((stages_db[0] or {}).get("tasks")), str((stages_db[0] or {}).get("tasks"))[:40])
    chk("4e 阶段验收落库", bool((stages_db[0] or {}).get("acceptance")), str((stages_db[0] or {}).get("acceptance"))[:36])
    chk("4f 依赖落库", any(x.get("depends_on") for x in stages_db),
        json.dumps([x.get("depends_on") for x in stages_db if x.get("depends_on")], ensure_ascii=False))
    chk("4g 约束进 forbidden", "仅用于验收" in (d.get("forbidden_scope") or ""), (d.get("forbidden_scope") or "")[:40])
    chk("4h 进度不伪造", float(d.get("overall") or 0) == 0.0 and int(d.get("current_stage") or 0) == 0,
        f"overall={d.get('overall')} current_stage={d.get('current_stage')}")
    # ── 5 自动绑定 ──
    b = con.execute("SELECT project_id FROM session_bind WHERE session_id=?", (TEST_SID,)).fetchone()
    chk("5 自动绑定测试 sid", bool(b) and b["project_id"] == newpid, f"-> {b['project_id'] if b else None}")
    # ── 5b 真实绑定未被动 ──
    rb = con.execute("SELECT project_id FROM session_bind WHERE session_id=?", (REAL_SID,)).fetchone()
    chk("5b 真实绑定未受影响", bool(rb) and rb["project_id"] == base["bind"],
        f"{base['bind']} -> {rb['project_id'] if rb else None}")
    con.close()

    # ── 6 会话接口读回 ──
    st, r = get(f"{BASE}/api/nav/session?sid={TEST_SID}")
    proj = (r.get("binding") or {}).get("project") or {}
    chk("6 session 接口", st == 200 and proj.get("id") == newpid, f"→ {proj.get('id')} {proj.get('name')}")

    # ── 7 status / FLOW 数据 ──
    st, s = get(f"{BASE}/api/public/projects/{newpid}/status")
    chk("7 status 可读", st == 200, f"stages={len(((s.get('project') or {}).get('stage_plan') or []))}")

    # ── 8 公网读取（隧道）──
    t0 = time.time()
    st, pr = get(f"{PUBLIC}/api/public/projects/{newpid}/status", timeout=25)
    chk("8 公网读取", st == 200, f"HTTP {st} · {int((time.time()-t0)*1000)} ms")

    # ── 9 软删（清理，不硬删）──
    con = sqlite3.connect(DB)
    con.execute("UPDATE projects SET is_deleted=1, updated_at=datetime('now','localtime') WHERE id=?", (newpid,))
    con.execute("INSERT INTO events(ts,node_id,actor,kind,from_val,to_val,payload) VALUES (datetime('now','localtime'),NULL,'agent','project_softdelete',?,?,'验收清理')", (newpid, ""))
    con.commit()
    gone = con.execute("SELECT is_deleted FROM projects WHERE id=?", (newpid,)).fetchone()[0]
    con.close()
    chk("9 测试项目已软删", gone == 1, f"is_deleted={gone}（行保留，可追溯）")

print("=" * 100)
print(f"{'检查项':<26} {'结果':>5}  证据")
print("-" * 100)
okc = 0
for n, ok, ev in out:
    if ok: okc += 1
    print(f"{n:<26} {'✓' if ok else '✗':>5}  {ev}")
print("-" * 100)
print(f"通过 {okc}/{len(out)}   测试 sid = {TEST_SID}")
