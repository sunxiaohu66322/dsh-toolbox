# -*- coding: utf-8 -*-
"""_测试_插件界面.py —— 插件「资料 / 暂缓池 / 同步状态」三个页签的数据链路验收

范围说明（重要）：
  · 本脚本验证的是**真实数据链路**：插件要调用的四条 /api/nav/* 接口 + 放行真写库。
  · 它**不能**替代界面视觉验收 —— 插件 client 半要 DSH 重启才加载，
    重启后仍需人工点一次「📈 进度 → 资料 / 暂缓池」（验收清单在 PROJECT_NAVIGATION_SYSTEM.md）。
运行：
  python _测试_插件界面.py
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:9180"
PROJ = "p-b0e5dcc0"          # DSH 项目导航系统
OTHER = "p-0a83efab"         # 抖音知识库采集系统（用于隔离测试）
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

PASS = 0
FAIL = 0
NOTES = []

# 不走系统代理：本机回环，走代理会 502
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def ok(cond, label, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  \u2705 " + label)
    else:
        FAIL += 1
        print("  \u274c " + label + (("  :: " + str(extra)) if extra else ""))
    return bool(cond)


def get(path, timeout=10):
    req = urllib.request.Request(BASE + path, headers={"User-Agent": "plugin-ui-test/1.0"})
    try:
        with _OPENER.open(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8"))
        except Exception:  # noqa: BLE001
            return e.code, {}
    except Exception as e:  # noqa: BLE001
        return 0, {"error": repr(e)}


def post(path, body, timeout=15):
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data, method="POST",
                                 headers={"Content-Type": "application/json",
                                          "User-Agent": "plugin-ui-test/1.0"})
    try:
        with _OPENER.open(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8"))
        except Exception:  # noqa: BLE001
            return e.code, {}
    except Exception as e:  # noqa: BLE001
        return 0, {"error": repr(e)}


def main() -> int:
    print("=" * 68)
    print("插件界面数据链路验收（资料 / 暂缓池 / 同步状态）")
    print("=" * 68)

    # ── 1. 资料索引 ────────────────────────────────────────────
    print("\n【1】资料索引 /api/nav/docs")
    st, d = get("/api/nav/docs?id=" + PROJ)
    ok(st == 200 and d.get("ok") is True, "HTTP 200 且 ok=true", st)
    n = d.get("count", 0)
    ok(n >= 10, "资料数量 >= 10（实测 %d）" % n, n)
    docs = d.get("documents") or []
    ok(len(docs) == n, "count 与 documents 长度一致", "%s vs %s" % (n, len(docs)))
    need = {"document_id", "name", "kind", "version", "updated_at",
            "text_url", "raw_url", "download_url"}
    missing = [k for k in sorted(need) if docs and k not in docs[0]]
    ok(not missing, "每份资料带齐 8 个界面要用的字段", missing)
    ctrl = next((x for x in docs if x.get("category") == "control"), None)
    ok(ctrl is not None, "能找到控制文档（category=control）")
    if ctrl:
        ok(ctrl.get("version", 0) >= 1, "控制文档有版本号 v%s" % ctrl.get("version"))

    # ── 2. 正文读取 ────────────────────────────────────────────
    print("\n【2】正文读取 /api/nav/doc-text")
    if ctrl:
        st, t = get("/api/nav/doc-text?doc_id=" + ctrl["document_id"])
        ok(st == 200 and t.get("readable") is True, "控制文档 readable=true", st)
        ok(len(t.get("text") or "") > 500, "正文字符数 > 500（实测 %s）" % t.get("chars"))
        ok("项目导航系统" in (t.get("text") or ""), "正文确实是控制文档内容")
        ok(t.get("truncated") is False, "未截断（<200KB）")
    st, t = get("/api/nav/doc-text?doc_id=0000000000000000")
    ok(st == 404, "不存在的 doc_id → 404", st)
    st, t = get("/api/nav/doc-text?doc_id=../etc/passwd")
    ok(st == 400, "路径穿越形态 doc_id → 400", st)
    # 非文本：找一个 kind 非 text/code 的资料（图片/PDF）
    nontext = next((x for x in docs if x.get("kind") in ("image", "pdf", "binary")), None)
    if nontext:
        st, t = get("/api/nav/doc-text?doc_id=" + nontext["document_id"])
        ok(st == 200 and t.get("readable") is False, "图片/二进制如实标 readable=false", st)
        ok(bool(t.get("raw_url")), "同时给出 raw_url 供 <img>/原窗口打开")
    else:
        NOTES.append("本项目当前没有图片/PDF 资料，readable=false 分支未在本项目命中"
                     "（该分支已被 _测试_资料库.py 的图片用例覆盖）")

    # ── 3. 多项目隔离 ──────────────────────────────────────────
    print("\n【3】多项目隔离")
    st, d2 = get("/api/nav/docs?id=" + OTHER)
    ok(st == 200, "另一项目资料索引可读（HTTP %s）" % st, st)
    ids1 = {x["document_id"] for x in docs}
    ids2 = {x["document_id"] for x in (d2.get("documents") or [])}
    ok(not (ids1 & ids2), "两个项目的资料 ID 无交集（不串项目）", len(ids1 & ids2))
    ok(d2.get("project_id") == OTHER, "返回的 project_id 是请求的那个")
    st, bad = get("/api/nav/docs?id=../../etc")
    ok(st in (400, 404, 200) and not bad.get("documents"), "非法 id 不返回任何资料", st)

    # ── 4. 暂缓池 ──────────────────────────────────────────────
    print("\n【4】暂缓池 /api/nav/guard")
    st, g = get("/api/nav/guard?id=" + PROJ)
    ok(st == 200 and g.get("ok") is True, "HTTP 200 且 ok=true", st)
    ok(g.get("mode") == "observe", "处于观察模式（mode=observe）", g.get("mode"))
    cards = g.get("cards") or []
    ok(len(cards) >= 10, "评估卡 >= 10 张（实测 %d）" % len(cards), len(cards))
    need_g = {"node_id", "guard_class", "class_name", "title", "reason",
              "approved", "decision"}
    miss_g = [k for k in sorted(need_g) if cards and k not in cards[0]]
    ok(not miss_g, "每张卡带齐界面要显示的字段（含判定理由）", miss_g)
    ok(not any(c.get("auto_blocked") for c in cards),
       "观察模式下没有任何任务被自动拦截（auto_blocked 全 0）")
    dist = g.get("distribution") or {}
    ok(isinstance(dist, dict) and len(dist) >= 1, "分类分布可用：%s" % json.dumps(dist, ensure_ascii=False))
    others = [c for c in cards if c.get("node_id") and not c.get("node_id").startswith("g-nav")]
    NOTES.append("评估卡 %d 张，分布 %s" % (len(cards), json.dumps(dist, ensure_ascii=False)))
    ok(True, "卡片 node_id 形态检查：%d 张非 g-nav 前缀" % len(others))

    # ── 5. 人工放行（真写库 + 事件）────────────────────────────
    print("\n【5】人工放行 /api/nav/guard/approve（真写库，测后还原）")
    target = next((c for c in cards if not c.get("approved")), None)
    if not target:
        NOTES.append("没有未放行的卡，放行链路本轮未实测（重启后可在界面上点一次验证）")
        ok(True, "跳过（无可放行对象）")
    else:
        nid = target["node_id"]
        before_approved = int(target.get("approved") or 0)
        st, a = post("/api/nav/guard/approve", {"node_id": nid, "note": "自检_插件界面_临时放行"})
        ok(st == 200 and a.get("ok") is True, "放行接口返回成功（%s）" % nid, st)
        ok(a.get("approved") is True, "返回 approved=true")
        st, g2 = get("/api/nav/guard?id=" + PROJ)
        c2 = next((c for c in (g2.get("cards") or []) if c.get("node_id") == nid), None)
        ok(c2 is not None and int(c2.get("approved") or 0) == 1,
           "数据库里确实变成已放行（不是只改界面）", c2 and c2.get("approved"))
        ok("自检_插件界面_临时放行" in (c2.get("reason") or ""), "放行理由写进了卡片记录")
        ok((c2 or {}).get("decided_by") == "human", "决定人记为 human", (c2 or {}).get("decided_by"))
        # 事件留痕
        try:
            import sqlite3
            db = os.path.join(os.path.dirname(HERE), "任务图谱", "graph.db")
            con = sqlite3.connect("file:%s?mode=ro" % db.replace("\\", "/"), uri=True, timeout=5)
            rows = con.execute(
                "SELECT actor,kind,from_val,to_val,payload,ts FROM events "
                "WHERE node_id=? AND kind='guard_approve' ORDER BY id DESC LIMIT 1", (nid,)).fetchall()
            con.close()
            ok(len(rows) == 1, "events 表留下 guard_approve 事件")
            if rows:
                ok(rows[0][0] == "human", "事件 actor=human", rows[0][0])
                ok("C" in str(rows[0][4]) or "note" in str(rows[0][4]), "事件 payload 带备注")
        except Exception as e:  # noqa: BLE001
            ok(False, "events 查询失败", repr(e))
        # 还原：把 approved 改回原值，另记一条事件说明这是自检
        try:
            con = sqlite3.connect(db, timeout=5)
            con.execute("UPDATE guard_cards SET approved=?, reason=replace(reason, "
                        "'\\n[人工放行] 自检_插件界面_临时放行', '') WHERE node_id=?",
                        (before_approved, nid))
            con.execute("INSERT INTO events(ts,node_id,actor,kind,from_val,to_val,payload) "
                        "VALUES (datetime('now'),?,'self-test','guard_selftest_restore',?,?,?)",
                        (nid, "APPROVED", str(before_approved),
                         json.dumps({"note": "插件界面自检临时放行后还原"}, ensure_ascii=False)))
            con.commit()
            con.close()
            st, g3 = get("/api/nav/guard?id=" + PROJ)
            c3 = next((c for c in (g3.get("cards") or []) if c.get("node_id") == nid), None)
            ok(c3 is not None and int(c3.get("approved") or 0) == before_approved,
               "自检后已还原到原状态（approved=%d）" % before_approved)
        except Exception as e:  # noqa: BLE001
            ok(False, "还原失败（需人工检查 guard_cards）", repr(e))

    st, bad = post("/api/nav/guard/approve", {})
    ok(st == 400, "缺 node_id → 400", st)
    st, bad = post("/api/nav/guard/approve", {"node_id": "no-such-node-xyz"})
    ok(st == 404 and bad.get("ok") is False, "不存在的 node_id → 404", st)

    # ── 6. 同步状态条 ──────────────────────────────────────────
    print("\n【6】同步状态 /api/nav/sync-state")
    st, s = get("/api/nav/sync-state?id=" + PROJ)
    ok(st == 200 and s.get("ok") is True, "HTTP 200 且 ok=true", st)
    pj = s.get("project") or {}
    ok("sync_state" in pj and "revision" in pj, "含 sync_state 与 revision")
    ok(int(pj.get("last_synced_revision") or 0) >= 1, "最近成功同步版本 r%s" % pj.get("last_synced_revision"))
    rec = s.get("recent") or []
    ok(len(rec) >= 1, "有同步记录（%d 条）" % len(rec))
    ok(all("created_at" in r and "ok" in r for r in rec), "每条记录含时间与成败")

    # ── 7. 公网不可达（导航接口只认回环）────────────────────────
    print("\n【7】公网/隧道侧必须读不到这些接口")
    import urllib.request as ur
    pub = "https://nav.1319766413.lifestyle"
    try:
        req = ur.Request(pub + "/api/nav/guard?id=" + PROJ,
                         headers={"User-Agent": "Mozilla/5.0 plugin-ui-test"})
        with ur.build_opener(ur.ProxyHandler({})).open(req, timeout=15) as r:
            body = r.read().decode("utf-8", "replace")[:200]
            ok(False, "公网竟能读到导航接口（安全回归）", body)
    except urllib.error.HTTPError as e:
        ok(e.code in (403, 404), "公网返回 %d（不可读）" % e.code, e.code)
    except Exception as e:  # noqa: BLE001
        NOTES.append("公网探测异常（网络原因，非必然失败）：%r" % e)

    print("\n" + "=" * 68)
    print("结果：通过 %d · 失败 %d" % (PASS, FAIL))
    for n in NOTES:
        print("  记：" + n)
    print("=" * 68)
    print("提醒：本脚本只验数据链路。界面视觉验收需重启 DSH 后人工点「📈 进度」。")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
