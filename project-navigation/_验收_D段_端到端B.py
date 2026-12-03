# -*- coding: utf-8 -*-
"""D 段端到端 v2：修正判据 + 带浏览器 UA 测公网"""
import json, sys, io, sqlite3, time, urllib.request
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

BASE   = "http://127.0.0.1:9180"
PUBLIC = "https://nav.1319766413.lifestyle"
DB     = r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\任务图谱\graph.db"
REAL_SID = "session-4f57cefc-5421-4a8e-b204-ccc1ab04be09"
TEST_SID = "session-e2e-importv2b-" + str(int(time.time()))[-6:]
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36")

def _open(req, timeout=30):
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf8"))
    except urllib.error.HTTPError as e:
        b = e.read().decode("utf8", "replace")
        try: return e.code, json.loads(b)
        except: return e.code, {"_raw": b[:200]}
    except Exception as e:
        return -1, {"error": repr(e)}

def post(path, payload, timeout=30):
    return _open(urllib.request.Request(BASE + path,
        data=json.dumps(payload, ensure_ascii=False).encode("utf8"),
        headers={"Content-Type": "application/json"}), timeout)

def get(url, browser_ua=False, timeout=25):
    h = {"User-Agent": UA} if browser_ua else {}
    return _open(urllib.request.Request(url, headers=h), timeout)

SAMPLE = """项目名称：__验收_导入V2_端到端B
最终目标：验证目标导入 V2 完整链路：预览不写库、确认才写入、字段全部落库、自动绑定会话、状态可持续读取。
成功标准：
1. 结构化字段全部落库
2. 阶段依赖与阶段内任务/交付物/验收可查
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
def chk(n, ok, ev=""): out.append((n, bool(ok), ev))

con = sqlite3.connect(DB); con.row_factory = sqlite3.Row
bb = con.execute("SELECT project_id FROM session_bind WHERE session_id=?", (REAL_SID,)).fetchone()
bp = con.execute("SELECT revision FROM projects WHERE id='p-b0e5dcc0'").fetchone()
base_bind, base_rev = (bb["project_id"] if bb else None), bp["revision"]
con.close()
chk("0 基线记录", True, f"真实绑定={base_bind} 正式项目 rev={base_rev}")

# 1 预览
st, r = post("/api/nav/import-preview", {"sid": TEST_SID, "text": SAMPLE})
parsed, token = r.get("parsed") or {}, r.get("preview_token")
chk("1 预览成功", st == 200 and token, f"stages={len(parsed.get('stages') or [])} token={str(token)[:8]}…")
chk("1b 预览含依赖", any(x.get("depends_on") for x in (parsed.get("stages") or [])),
    json.dumps([x.get("depends_on") for x in (parsed.get("stages") or []) if x.get("depends_on")], ensure_ascii=False))
chk("1c 预览含约束", "仅用于验收" in str(parsed.get("constraints") or ""), str(parsed.get("constraints"))[:34])
chk("1d 预览含 stages 子字段", bool((parsed.get("stages") or [{}])[0].get("tasks")),
    str((parsed.get("stages") or [{}])[0].get("tasks"))[:34])

# 2 预览不写库
con = sqlite3.connect(DB); con.row_factory = sqlite3.Row
rv = con.execute("SELECT revision FROM projects WHERE id='p-b0e5dcc0'").fetchone()["revision"]; con.close()
chk("2 预览不写库", rv == base_rev, f"正式项目 rev {base_rev} -> {rv}")

# 3 写入
st, r = post("/api/nav/import-apply", {"sid": TEST_SID, "text": SAMPLE,
                                       "preview_token": token, "create": True})
newpid = r.get("project_id")
chk("3 写入成功", st == 200 and r.get("ok") and newpid, f"pid={newpid} revision={r.get('revision')}")

if newpid:
    con = sqlite3.connect(DB); con.row_factory = sqlite3.Row
    d = dict(con.execute("SELECT * FROM projects WHERE id=?", (newpid,)).fetchone())
    sd = json.loads(d.get("stage_plan") or "[]")
    chk("4a name", d["name"] == "__验收_导入V2_端到端B", d["name"])
    chk("4b goal", "完整链路" in (d.get("goal") or ""), (d.get("goal") or "")[:36])
    chk("4c 阶段=3", len(sd) == 3, f"{len(sd)}")
    chk("4d 任务", bool((sd[0] or {}).get("tasks")), str((sd[0] or {}).get("tasks"))[:32])
    chk("4e 交付物", bool((sd[0] or {}).get("deliverables")), str((sd[0] or {}).get("deliverables"))[:32])
    chk("4f 验收", bool((sd[0] or {}).get("acceptance")), str((sd[0] or {}).get("acceptance"))[:32])
    chk("4g 依赖", any(x.get("depends_on") for x in sd),
        json.dumps([x.get("depends_on") for x in sd if x.get("depends_on")], ensure_ascii=False))
    chk("4h 约束→forbidden", "仅用于验收" in (d.get("forbidden_scope") or ""), "已在 forbidden_scope")
    chk("4i 不伪造进度", float(d.get("overall") or 0) == 0.0, f"overall={d.get('overall')} cs={d.get('current_stage')}")
    b = con.execute("SELECT project_id FROM session_bind WHERE session_id=?", (TEST_SID,)).fetchone()
    chk("5 自动绑定", bool(b) and b["project_id"] == newpid, f"→ {b['project_id'] if b else None}")
    rb = con.execute("SELECT project_id FROM session_bind WHERE session_id=?", (REAL_SID,)).fetchone()
    chk("5b 真实绑定未动", bool(rb) and rb["project_id"] == base_bind, f"{base_bind} -> {rb['project_id'] if rb else None}")
    con.close()

    # 6 session（修正：顶层 project）
    st, s = get(f"{BASE}/api/nav/session?sid={TEST_SID}")
    p = s.get("project") or {}
    chk("6 session 接口", st == 200 and p.get("id") == newpid, f"→ {p.get('id')} {p.get('name')}")

    # 7 status（修正：摘要结构，判 next_action/blockers 存在）
    st, s = get(f"{BASE}/api/public/projects/{newpid}/status")
    keys = list(s.keys())
    chk("7 status 含新字段", st == 200 and "next_action" in keys and "blockers" in keys,
        f"keys={keys[:6]}…")

    # 8 公网（带浏览器 UA）
    t0 = time.time()
    st, pr = get(f"{PUBLIC}/api/public/projects/{newpid}/status", browser_ua=True)
    chk("8 公网读取", st == 200, f"HTTP {st} · {int((time.time()-t0)*1000)} ms")
    t0 = time.time()
    st2, pr2 = get(f"{PUBLIC}/api/public/projects/p-b0e5dcc0/status", browser_ua=True)
    chk("8b 公网读正式项目", st2 == 200, f"HTTP {st2} · {int((time.time()-t0)*1000)} ms · {(pr2.get('name') or '')[:16]}")

    # 9 软删
    con = sqlite3.connect(DB)
    con.execute("UPDATE projects SET is_deleted=1 WHERE id=?", (newpid,)); con.commit()
    gone = con.execute("SELECT is_deleted FROM projects WHERE id=?", (newpid,)).fetchone()[0]; con.close()
    chk("9 测试项目软删", gone == 1, f"is_deleted={gone}（行保留可追溯）")

print("=" * 100)
print(f"{'检查项':<26} {'结果':>5}  证据")
print("-" * 100)
okc = 0
for n, ok, ev in out:
    if ok: okc += 1
    print(f"{n:<26} {'✓' if ok else '✗':>5}  {ev}")
print("-" * 100)
print(f"通过 {okc}/{len(out)}")
