# -*- coding: utf-8 -*-
"""核对端口证据是真写了端口，还是碰上了年份/编号这类巧合。只读。"""
import json, re, sys
sys.path.insert(0, __file__.rsplit("\\", 1)[0])
from app import assets as A
from app.paths import APP_DIR

data = A.load()
assets = {a["id"]: a for a in data.get("assets") or []}
m = json.load(open(APP_DIR / "data" / "assets" / "svc_map.json", encoding="utf-8"))
for l in m["links"]:
    a = assets.get(l["asset_id"], {})
    for e in l["evidence"]:
        if e["lens"] != "port":
            continue
        port = str(l.get("port"))
        for k in ("name", "cn_name", "desc", "tags", "path"):
            v = a.get(k)
            s = " ".join(map(str, v)) if isinstance(v, list) else str(v or "")
            for mo in re.finditer(r"(?<!\d)" + re.escape(port) + r"(?!\d)", s):
                lo, hi = max(0, mo.start() - 34), min(len(s), mo.end() + 34)
                print(f"{l['asset_id']} port={port} [{k}] …{s[lo:hi]}…")
