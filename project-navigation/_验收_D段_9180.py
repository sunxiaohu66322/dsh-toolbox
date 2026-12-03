# -*- coding: utf-8 -*-
import json, sys, io, urllib.request
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
BASE = "http://127.0.0.1:9180"

def post(path, payload, timeout=25):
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

def get(path, timeout=15):
    try:
        with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf8"))
    except Exception as e:
        return -1, {"error": repr(e)}

SID = "session-4f57cefc-5421-4a8e-b204-ccc1ab04be09"

SAMPLE = """项目名称：DSH 项目导航系统 V3
最终目标：把导航插件做成极简导航仪，用户只输入目标、批准途经点、看 FLOW 图。
成功标准：
1. 主界面四区域，打开即可见当前项目
2. 两个不同对话互不串台
约束条件：不改 DNS，不迁 101
禁止事项：不重做已可用的 FLOW 地图

阶段：7 个阶段
1. 前端简化 | 四区域渲染完成 | 20
   任务：删缩略图 / 页签5→2
   交付物：taskcenter-client.js
   验收：打开插件只看到四块
2. 会话绑定 | 两对话各显各项目 | 20
3. 目标导入 | 结构化目标书完整落库 | 15

阶段依赖：
1 -> 2
2 -> 3

当前阶段：2
已验证进度：阶段1 完成 100%
阻塞问题：途经点后端无插点接口
待决事项：是否先做第二批

风险登记：暂无
"""

results = []
# D1 解析完整目标书
st, r = post("/api/nav/import-preview", {"sid": SID, "text": SAMPLE})
parsed = (r.get("parsed") or {})
results.append(("D1 完整目标书解析", st, r.get("ok"), f"stages={len(parsed.get('stages') or [])}"))
# D2 阻断字段
for k, want in [("goal", "极简导航仪"), ("success_criteria", "四区域"),
                ("forbidden_scope", "FLOW"), ("constraints", "101"),
                ("blockers", "插点"), ("pending_decisions", "第二批")]:
    v = str(parsed.get(k) or "")
    results.append((f"D2 {k}", st, (want in v), (v[:44].replace("\n","/") or "(空)")))
# D3 阶段子字段
s0 = (parsed.get("stages") or [{}])[0]
results.append(("D3 阶段 tasks", st, bool(s0.get("tasks")), str(s0.get("tasks"))[:40]))
results.append(("D3 阶段 deliverables", st, bool(s0.get("deliverables")), str(s0.get("deliverables"))[:40]))
results.append(("D3 阶段 acceptance", st, bool(s0.get("acceptance")), str(s0.get("acceptance"))[:40]))
# D4 依赖
deps = [x for x in (parsed.get("stages") or []) if x.get("depends_on")]
results.append(("D4 依赖关系", st, len(deps) > 0, json.dumps([x.get("depends_on") for x in deps], ensure_ascii=False)[:50]))
# D5 未识别字段
unrec = parsed.get("unrecognized") or []
results.append(("D5 unrecognized", st, len(unrec) > 0, json.dumps(unrec, ensure_ascii=False)[:70]))
# D6 current_stage
results.append(("D6 current_stage", st, parsed.get("current_stage") is not None, str(parsed.get("current_stage"))))
# D7 错令牌拒绝
st2, r2 = post("/api/nav/import-apply", {"sid": SID, "text": SAMPLE,
                                         "preview_token": "0"*16, "create": False})
results.append(("D7 错令牌拒绝", st2, (st2 == 400 and not r2.get("ok")), str(r2.get("error"))[:60]))
# D8 预览不写库
_, before = get("/api/public/projects/p-b0e5dcc0/status")
st, r = post("/api/nav/import-preview", {"sid": SID, "text": SAMPLE})
_, after = get("/api/public/projects/p-b0e5dcc0/status")
rev_b = (before.get("revision"), ((before.get("project") or {}).get("revision")))
rev_a = (after.get("revision"), ((after.get("project") or {}).get("revision")))
results.append(("D8 预览不写库", st, rev_b == rev_a, f"{rev_b} -> {rev_a}"))
# D9 无 sid
st, r = post("/api/nav/import-preview", {"text": SAMPLE})
results.append(("D9 无 sid 行为", st, True, f"ok={r.get('ok')} err={str(r.get('error'))[:40]}"))
# D10 会话绑定
st, r = get("/api/nav/session?sid=" + SID)
b = (r.get("binding") or r)
results.append(("D10 会话绑定", st, r.get("ok"), f"project={b.get('project_id') or b.get('project') or '?'}"))

print(f"{'检查项':<24} {'HTTP':>5} {'结果':>6}  证据")
print("-" * 96)
okc = 0
for name, code, ok, ev in results:
    mark = "✓" if ok else "✗"
    if ok: okc += 1
    print(f"{name:<24} {code:>5} {mark:>6}  {ev}")
print("-" * 96)
print(f"通过 {okc}/{len(results)}")
