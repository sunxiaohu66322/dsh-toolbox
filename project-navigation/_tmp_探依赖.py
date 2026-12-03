# -*- coding: utf-8 -*-
import sys, io, json, re
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.path.insert(0, r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\项目导航")
import 导航库 as NL

# 直接测正则
for s in ["阶段依赖：", "阶段依赖:", "1 -> 2", "2 -> 3, 4", "3 -> 5"]:
    print(f"  {s!r:20} DEPS_HEAD={bool(NL._RE_DEPS_HEAD.match(s))}  EDGE={bool(NL._RE_DEP_EDGE.match(s))}")

print()
S = """阶段：3 个阶段
1. 甲 | c1 | 20
2. 乙 | c2 | 20
3. 丙 | c3 | 20

阶段依赖：
1 -> 2
2 -> 3
"""
r = NL.parse_import_text(S)
print("dependencies =", r["dependencies"])
print("unrecognized =", r["unrecognized"])
print("stages depends_on =", [s.get("depends_on") for s in r["stages"]])
