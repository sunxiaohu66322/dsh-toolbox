# -*- coding: utf-8 -*-
import sys, os, json, sqlite3
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import 资料发布 as PUB

PID = "p-b0e5dcc0"
base = os.path.dirname(os.path.abspath(__file__))
path = os.path.join(base, "报告", "batch11-flow-audit.md")

r = PUB.publish(PID, path, category="report",
                note="v2 任务书第一批：FLOW 地图现状核对，只读，纠正上轮节点计数")
print(json.dumps(r, ensure_ascii=False, indent=1))

# 回读索引，确认指向
idx = PUB.do_list(PID)
docs = idx.get("documents") or []
print("\n索引条目数:", idx.get("count"))
for d in docs[:4]:
    print(" ", d.get("category"), "|", d.get("title","")[:42], "|", d.get("document_id"), "| v", d.get("version"))
