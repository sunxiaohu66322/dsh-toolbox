# -*- coding: utf-8 -*-
"""发布《103 统一诊断中枢评估报告》并回读验证。复用现有资料发布链路。"""
from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import 资料发布 as PUB  # noqa: E402

PID = "p-b0e5dcc0"
PATH = os.path.join(HERE, "报告", "103-diagnostic-hub-assessment.md")
BASE = PUB.base_url()


def main() -> int:
    print("base =", BASE)
    print("file =", PATH, os.path.getsize(PATH), "bytes")

    res = PUB.publish(
        PID, PATH,
        category="report",
        stage_no=-1,
        name="103 统一诊断中枢评估报告",
        note="架构方向修订：暂停 101 迁移，评估 103 中枢。发现 9121 门牌体系已建成 80%。",
    )
    print("publish =", json.dumps(res, ensure_ascii=False, indent=2))

    if not res.get("ok"):
        print("!! 发布失败")
        return 1

    did = res.get("document_id") or ""
    # 发布后回读：索引 + 正文
    code, body = PUB.http("GET", f"/api/public/projects/{PID}/docs")
    idx = json.loads(body.decode("utf-8"))
    rel = PUB.rel_of(PATH)
    found = None
    for d in idx.get("documents", []):
        if d.get("path") == rel:
            found = d
            break
    print("\n--- 索引里这一条 ---")
    print(json.dumps(found, ensure_ascii=False, indent=2) if found else f"未找到 path={rel}")
    print("索引总文档数 =", len(idx.get("documents", [])))

    if not did and found:
        did = found.get("document_id")

    if did:
        import urllib.request
        url = f"{BASE}/api/public/docs/{did}/text"
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=10) as r:
                text = r.read().decode("utf-8", "replace")
                hc = r.status
            local = open(PATH, encoding="utf-8").read()
            norm = lambda s: "".join(s.split())
            heads = [ln.strip() for ln in local.splitlines() if ln.strip().startswith("## ")]
            missing = [h for h in heads if h not in text]
            print("\n--- 公网回读 ---")
            print(json.dumps({
                "http": hc,
                "url": url,
                "public_chars": len(text),
                "local_chars": len(local),
                "identical_ignoring_whitespace": norm(text) == norm(local),
                "sections_expected": len(heads),
                "sections_missing": missing,
            }, ensure_ascii=False, indent=2))
        except Exception as e:  # noqa: BLE001
            print("回读失败:", e)
            return 1

    print("\n索引地址 =", f"{BASE}/api/public/projects/{PID}/docs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
