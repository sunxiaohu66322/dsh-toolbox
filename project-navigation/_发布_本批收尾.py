# -*- coding: utf-8 -*-
"""发布《AI 项目导航系统 · 收尾验收报告》并回读验证。复用现有资料发布链路。"""
import json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import 资料发布 as PUB

PID = "p-b0e5dcc0"
PATH = os.path.join(HERE, "报告", "final-acceptance-navigation-20261025.md")
BASE = PUB.base_url()

print("base =", BASE)
print("file =", PATH, os.path.getsize(PATH), "bytes")

res = PUB.publish(PID, PATH, category="report", stage_no=-1,
                  name="AI 项目导航系统 · 收尾验收报告",
                  note="网页/插件/外部读取三线验收：修 3 缺陷，23/23 端到端 + 42/42 插件通过；外部 AI 读取无法本机验证。")
print("publish =", json.dumps(res, ensure_ascii=False, indent=2))
if not res.get("ok"):
    print("!! 发布失败"); raise SystemExit(1)

did = res.get("document_id") or ""
code, body = PUB.http("GET", f"/api/public/projects/{PID}/docs")
idx = json.loads(body.decode("utf-8"))
rel = PUB.rel_of(PATH)
found = next((d for d in idx.get("documents", []) if d.get("path") == rel), None)
print("\n--- 索引条目 ---")
print(json.dumps(found, ensure_ascii=False, indent=2) if found else f"未找到 {rel}")
print("索引协作数 =", len(idx.get("documents", [])))
if not did and found: did = found.get("document_id")

if did:
    import urllib.request
    url = f"{BASE}/api/public/docs/{did}/text"
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with op.open(url, timeout=20) as r:
        text = r.read().decode("utf-8", "replace"); hc = r.status
    local = open(PATH, encoding="utf-8").read()
    norm = lambda s: "".join(s.split())
    heads = [ln.strip() for ln in local.splitlines() if ln.strip().startswith("## ")]
    missing = [h for h in heads if h not in text]
    print("\n--- 公网回读 ---")
    print(json.dumps({"http": hc, "doc_id": did, "url": url,
                      "public_chars": len(text), "local_chars": len(local),
                      "identical": norm(text) == norm(local),
                      "sections_expected": len(heads), "sections_missing": missing},
                     ensure_ascii=False, indent=2))
print("\n索引地址 =", f"{BASE}/api/public/projects/{PID}/docs")
