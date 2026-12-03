# -*- coding: utf-8 -*-
"""发布《第十三批 · 插件导航化改造（第一批）》并回读验证。复用现有资料发布链路。"""
import json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import 资料发布 as PUB

PID = "p-b0e5dcc0"
PATH = os.path.join(HERE, "报告", "batch13-nav-slim-flow-link.md")
BASE = PUB.base_url()

print("base =", BASE)
print("file =", PATH, os.path.getsize(PATH), "bytes")

res = PUB.publish(
    PID, PATH, category="report", stage_no=-1,
    name="第十三批 · 插件导航化改造（第一批：界面精简 + FLOW 大图链接 + 隔离复核）",
    note=("主界面改为极简：新增 FlowLaunch 唯一地图入口（按钮 + 可复制 URL），"
          "移除顶部阶段缩略条、Roadmap 收进诊断折叠、NavHeader 技术行折叠、"
          "清除硬编码「七阶段」。隔离 6/6 实测通过（测试绑定验完即删）；"
          "FLOW 双项目 HTTP 200 且数据层内容不同。途经点后端无接口，如实标注未放空按钮。"
          "插件界面渲染因未重启 DSH 而未验证。"))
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
print("索引条目数 =", len(idx.get("documents", [])))
if not did and found:
    did = found.get("document_id")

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
