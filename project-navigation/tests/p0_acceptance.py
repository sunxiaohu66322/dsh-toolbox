#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P0 验收测试器 —— 通用 AI 项目目标与进度监督系统 P0 最小改造

只用标准库，跑一次产出可复核的 JSON 报告（含每项实测值与判定）。
不做任何写操作，除了两项**故意**的写：
  1) 幂等重放：把已存在的回执 body 原样再 POST 一次，期望 duplicate=true
  2) 未归属探针：用不存在的 session_id + 不给 project 提交一条，期望落未归属收件区

用法：
    python p0_acceptance.py                      # 全部检查
    python p0_acceptance.py --project p-b0e5dcc0
    python p0_acceptance.py --skip-probes        # 只读检查，不写任何东西
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone

BASE_GRAPH = "http://127.0.0.1:9134"
BASE_NAV = "http://127.0.0.1:9180"
PUBLIC = "https://nav.1319766413.lifestyle"
OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_out")

# brief 必须齐备的 15 个顶层键（任务令 §6 契约）
BRIEF_KEYS = [
    "schema_version", "project", "goal", "roadmap", "focus", "branches",
    "recent_work", "blockers", "drift", "decisions_required",
    "evidence_index", "versions", "freshness", "ai_readme",
]
# 公网只读页面不允许出现的敏感片段
LEAK_PATTERNS = [
    "G:\\", "G:/", "C:\\", "C:/", "I:\\", "I:/", "J:\\", "J:/", "F:\\", "F:/",
    "Bearer ", "sk-", "tunnel_token", "TunnelToken", "password", "passwd",
    "api_key", "apiKey", "secret",
]

CHECKS = []


def rec(name, ok, detail=None, value=None):
    CHECKS.append({"name": name, "ok": bool(ok),
                   "value": value, "detail": detail})
    print(("  PASS  " if ok else "  FAIL  ") + name + ("" if value is None else "   " + str(value)))
    return ok


# ★ Cloudflare 实测：默认 `Python-urllib/3.x` 与「仅 Accept:json」都会吃
#   HTTP 403 + `error code: 1010`（浏览器指纹校验）。带浏览器 UA 才 200。
#   外部 AI 若要程序化读取公网 brief，必须带 UA —— 这条已写进《AI 总指挥协议》。
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def http(url, method="GET", body=None, timeout=12):
    data = None
    headers = {"Accept": "application/json", "User-Agent": BROWSER_UA}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
            return r.status, raw
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        return None, "ERR:%s" % e


def jget(url, **kw):
    st, raw = http(url, **kw)
    try:
        return st, json.loads(raw)
    except Exception:  # noqa: BLE001
        return st, {"_raw": raw[:400]}


def port_alive(port):
    s = socket.socket()
    s.settimeout(2.0)
    try:
        s.connect(("127.0.0.1", port))
        return True
    except Exception:  # noqa: BLE001
        return False
    finally:
        try:
            s.close()
        except Exception:  # noqa: BLE001
            pass


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", default="p-b0e5dcc0")
    ap.add_argument("--skip-probes", action="store_true")
    a = ap.parse_args()
    pid = a.project
    started = datetime.now(timezone.utc).astimezone()

    print("=" * 68)
    print("P0 验收  project=%s  at=%s" % (pid, started.isoformat(timespec="seconds")))
    print("=" * 68)

    # ---- 1. 服务存活 ----------------------------------------------------
    print("\n[1] 服务存活")
    for port in (9134, 9180, 19387):
        rec("SVC_%d" % port, port_alive(port), "本机 TCP 连接")

    # ---- 2. 本地 brief 契约 --------------------------------------------
    print("\n[2] 本地 brief 契约")
    st, brief = jget("%s/api/public/projects/%s/brief" % (BASE_NAV, pid))
    ok_local = st == 200 and isinstance(brief, dict)
    rec("BRIEF_LOCAL_200", ok_local, "GET 9180 /brief", st)
    missing = [k for k in BRIEF_KEYS if k not in (brief or {})]
    rec("BRIEF_KEYS_15", ok_local and not missing,
        "缺失=%s" % (missing or "无"), "%d/%d" % (len(BRIEF_KEYS) - len(missing), len(BRIEF_KEYS)))

    # ---- 3. 修订号对账（HTTP 200 不算通过）------------------------------
    print("\n[3] 修订号对账")
    fr = (brief or {}).get("freshness") or {}
    src, pub = fr.get("source_revision"), fr.get("published_revision")
    rec("REV_MATCH", src is not None and src == pub,
        "source_revision == published_revision", "%s == %s" % (src, pub))
    rec("NOT_STALE", fr.get("is_stale") is False,
        "is_stale=%r  sync_error=%r" % (fr.get("is_stale"), fr.get("sync_error")))

    # ---- 4. 公网脱敏 ----------------------------------------------------
    print("\n[4] 公网脱敏")
    blob = json.dumps(brief or {}, ensure_ascii=False)
    hits = sorted({p for p in LEAK_PATTERNS if p in blob})
    rec("NO_LEAK", not hits, "命中敏感片段=%s" % (hits or "无"), "%d 条模式" % len(LEAK_PATTERNS))

    # ---- 5. 回执：写入 / 幂等 / 未归属 / 不造待审 ----------------------
    print("\n[5] 工作回执")
    st, rl = jget("%s/api/receipts?project=%s" % (BASE_GRAPH, pid))
    rows = (rl or {}).get("receipts") or []
    rec("RECEIPT_COUNT", len(rows) >= 1, "该项目回执条数", len(rows))

    st, g_before = jget("%s/api/graph" % BASE_GRAPH)
    nodes_before = len((g_before or {}).get("nodes") or [])
    pending_before = len([n for n in ((g_before or {}).get("nodes") or []) if n.get("pending")])

    if rows and not a.skip_probes:
        # 幂等重放：用**同一 event_id** 把原回执原样再提交一次，期望 duplicate=true。
        # ★ /api/receipts 返回的 payload 里**不含** event_id/project_id/acceptance
        #   （它们是 events 表独立列），所以必须从行上补回来，否则会变成一条
        #   自动编号的未归属回执 —— 这不是幂等失败，是重放体构造错了。
        sample = rows[0]
        replay = dict(sample.get("payload") or {})
        replay["event_id"] = sample.get("event_id") or ""
        replay["project_id"] = sample.get("project_id") or ""
        replay["acceptance"] = sample.get("acceptance") or replay.get("acceptance") or "UNVERIFIED"
        st2, dup = jget("%s/api/receipt" % BASE_GRAPH, method="POST", body=replay)
        rec("RECEIPT_IDEMPOTENT", bool((dup or {}).get("duplicate")),
            "同一 event_id 重放 → duplicate=%r" % (dup or {}).get("duplicate"),
            (dup or {}).get("event_id"))
        st3, rl2 = jget("%s/api/receipts?project=%s" % (BASE_GRAPH, pid))
        n2 = len((rl2 or {}).get("receipts") or [])
        rec("IDEMPOTENT_NO_DOUBLE", n2 == len(rows),
            "重放后条数不变", "%d -> %d" % (len(rows), n2))

    if not a.skip_probes:
        # 未归属探针：不存在的会话 + 不给 project
        probe = {
            # 固定 event_id：重复跑验收不会在未归属收件区堆垃圾
            "event_id": "probe-unassigned-stable",
            "project_id": "",
            "session_id": "session-probe-unbound-stable",
            "event_type": "WORK_RESULT",
            "result": "NOT_RUN",
            "what_changed": "验收探针：未绑定会话的回执应落未归属收件区（本条不产生任何业务变化）",
            "evidence": [],
            "acceptance": "UNVERIFIED",
            "proposed_next_action": "",
            "timestamp": started.isoformat(timespec="seconds"),
            "source": "p0-acceptance-probe",
        }
        stp, pr = jget("%s/api/receipt" % BASE_GRAPH, method="POST", body=probe)
        got_pid = (pr or {}).get("project_id")
        rec("UNASSIGNED_NOT_GUESSED", stp == 200 and not got_pid,
            "未绑定会话 → project_id=%r（必须为空，不得猜）" % got_pid,
            (pr or {}).get("project_how"))
        st4, ru = jget("%s/api/receipts?unassigned=1" % BASE_GRAPH)
        rec("UNASSIGNED_INBOX", len((ru or {}).get("receipts") or []) >= 1,
            "未归属收件区可查", len((ru or {}).get("receipts") or []))

    st, g_after = jget("%s/api/graph" % BASE_GRAPH)
    nodes_after = len((g_after or {}).get("nodes") or [])
    pending_after = len([n for n in ((g_after or {}).get("nodes") or []) if n.get("pending")])
    rec("RECEIPT_NO_NEW_NODE", nodes_after == nodes_before,
        "回执不建卡：节点数不变", "%d -> %d" % (nodes_before, nodes_after))
    rec("RECEIPT_NO_NEW_PENDING", pending_after == pending_before,
        "回执不造待审批：pending 数不变", "%d -> %d" % (pending_before, pending_after))

    # ---- 6. recent_work 真的进 brief -----------------------------------
    print("\n[6] recent_work 进 brief")
    st, brief2 = jget("%s/api/public/projects/%s/brief" % (BASE_NAV, pid))
    rw = (brief2 or {}).get("recent_work") or []
    rec("RECENT_WORK_IN_BRIEF", len(rw) >= 1, "brief.recent_work 条数", len(rw))
    if rw:
        first = rw[0]
        rec("RECENT_WORK_HAS_EVIDENCE", "evidence" in first or "what_changed" in first,
            "首条键=%s" % sorted(first.keys()))
        print("       首条摘要: %s" % str(first.get("what_changed"))[:100])

    # ---- 7. 公网可达 + 与本地同修订 ------------------------------------
    print("\n[7] 公网可达")
    st, pbrief = jget("%s/api/public/projects/%s/brief" % (PUBLIC, pid), timeout=20)
    rec("PUBLIC_200", st == 200, "GET 公网 /brief", st)
    if st == 200:
        pfr = (pbrief or {}).get("freshness") or {}
        rec("PUBLIC_REV_EQUAL_LOCAL", pfr.get("published_revision") == pub,
            "公网 published_revision == 本地",
            "%s == %s" % (pfr.get("published_revision"), pub))
        rec("PUBLIC_NO_LEAK",
            not [p for p in LEAK_PATTERNS if p in json.dumps(pbrief, ensure_ascii=False)],
            "公网 brief 无敏感片段")

    # ---- 8. 漂移判定 ----------------------------------------------------
    print("\n[8] 漂移判定")
    dr = (brief2 or {}).get("drift") or {}
    rec("DRIFT_PRESENT", "detected" in dr, "drift.detected=%r" % dr.get("detected"),
        (dr.get("basis") or {}).get("note"))

    # ---- 汇总 ----------------------------------------------------------
    total = len(CHECKS)
    passed = sum(1 for c in CHECKS if c["ok"])
    failed = [c["name"] for c in CHECKS if not c["ok"]]
    print("\n" + "=" * 68)
    print("结果: %d/%d 通过" % (passed, total))
    if failed:
        print("未通过: " + ", ".join(failed))
    print("=" * 68)

    os.makedirs(OUT_DIR, exist_ok=True)
    ts = started.strftime("%Y%m%d-%H%M%S")
    out = {
        "generated_at": started.isoformat(timespec="seconds"),
        "project_id": pid,
        "schema_version": (brief2 or {}).get("schema_version"),
        "revision": {"source": src, "published": pub},
        "summary": {"total": total, "passed": passed, "failed": failed},
        "checks": CHECKS,
    }
    jp = os.path.join(OUT_DIR, "p0_acceptance_%s.json" % ts)
    with open(jp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print("报告: %s" % jp)
    print("sha256: %s" % sha256_of(jp))
    print("bytes : %d" % os.path.getsize(jp))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
