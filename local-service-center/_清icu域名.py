# -*- coding: utf-8 -*-
"""清掉 sun66322.icu 那批域名（用户明确不要了）。

先整份备份 domains.json，再逐条 remove；删完打印剩余清单。
"""
import json
import shutil
import sys
from datetime import datetime

PROJ = r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace"
SVC = PROJ + r"\本地服务控制中心"
sys.path.insert(0, SVC)
from app import domains as D  # noqa: E402

SUFFIX = ".icu"

stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
bak = D.FILE.with_name("domains.json.bak-清icu-%s" % stamp)
shutil.copy2(D.FILE, bak)
print("已备份 →", bak.name)

rows = [r for r in D.all_domains(include_retired=True)
        if (r.get("host") or "").lower().endswith(SUFFIX)]
print("待删 %d 条：" % len(rows))
for r in rows:
    print("  %-28s port=%s http=%s" % (r["host"], r.get("port"), r.get("http_status")))

for r in rows:
    res = D.remove(r["id"])
    print("  删除 %-28s → ok=%s" % (r["host"], res.get("ok")))

left = D.all_domains(include_retired=True)
print()
print("剩余 %d 条：" % len(left))
for r in sorted(left, key=lambda x: (x.get("host") or "", x.get("url_path") or "")):
    print("  %-30s %-22s port=%-6s %s" %
          (r.get("host"), r.get("url_path"), r.get("port"), r.get("status") or "active"))
