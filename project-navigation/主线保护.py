"""主线保护器 —— 判定新任务属于 A/B/C/D/E 哪一类，并给出可读理由。

设计依据：PROJECT_NAVIGATION_MAINLINE_GUARD_DESIGN.md
核心纪律（都写在代码里，不是口号）：
  1. A（主线必要）与 B（主线加速）**永不自动拦** —— 规则判错最坏是多干点活，不会卡死主线
  2. C（未来待办）/ D（探索消遣）只**标记 + 进暂缓池**，要人工 approve 才进入当前批次
  3. E（风险阻断）不自动放行也不自动拦，一律转人工
  4. 每条评估必须落 reason（人类可读），不允许只给一个分数
  5. 一票否决：命中项目的 forbidden_scope → 直接转人工

用法：
  python 主线保护.py --evaluate <node_id> [--project p-xxx]
  python 主线保护.py --evaluate-all --project p-xxx
  python 主线保护.py --list [--project p-xxx]          列出全部评估卡
  python 主线保护.py --blocked                         列出暂缓池（待人工放行）
  python 主线保护.py --approve <node_id> --note "为什么放行"
  python 主线保护.py --recheck --project p-xxx          里程碑完成时批量重评 C 类
  python 主线保护.py --show <node_id>
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
GRAPH = os.path.abspath(os.path.join(HERE, "..", "任务图谱", "graph.db"))

CLASS_NAME = {
    "A": "主线必要", "B": "主线加速", "C": "未来待办",
    "D": "探索与消遣", "E": "风险阻断",
}
DECISION = {
    "A": "execute_now", "B": "accelerate", "C": "defer",
    "D": "explore", "E": "human",
}
# 只有这两类会被自动标记为"不进当前批次"
AUTO_BLOCK_CLASSES = ("C", "D")

RISK_WORDS = ("数据丢失", "数据损坏", "不可逆", "泄露", "安全漏洞", "被入侵",
              "备份失效", "误删", "无法恢复", "凭据外泄")
ACCEL_WORDS = ("加速", "优化", "提速", "性能", "缓存", "并行", "自动化", "批量")
EXPLORE_WORDS = ("调研", "研究一下", "看看能不能", "实验", "尝试", "试试",
                 "可能可以", "想法", "探索")


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    con = sqlite3.connect(GRAPH, timeout=15.0)
    con.row_factory = sqlite3.Row
    return con


def ev(con, node_id: str, actor: str, kind: str, from_val: str = "",
       to_val: str = "", payload: dict | None = None) -> None:
    con.execute("INSERT INTO events(ts,node_id,actor,kind,from_val,to_val,payload) "
                "VALUES (?,?,?,?,?,?,?)",
                (now(), node_id, actor, kind, from_val, to_val,
                 json.dumps(payload or {}, ensure_ascii=False)))


# ── 工具 ──────────────────────────────────────────────────────────────

def _norm(s: str) -> str:
    return re.sub(r"\s+", "", (s or "")).lower()


def _kw_hit(text: str, words) -> list[str]:
    t = _norm(text)
    return [w for w in words if _norm(w) and _norm(w) in t]


def _split_criteria(s: str) -> list[str]:
    """把 success_criteria 拆成条目（支持编号行 / 分号 / 换行）。"""
    if not s:
        return []
    parts = []
    for line in re.split(r"[\r\n]+", s):
        line = re.sub(r"^\s*(\d+[.、)]|[-*•])\s*", "", line).strip()
        if line:
            parts.append(line)
    if len(parts) <= 1:
        parts = [x.strip() for x in re.split(r"[；;]", s) if x.strip()]
    return parts


def _overlap(a: str, b: str) -> float:
    """粗粒度重合度：用 2-gram 求交集比例，避免中文分词依赖。"""
    def grams(s: str) -> set[str]:
        s = re.sub(r"[^\w\u4e00-\u9fa5]", "", (s or "").lower())
        return {s[i:i + 2] for i in range(len(s) - 1)} if len(s) > 1 else {s}
    ga, gb = grams(a), grams(b)
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / min(len(ga), len(gb))


def estimate_cost(title: str, body: str) -> tuple[float, float, float, str]:
    """返回 (lo, hi, uncertainty, 依据说明)。只做量级估计，不假装精确。"""
    t = (title or "") + " " + (body or "")[:200]
    if any(w in t for w in ("设计", "方案", "草案")):
        lo, hi, why = 1.0, 3.0, "设计类任务，量级 1–3 小时"
    elif any(w in t for w in ("实现", "开发", "改造", "接入", "重构")):
        lo, hi, why = 2.0, 8.0, "实现类任务，量级 2–8 小时"
    elif any(w in t for w in ("验收", "测试", "验证", "自检", "回归")):
        lo, hi, why = 0.5, 2.0, "验收类任务，量级 0.5–2 小时"
    elif any(w in t for w in ("调查", "审计", "排查", "诊断", "定位")):
        lo, hi, why = 1.0, 4.0, "调查类任务，量级 1–4 小时"
    elif any(w in t for w in ("迁移", "部署", "上线", "发布")):
        lo, hi, why = 1.0, 4.0, "部署类任务，量级 1–4 小时"
    else:
        lo, hi, why = 1.0, 4.0, "无明确动词，按通用量级 1–4 小时估"
    unc = 0.3 if any(w in t for w in ("明确", "单文件", "一处", "定点")) else 0.6
    return lo, hi, unc, why


# ── 判定 ──────────────────────────────────────────────────────────────

def classify(node: dict, project: dict | None, siblings: list[dict]) -> dict:
    """规则判定。返回评估卡字段（不含 id/时间）。"""
    title = node.get("title") or ""
    body = node.get("body") or ""
    text = title + " " + body
    stage_no = int(node.get("stage_no", -1) or -1)

    reasons: list[str] = []
    deriv: list[str] = []

    # ⓿ 已完成的任务不参与拦截：只留档，不进暂缓池
    if (node.get("status") or "").upper() == "DONE":
        lo, hi, unc, why = estimate_cost(title, body)
        return _card(
            cls="A", decision="execute_now", title=title,
            goal_link="已完成的主线工作，留档用",
            milestone=f"阶段 {stage_no if stage_no >= 0 else '未标'}",
            blocks=0, benefit="已产出实际成果", lo=lo, hi=hi, unc=0.05,
            crit=0, deriv=[], can_defer=0, risk=0, auto_blocked=0,
            reason="任务状态已是 DONE —— 评估只作留档，不参与任何拦截；"
                   "已完成的事不需要再决定要不要做。",
        )

    # ① 一票否决：命中项目禁止事项 → 转人工
    forbid = (project or {}).get("forbidden_scope") or ""
    f_items = _split_criteria(forbid)
    for it in f_items:
        if it and _overlap(it, text) >= 0.6:
            return _card(
                cls="E", decision="human", title=title,
                goal_link=f"命中项目禁止事项：「{it[:60]}」",
                milestone="不适用（禁止事项一票否决）",
                blocks=0, benefit="避免违背项目边界",
                lo=0, hi=0, unc=0.9, crit=0, deriv=[],
                can_defer=0, risk=1, auto_blocked=0,
                reason=f"该任务与项目禁止事项高度重合（重合度 "
                       f"{_overlap(it, text):.2f}）：「{it[:80]}」。这类事不能由程序自动放行，"
                       f"必须人工判断是否真的要做。",
            )

    # ② 风险阻断
    rw = _kw_hit(text, RISK_WORDS)
    if rw or (node.get("blocking_reason") and any(w in str(node["blocking_reason"]) for w in RISK_WORDS)):
        lo, hi, unc, why = estimate_cost(title, body)
        return _card(
            cls="E", decision="human", title=title,
            goal_link="与目标的关系：处理风险，本身不推进功能，但不处理会毁掉已有成果",
            milestone=f"当前阶段 {stage_no if stage_no >= 0 else '未标'}",
            blocks=1, benefit="避免不可逆损失",
            lo=lo, hi=hi, unc=unc, crit=1, deriv=[],
            can_defer=0, risk=1, auto_blocked=0,
            reason=f"命中风险词 {rw or ['blocking_reason 含风险描述']}；{why}。"
                   f"风险类一律不自动放行也不自动拦，转人工判断是否立刻停下主线。",
        )

    # ③ 与验收条件强关联 → A
    crit_items = _split_criteria((project or {}).get("success_criteria") or "")
    best, best_score = "", 0.0
    for it in crit_items:
        s = _overlap(it, text)
        if s > best_score:
            best, best_score = it, s
    if best and best_score >= 0.45:
        lo, hi, unc, why = estimate_cost(title, body)
        reasons.append(f"与验收条件重合度 {best_score:.2f}：「{best[:70]}」")
        return _card(
            cls="A", decision="execute_now", title=title,
            goal_link=f"直接对应项目验收条件：「{best[:70]}」",
            milestone=f"当前阶段 {stage_no if stage_no >= 0 else '未标'}",
            blocks=1, benefit=f"完成后推进一条验收条件（{best_score:.2f} 相关）",
            lo=lo, hi=hi, unc=unc, crit=1, deriv=[],
            can_defer=0, risk=0, auto_blocked=0,
            reason="；".join(reasons) + f"。判定为 A 类：不做它，验收条件就缺一块。{why}。",
        )

    # ④ 属于当前阶段 → A
    cur = int((project or {}).get("current_stage", 0) or 0)
    if stage_no >= 0 and stage_no == cur:
        lo, hi, unc, why = estimate_cost(title, body)
        return _card(
            cls="A", decision="execute_now", title=title,
            goal_link=f"属于当前阶段（第 {cur} 阶段）的直接工作",
            milestone=f"当前阶段 {cur}",
            blocks=1, benefit="当前阶段不放行就无法推进",
            lo=lo, hi=hi, unc=unc, crit=1, deriv=[],
            can_defer=0, risk=0, auto_blocked=0,
            reason=f"任务标记在第 {cur} 阶段，而项目当前就在第 {cur} 阶段 —— "
                   f"它属于里程碑内部，判定 A 类。{why}。",
        )

    # ⑤ 加速类 → B
    aw = _kw_hit(text, ACCEL_WORDS)
    if aw and (best_score >= 0.2 or stage_no == cur):
        lo, hi, unc, why = estimate_cost(title, body)
        return _card(
            cls="B", decision="accelerate", title=title,
            goal_link="不直接产出验收物，但能减少后续同类工作耗时",
            milestone=f"当前阶段 {cur}",
            blocks=0, benefit=f"加速现有主线（命中 {aw}）",
            lo=lo, hi=hi, unc=unc, crit=0,
            deriv=["可能引入新的维护点"], can_defer=1, risk=0, auto_blocked=0,
            reason=f"命中加速词 {aw}，且与目标有重合（{best_score:.2f}）或就在当前阶段 —— "
                   f"判定 B 类：可以现在做（永不自动拦），但做完要回主线。{why}。",
        )

    # ⑥ 探索类 → D
    ew = _kw_hit(text, EXPLORE_WORDS)
    if ew:
        lo, hi, unc, why = estimate_cost(title, body)
        return _card(
            cls="D", decision="explore", title=title,
            goal_link="与最终目标没有明确验收关联，属于想法/探索",
            milestone=f"当前阶段 {cur}",
            blocks=0, benefit="可能有启发，但无法证明对当前里程碑有用",
            lo=lo, hi=hi, unc=max(unc, 0.7), crit=0,
            deriv=["探索通常衍生出新问题"], can_defer=1, risk=0,
            auto_blocked=1,
            reason=f"命中探索词 {ew}，且与验收条件重合度仅 {best_score:.2f} —— "
                   f"判定 D 类：记录下来，但不因为提了就自动开始长时间研究。{why}。",
        )

    # ⑦ 阶段在未来 → C
    if stage_no > cur:
        lo, hi, unc, why = estimate_cost(title, body)
        return _card(
            cls="C", decision="defer", title=title,
            goal_link=f"与本项目有关，但在第 {stage_no} 阶段，当前只到第 {cur} 阶段",
            milestone=f"当前 {cur} → 目标 {stage_no}",
            blocks=0, benefit="提前做完也不能缩短当前里程碑",
            lo=lo, hi=hi, unc=unc, crit=0, deriv=[],
            can_defer=1, risk=0, auto_blocked=1,
            reason=f"任务标在第 {stage_no} 阶段，而当前阶段是 {cur} —— "
                   f"判定 C 类：先记进未来待办，等里程碑到了再批量重评。{why}。",
        )

    # ⑧ 兜底：无明确关联 → C（保守：不当成 A，也不当成 D 消遣）
    lo, hi, unc, why = estimate_cost(title, body)
    return _card(
        cls="C", decision="defer", title=title,
        goal_link="未找到与验收条件/阶段的明确关联证据",
        milestone=f"当前阶段 {cur}",
        blocks=0, benefit="不确定；需要更多信息才能判断",
        lo=lo, hi=hi, unc=max(unc, 0.8), crit=0, deriv=[],
        can_defer=1, risk=0, auto_blocked=1,
        reason=f"没有命中验收条件（最高重合 {best_score:.2f}）、不是当前阶段、也不像加速或探索 —— "
               f"判定 C 类并说明「无明确关联证据」。这类判定可靠性低（不确定性 {max(unc, 0.8):.1f}），"
               f"人工只需扫一眼就能改。{why}。",
    )


def _card(*, cls, decision, title, goal_link, milestone, blocks, benefit,
          lo, hi, unc, crit, deriv, can_defer, risk, auto_blocked, reason) -> dict:
    return {
        "guard_class": cls,
        "decision": decision,
        "goal_link": goal_link,
        "milestone_link": milestone,
        "blocks_mainline": int(blocks),
        "benefit": benefit,
        "cost_lo": float(lo),
        "cost_hi": float(hi),
        "uncertainty": float(unc),
        "critical_path": int(crit),
        "derivatives": deriv,
        "can_defer": int(can_defer),
        "risk": int(risk),
        "auto_blocked": int(auto_blocked),
        "reason": reason,
    }


# ── 落库 ──────────────────────────────────────────────────────────────

def save_card(con, node_id: str, pid: str, card: dict, actor: str = "agent") -> dict:
    cost_txt = (f"{card['cost_lo']:g}–{card['cost_hi']:g}h"
                if card["cost_hi"] > 0 else "")
    recheck = ""
    if card["guard_class"] in ("C", "D"):
        recheck = "当前里程碑完成后"
    con.execute(
        "INSERT INTO guard_cards(id,project_id,node_id,guard_class,decision,goal_link,"
        "milestone_link,blocks_mainline,benefit,cost_lo,cost_hi,uncertainty,"
        "critical_path,derivatives,can_defer,risk,auto_blocked,reason,decided_by,"
        "approved,recheck_at,created_at,updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(id) DO UPDATE SET "
        "guard_class=excluded.guard_class, decision=excluded.decision, "
        "goal_link=excluded.goal_link, milestone_link=excluded.milestone_link, "
        "blocks_mainline=excluded.blocks_mainline, benefit=excluded.benefit, "
        "cost_lo=excluded.cost_lo, cost_hi=excluded.cost_hi, "
        "uncertainty=excluded.uncertainty, critical_path=excluded.critical_path, "
        "derivatives=excluded.derivatives, can_defer=excluded.can_defer, "
        "risk=excluded.risk, auto_blocked=excluded.auto_blocked, "
        "reason=excluded.reason, decided_by=excluded.decided_by, "
        "recheck_at=excluded.recheck_at, updated_at=excluded.updated_at",
        (node_id, pid, node_id, card["guard_class"], card["decision"],
         card["goal_link"], card["milestone_link"], card["blocks_mainline"],
         card["benefit"], card["cost_lo"], card["cost_hi"], card["uncertainty"],
         card["critical_path"], json.dumps(card["derivatives"], ensure_ascii=False),
         card["can_defer"], card["risk"], card["auto_blocked"], card["reason"],
         actor, 0, recheck, now(), now()))

    old = con.execute("SELECT guard_class FROM nodes WHERE id=?", (node_id,)).fetchone()
    con.execute("UPDATE nodes SET guard_class=?, guard_cost=?, guard_recheck=? WHERE id=?",
                (card["guard_class"], cost_txt, recheck, node_id))
    ev(con, node_id, actor, "guard_evaluate", (old["guard_class"] if old else "") or "",
       card["guard_class"], {"decision": card["decision"],
                             "auto_blocked": card["auto_blocked"],
                             "reason": card["reason"][:400]})
    return card


def evaluate(node_id: str, project_id: str | None = None, actor: str = "agent") -> dict:
    con = connect()
    try:
        row = con.execute("SELECT * FROM nodes WHERE id=? AND is_deleted=0", (node_id,)).fetchone()
        if not row:
            return {"ok": False, "error": "任务不存在或已删除", "node_id": node_id}
        node = dict(row)
        pid = project_id or node.get("project_id") or ""
        project = None
        if pid:
            p = con.execute("SELECT * FROM projects WHERE id=? AND is_deleted=0", (pid,)).fetchone()
            project = dict(p) if p else None
        sibs = [dict(r) for r in con.execute(
            "SELECT id,title,stage_no,status FROM nodes WHERE project_id=? AND is_deleted=0",
            (pid,))]
        card = classify(node, project, sibs)
        save_card(con, node_id, pid, card, actor)
        con.commit()
        return {"ok": True, "node_id": node_id, "project_id": pid,
                "title": node.get("title", ""), **card}
    finally:
        con.close()


def evaluate_all(pid: str, actor: str = "agent", only_missing: bool = False) -> dict:
    con = connect()
    try:
        q = "SELECT id,guard_class FROM nodes WHERE project_id=? AND is_deleted=0"
        rows = [dict(r) for r in con.execute(q, (pid,))]
        targets = [r["id"] for r in rows
                   if (not only_missing) or not (r.get("guard_class") or "")]
    finally:
        con.close()
    out = []
    for nid in targets:
        r = evaluate(nid, pid, actor)
        out.append({"node_id": nid, "title": r.get("title", ""),
                    "guard_class": r.get("guard_class", ""),
                    "decision": r.get("decision", ""),
                    "auto_blocked": r.get("auto_blocked", 0),
                    "reason": (r.get("reason") or "")[:160]})
    dist: dict[str, int] = {}
    for x in out:
        dist[x["guard_class"]] = dist.get(x["guard_class"], 0) + 1
    return {"ok": True, "project_id": pid, "evaluated": len(out),
            "distribution": dist, "items": out}


def approve(node_id: str, note: str = "", actor: str = "human") -> dict:
    con = connect()
    try:
        r = con.execute("SELECT * FROM guard_cards WHERE id=?", (node_id,)).fetchone()
        if not r:
            return {"ok": False, "error": "没有评估卡，先 --evaluate"}
        c = dict(r)
        con.execute("UPDATE guard_cards SET approved=1, decided_by=?, reason=?, "
                    "updated_at=? WHERE id=?",
                    (actor, (c["reason"] + f"\n[人工放行] {note}").strip(), now(), node_id))
        ev(con, node_id, actor, "guard_approve", c["guard_class"], "APPROVED",
           {"note": note})
        con.commit()
        return {"ok": True, "node_id": node_id, "approved": True,
                "guard_class": c["guard_class"], "note": note}
    finally:
        con.close()


def list_cards(pid: str | None = None, only_blocked: bool = False) -> dict:
    con = connect()
    try:
        q = ("SELECT c.*, n.title, n.status FROM guard_cards c "
             "LEFT JOIN nodes n ON n.id=c.node_id WHERE 1=1")
        args: list = []
        if pid:
            q += " AND c.project_id=?"
            args.append(pid)
        if only_blocked:
            q += " AND c.auto_blocked=1 AND c.approved=0"
        q += " ORDER BY c.guard_class, c.updated_at DESC"
        rows = []
        for r in con.execute(q, args):
            d = dict(r)
            d["derivatives"] = json.loads(d.get("derivatives") or "[]")
            d["class_name"] = CLASS_NAME.get(d["guard_class"], "")
            rows.append(d)
        dist: dict[str, int] = {}
        for d in rows:
            dist[d["guard_class"]] = dist.get(d["guard_class"], 0) + 1
        return {"ok": True, "count": len(rows), "distribution": dist, "cards": rows}
    finally:
        con.close()


def recheck(pid: str, actor: str = "agent") -> dict:
    """里程碑完成时批量重评 C/D 类（任务书要求 5）。"""
    con = connect()
    try:
        rows = [dict(r) for r in con.execute(
            "SELECT node_id FROM guard_cards WHERE project_id=? AND guard_class IN ('C','D') "
            "AND approved=0", (pid,))]
    finally:
        con.close()
    out = []
    for r in rows:
        x = evaluate(r["node_id"], pid, actor)
        out.append({"node_id": r["node_id"], "title": x.get("title", ""),
                    "guard_class": x.get("guard_class", "")})
    changed = [x for x, r in zip(out, rows) if x["guard_class"] != "C"]
    return {"ok": True, "project_id": pid, "rechecked": len(out),
            "changed": len(changed), "items": out}


def main() -> int:
    ap = argparse.ArgumentParser(description="主线保护器")
    ap.add_argument("--project", default="")
    ap.add_argument("--evaluate", default="")
    ap.add_argument("--evaluate-all", action="store_true")
    ap.add_argument("--only-missing", action="store_true")
    ap.add_argument("--approve", default="")
    ap.add_argument("--note", default="")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--blocked", action="store_true")
    ap.add_argument("--show", default="")
    ap.add_argument("--recheck", action="store_true")
    a = ap.parse_args()

    if a.evaluate:
        print(json.dumps(evaluate(a.evaluate, a.project or None), ensure_ascii=False, indent=2))
        return 0
    if a.evaluate_all:
        if not a.project:
            print(json.dumps({"ok": False, "error": "需要 --project"}, ensure_ascii=False))
            return 2
        print(json.dumps(evaluate_all(a.project, only_missing=a.only_missing),
                         ensure_ascii=False, indent=2))
        return 0
    if a.approve:
        print(json.dumps(approve(a.approve, a.note), ensure_ascii=False, indent=2))
        return 0
    if a.recheck:
        if not a.project:
            print(json.dumps({"ok": False, "error": "需要 --project"}, ensure_ascii=False))
            return 2
        print(json.dumps(recheck(a.project), ensure_ascii=False, indent=2))
        return 0
    if a.list or a.blocked:
        r = list_cards(a.project or None, only_blocked=a.blocked)
        if a.blocked:
            r["cards"] = [{
                "node_id": c["node_id"], "title": c.get("title"),
                "guard_class": c["guard_class"], "class_name": c["class_name"],
                "decision": c["decision"], "reason": c["reason"][:300],
            } for c in r["cards"]]
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0
    if a.show:
        r = list_cards(a.project or None)
        one = [c for c in r["cards"] if c["node_id"] == a.show]
        print(json.dumps(one[0] if one else {"ok": False, "error": "无评估卡"},
                         ensure_ascii=False, indent=2))
        return 0
    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
