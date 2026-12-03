# -*- coding: utf-8 -*-
"""域名台账与公网前缀注册表 · 冲突体检（只读）"""
import json
import sys
from collections import Counter, defaultdict

PROJ = r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace"
sys.path.insert(0, PROJ + r"\本地服务控制中心")
from app import domains as D  # noqa: E402

print("=== 公网前缀注册表 ===")
d = json.load(open(PROJ + r"\项目导航\公网前缀.json", encoding="utf-8"))
for k, v in sorted(d["prefixes"].items()):
    print("%-26s -> %-6s %s" % (k, v.get("port"), v.get("title", "")))
c = Counter(v.get("port") for v in d["prefixes"].values())
dup = {k: n for k, n in c.items() if n > 1}
print("同端口多前缀:", dup or "无")
print()

rows = D.all_domains(include_retired=True)
print("=== 域名台账：总 %d 条 ===" % len(rows))
g = defaultdict(list)
for r in rows:
    g[r.get("host")].append(r)
for h, rs in sorted(g.items(), key=lambda kv: (-len(kv[1]), kv[0] or "")):
    print("%s  (%d 条)" % (h, len(rs)))
    for r in rs:
        print("   path=%-24s port=%-6s status=%-8s public_ok=%-6s http=%s"
              % (r.get("url_path"), r.get("port"), r.get("status"),
                 r.get("public_ok"), r.get("http_status")))

print()
icu = [r for r in rows if (r.get("host") or "").lower().endswith(".icu")]
print("=== .icu 域名 %d 条 ===" % len(icu))
for r in icu:
    print("  %s  %-28s %-6s port=%s  status=%s" %
          (r["id"], r["host"], r.get("url_path"), r.get("port"), r.get("status")))

print()
print("=== 同端口多记录 ===")
c2 = Counter(r.get("port") for r in rows if r.get("port"))
print({k: v for k, v in c2.items() if v > 1} or "无")
