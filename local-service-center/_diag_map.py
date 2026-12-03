# -*- coding: utf-8 -*-
"""诊断：资产台账与服务的字段结构，为映射表做依据。只读。"""
import json, os, re

ROOT = os.path.dirname(os.path.abspath(__file__))
A = os.path.join(ROOT, "data", "assets", "assets.json")
S = os.path.join(ROOT, "data", "services.json")

def load(p):
    with open(p, "r", encoding="utf-8") as f:
        return json.load(f)

def items(j, *keys):
    if isinstance(j, list):
        return j
    for k in keys:
        if isinstance(j.get(k), list):
            return j[k]
    for v in j.values():
        if isinstance(v, list):
            return v
    return []

aj = load(A)
sj = load(S)
assets = items(aj, "items", "assets")
svcs = items(sj, "services", "items")

print("== assets.json 顶层 ==", type(aj).__name__, list(aj.keys())[:10] if isinstance(aj, dict) else len(aj))
print("assets 条数:", len(assets))
if assets:
    print("字段:", sorted(assets[0].keys()))
    print("样例:", json.dumps(assets[0], ensure_ascii=False)[:600])

print("\n== services.json 顶层 ==", type(sj).__name__, list(sj.keys())[:10] if isinstance(sj, dict) else len(sj))
print("services 条数:", len(svcs))
if svcs:
    print("字段:", sorted(svcs[0].keys()))
    print("样例:", json.dumps(svcs[0], ensure_ascii=False)[:600])

# 服务里有 dir/工作目录 的
dirk = [k for k in (svcs[0].keys() if svcs else []) if re.search(r"dir|cwd|path|work", k, re.I)]
print("\n可能含目录的字段:", dirk)
for k in dirk:
    n = sum(1 for s in svcs if str(s.get(k) or "").strip())
    print(f"  {k}: 非空 {n}/{len(svcs)}")

print("\n== 资产分类 ==")
from collections import Counter
print(Counter(a.get("category") for a in assets).most_common())

print("\n== 资产是否含端口字样 ==")
portpat = re.compile(r"127\.0\.0\.1[:：](\d{2,5})|localhost[:：](\d{2,5})|端口\s*(\d{2,5})|\b(\d{4,5})\s*端口")
hit = 0
for a in assets:
    blob = " ".join(str(a.get(k) or "") for k in ("name", "path", "note", "desc", "summary", "tags", "category"))
    if portpat.search(blob):
        hit += 1
print("含本机端口字样的资产:", hit, "/", len(assets))

print("\n== 服务列表（端口 + 名称 + 目录）==")
for s in svcs:
    port = s.get("port") or s.get("Port")
    name = s.get("name") or s.get("title") or ""
    d = ""
    for k in dirk:
        d = str(s.get(k) or "")
        if d:
            break
    print(f"  {port}\t{name[:34]}\t{d[:60]}")
