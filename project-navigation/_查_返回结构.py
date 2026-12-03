# -*- coding: utf-8 -*-
import json, sys, io, urllib.request
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
BASE = "http://127.0.0.1:9180"
PUB  = "https://nav.1319766413.lifestyle"

def get(url, timeout=20):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf8", "replace")
        try: return e.code, json.loads(body)
        except: return e.code, {"_raw": body[:300]}
    except Exception as e:
        return -1, {"error": repr(e)}

SID = "session-4f57cefc-5421-4a8e-b204-ccc1ab04be09"

print("=" * 90)
print("① /api/nav/session 真实返回结构")
st, r = get(f"{BASE}/api/nav/session?sid={SID}")
print(f"   HTTP {st}")
print("   顶层键:", list(r.keys()))
print("   binding 类型:", type(r.get("binding")).__name__)
b = r.get("binding")
if isinstance(b, dict):
    print("   binding 键:", list(b.keys()))
    print("   binding.project 类型:", type(b.get("project")).__name__)
    if isinstance(b.get("project"), dict):
        print("   binding.project.id =", b["project"].get("id"), "/ name =", b["project"].get("name"))
print("   project 顶层:", (r.get("project") or {}).get("id") if isinstance(r.get("project"), dict) else r.get("project"))
print()
print(json.dumps(r, ensure_ascii=False)[:900])

print()
print("=" * 90)
print("② /api/public/projects/<id>/status 真实返回结构（用公开项目 p-b0e5dcc0）")
st, s = get(f"{BASE}/api/public/projects/p-b0e5dcc0/status")
print(f"   HTTP {st}")
print("   顶层键:", list(s.keys()) if isinstance(s, dict) else type(s))
pj = s.get("project") or {}
print("   project 键:", list(pj.keys())[:16] if isinstance(pj, dict) else type(pj))
sp = pj.get("stage_plan")
print("   project.stage_plan 类型:", type(sp).__name__, "长度:", len(sp) if hasattr(sp, "__len__") else "?")
print("   顶层 stage_plan:", type(s.get("stage_plan")).__name__, len(s.get("stage_plan") or []))
print("   roadmap 顶层:", type(s.get("roadmap")).__name__, len(s.get("roadmap") or []))

print()
print("=" * 90)
print("③ 公网对「未公开新项目」的响应（判断 403 是否正常）")
NPID = "p-aa15720c"   # 刚才软删的测试项目
st, pr = get(f"{PUB}/api/public/projects/{NPID}/status", timeout=25)
print(f"   HTTP {st}  →", json.dumps(pr, ensure_ascii=False)[:200])
print()
print("   对照：公网读公开项目")
st2, pr2 = get(f"{PUB}/api/public/projects/p-b0e5dcc0/status", timeout=25)
print(f"   HTTP {st2}  项目={((pr2.get('project') or {}).get('name'))}  rev={((pr2.get('project') or {}).get('revision'))}")
