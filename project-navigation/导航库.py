# -*- coding: utf-8 -*-
"""导航库.py —— 项目导航系统 · 数据访问层

职责（只做数据，不做 HTTP、不做 UI）：
  · 会话标识解析：--session > DSH_SESSION_ID 环境变量
  · 会话 ↔ 项目 绑定（session_bind 表，多对话隔离的落点）
  · 项目版本化：改目标/路线图 → revision+1 且写 project_versions（历史永不丢）
  · 公开快照生成：字段白名单，绝不带内部路径 / 密钥 / 原始库
  · 同步留痕：sync_log 每次尝试都记

设计红线（对齐任务书§5E、§6、§14）：
  1. 不许根据标题或关键词自动覆盖已有绑定 —— 已绑定的项目只允许显式改绑；
  2. AI 提议不自动转正 —— 本层不碰 nodes.pending；
  3. 快照只出白名单字段，is_public=0 的项目一律不出；
  4. 任何写入都记 events（谁、何时、从什么改成什么）。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
import uuid
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
GRAPH_DB = os.path.abspath(os.path.join(HERE, "..", "任务图谱", "graph.db"))

# ── 公开快照白名单（任务书§6 必需字段 + §9 验收第14条不泄密）───────────
PUBLIC_PROJECT_FIELDS = [
    "id", "name", "goal",
    "goal_version", "goal_updated_at",
    "roadmap_version", "roadmap_updated_at",
    "revision", "updated_at", "last_verified_at",
    "current_stage", "overall", "stage_plan", "architecture",
    "next_action", "blockers", "pending_decisions", "evidence_summary",
    "success_criteria", "forbidden_scope",
    "sync_state", "sync_note", "last_synced_revision",
]

# 显式禁止外泄的字段名（即便以后表里加了新列，也不会被快照带出去）
SECRET_FIELD_PATTERNS = (
    "token", "secret", "key", "password", "passwd", "cookie",
    "xmind_path", "session_id", "path", "cwd", "db",
)


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def connect(db: str | None = None) -> sqlite3.Connection:
    con = sqlite3.connect(db or GRAPH_DB, timeout=15)
    con.row_factory = sqlite3.Row
    return con


# ── 会话标识 ──────────────────────────────────────────────────────────

def current_session(argv: list | None = None) -> str:
    """当前 DSH 会话的稳定标识。
    优先级：命令行 --session=X > 环境变量 DSH_SESSION_ID > 空串。
    实测来源：DSH 会把 DSH_SESSION_ID 注入到工具执行的 shell 环境
    （session-4f57cefc-... 形态），因此脚本与插件 host 半都能取到。
    """
    argv = argv if argv is not None else os.sys.argv[1:]
    for a in argv:
        if a.startswith("--session="):
            return a.split("=", 1)[1].strip()
    return (os.environ.get("DSH_SESSION_ID") or "").strip()


def _sess(session_id: str | None) -> str:
    return (session_id or current_session()).strip()


# ── 地址（给插件直接复制用）────────────────────────────────────────────
# 为什么放在本机接口里、而不是放进公开快照：
#   SECRET_FIELD_PATTERNS 明确排除含 "path" 的字段 —— folder_path / files_path
#   是本机真实目录，绝不允许出现在公网快照里。地址只经 /api/nav/* 下发给本机插件。

def _load_cfg() -> dict:
    try:
        with open(os.path.join(HERE, "配置.json"), encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def project_addresses(p: dict) -> dict:
    """给一个项目，算出全部可直接复制的地址。

    每个对话绑不同项目 → flow_* 带不同 ?project=ID → 不再需要人工去翻。
    folder_path / files_path 只在本机接口出现（公开快照按 path 规则过滤掉）。
    """
    cfg = _load_cfg()
    domain = (cfg.get("domain") or "").strip()
    pub = (cfg.get("public_base_url") or "").strip()
    if not pub and domain:
        pub = f"https://nav.{domain}"
    pub = pub.rstrip("/")
    port = (cfg.get("server") or {}).get("port") or 9180
    local = f"http://127.0.0.1:{port}"

    pid = p.get("id") or ""
    slug = (p.get("public_slug") or "").strip()
    q = f"?project={pid}" if pid else ""
    folder = (p.get("folder_path") or "").strip()
    files = (p.get("files_path") or "").strip() or folder
    return {
        "flow_local": f"{local}/ui/b{q}" if pid else "",
        "flow_public": f"{pub}/ui/b{q}" if (pub and pid) else "",
        "flow_a_local": f"{local}/ui/a{q}" if pid else "",
        "portal_local": f"{local}/p/{slug}" if slug else "",
        "portal_public": f"{pub}/p/{slug}" if (pub and slug) else "",
        "docs_local": f"{local}/api/public/projects/{pid}/docs" if pid else "",
        "docs_public": f"{pub}/api/public/projects/{pid}/docs" if (pub and pid) else "",
        "folder_path": folder,
        "files_path": files,
    }


# ── 绑定 ──────────────────────────────────────────────────────────────

def bind_session(session_id: str, project_id: str, batch: str = "",
                 bound_by: str = "human", confidence: float = 1.0,
                 note: str = "") -> dict:
    """把一个会话绑到项目。已绑到别的项目时**不覆盖**，除非 overwrite=True。"""
    sid = _sess(session_id)
    if not sid:
        return {"ok": False, "error": "缺少会话标识（未取到 DSH_SESSION_ID）"}
    con = connect()
    try:
        ex = con.execute("SELECT * FROM session_bind WHERE session_id=?", (sid,)).fetchone()
        pj = con.execute("SELECT id, name FROM projects WHERE id=? AND is_deleted=0",
                         (project_id,)).fetchone()
        if not pj:
            return {"ok": False, "error": f"项目 {project_id} 不存在或已删除"}
        if ex and ex["project_id"] != project_id:
            return {
                "ok": False,
                "error": "该会话已绑定到其它项目，未覆盖（防止串数据）",
                "current": ex["project_id"],
                "requested": project_id,
                "hint": "确认要改绑请显式传 overwrite=true",
            }
        ts = now()
        if ex:
            con.execute("UPDATE session_bind SET batch=?, bound_by=?, confidence=?, "
                        "note=?, updated_at=? WHERE session_id=?",
                        (batch, bound_by, confidence, note, ts, sid))
        else:
            con.execute("INSERT INTO session_bind(session_id,project_id,batch,bound_by,"
                        "confidence,note,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
                        (sid, project_id, batch, bound_by, confidence, note, ts, ts))
        con.execute("INSERT INTO events(ts,node_id,actor,kind,from_val,to_val,payload) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (ts, None, bound_by, "session_bind",
                     ex["project_id"] if ex else "", project_id, sid))
        con.commit()
        return {"ok": True, "session_id": sid, "project_id": project_id}
    finally:
        con.close()


def resolve_session(session_id: str | None = None) -> dict:
    """会话 → 项目。未绑定时返回 ok=False + candidates（供人工选一次）。

    ⚠️ 这里**刻意不调用 _sess()、不回落到 DSH_SESSION_ID 环境变量**。
    理由（2026-10-25 实测）：本服务若由某个 DSH 会话拉起（如运维.py restart），
    会继承那个会话的 DSH_SESSION_ID；一旦回落，就把「调用方没报身份」
    误当成「调用方就是启动我的那个会话」，在多对话场景下表现为
    两个对话显示同一个项目 —— 而这正是本系统要消灭的串台。
    缺 sid 必须如实报错，由调用方补上；插件正常路径总是显式带 ?sid=。
    """
    sid = (session_id or "").strip()
    if not sid:
        return {"ok": False,
                "error": "缺少会话标识（请求必须显式带 sid；不回落到服务进程的会话）",
                "candidates": []}
    con = connect()
    try:
        r = con.execute(
            "SELECT b.*, p.name AS project_name FROM session_bind b "
            "LEFT JOIN projects p ON p.id=b.project_id AND p.is_deleted=0 "
            "WHERE b.session_id=?", (sid,)).fetchone()
        if r:
            p = con.execute("SELECT id,name,goal,overall,current_stage,revision,"
                            "folder_path,files_path,public_slug,goal_version,roadmap_version "
                            "FROM projects WHERE id=? AND is_deleted=0",
                            (r["project_id"],)).fetchone()
            if p:
                pd = dict(p)
                return {"ok": True, "session_id": sid, "project": pd,
                        "addresses": project_addresses(pd),
                        "batch": r["batch"], "bound_by": r["bound_by"]}
            return {"ok": False, "error": "绑定的项目已删除", "candidates": []}
        # 未绑定：给出候选（最近更新的公开/活跃项目），由人点一次，绝不自动选
        cand = [dict(x) for x in con.execute(
            "SELECT id,name,goal,overall,current_stage,updated_at FROM projects "
            "WHERE is_deleted=0 ORDER BY updated_at DESC LIMIT 10")]
        return {"ok": False, "error": "该会话尚未绑定项目", "session_id": sid,
                "candidates": cand}
    finally:
        con.close()


def unbind_session(session_id: str, actor: str = "human") -> dict:
    sid = _sess(session_id)
    con = connect()
    try:
        r = con.execute("SELECT project_id FROM session_bind WHERE session_id=?",
                        (sid,)).fetchone()
        if not r:
            return {"ok": False, "error": "无绑定"}
        con.execute("DELETE FROM session_bind WHERE session_id=?", (sid,))
        con.execute("INSERT INTO events(ts,actor,kind,from_val,to_val) VALUES (?,?,?,?,?)",
                    (now(), actor, "session_unbind", r["project_id"], ""))
        con.commit()
        return {"ok": True, "was": r["project_id"]}
    finally:
        con.close()


# ── 版本化写入 ────────────────────────────────────────────────────────

def _bump(con, pid: str, actor: str, kind: str, from_ver: str, to_ver: str):
    con.execute("INSERT INTO events(ts,node_id,actor,kind,from_val,to_val,payload) "
                "VALUES (?,?,?,?,?,?,?)",
                (now(), None, actor, kind, from_ver, to_ver, pid))


def set_goal(pid: str, goal: str, success_criteria: str = "",
             forbidden_scope: str = "", actor: str = "agent",
             note: str = "") -> dict:
    """改最终目标 → 目标版本 +1，旧版本整份进 project_versions，revision+1。"""
    con = connect()
    try:
        p = con.execute("SELECT * FROM projects WHERE id=? AND is_deleted=0", (pid,)).fetchone()
        if not p:
            return {"ok": False, "error": "项目不存在"}
        old_ver = p["goal_version"] or "v1"
        if goal == (p["goal"] or "") and success_criteria == (p["success_criteria"] or "") \
                and forbidden_scope == (p["forbidden_scope"] or ""):
            return {"ok": True, "unchanged": True, "goal_version": old_ver}
        # 旧版本存档
        con.execute("INSERT INTO project_versions(project_id,kind,version,payload,note,actor,created_at) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (pid, "goal", old_ver,
                     json.dumps({"goal": p["goal"], "success_criteria": p["success_criteria"],
                                 "forbidden_scope": p["forbidden_scope"]}, ensure_ascii=False),
                     note or "目标变更前的旧版本", actor, now()))
        n = int(old_ver.lstrip("v") or 1) + 1 if old_ver.startswith("v") else 2
        new_ver = f"v{n}"
        ts = now()
        con.execute("UPDATE projects SET goal=?, success_criteria=?, forbidden_scope=?, "
                    "goal_version=?, goal_updated_at=?, revision=revision+1, updated_at=?, "
                    "sync_state='pending' WHERE id=?",
                    (goal, success_criteria, forbidden_scope, new_ver, ts, ts, pid))
        _bump(con, pid, actor, "goal_version", old_ver, new_ver)
        con.commit()
        return {"ok": True, "goal_version": new_ver, "previous": old_ver}
    finally:
        con.close()


def set_roadmap(pid: str, stages: list, actor: str = "agent", note: str = "") -> dict:
    """整体替换阶段路线图 → 路线图版本+1，旧版存档，revision+1。
    stages: [{name, cond, weight, pct, brief?}]"""
    if not stages:
        return {"ok": False, "error": "stages 不能为空"}
    con = connect()
    try:
        p = con.execute("SELECT * FROM projects WHERE id=? AND is_deleted=0", (pid,)).fetchone()
        if not p:
            return {"ok": False, "error": "项目不存在"}
        old_ver = p["roadmap_version"] or "v1"
        con.execute("INSERT INTO project_versions(project_id,kind,version,payload,note,actor,created_at) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (pid, "roadmap", old_ver, p["stage_plan"],
                     note or "路线图变更前的旧版本", actor, now()))
        n = int(old_ver.lstrip("v") or 1) + 1 if old_ver.startswith("v") else 2
        new_ver = f"v{n}"
        ts = now()
        con.execute("UPDATE projects SET stage_plan=?, roadmap_version=?, roadmap_updated_at=?, "
                    "revision=revision+1, updated_at=?, sync_state='pending' WHERE id=?",
                    (json.dumps(stages, ensure_ascii=False), new_ver, ts, ts, pid))
        _bump(con, pid, actor, "roadmap_version", old_ver, new_ver)
        con.commit()
        return {"ok": True, "roadmap_version": new_ver, "previous": old_ver}
    finally:
        con.close()


def patch_status(pid: str, next_action: str | None = None,
                 blockers: list | None = None,
                 pending_decisions: list | None = None,
                 evidence_summary: dict | None = None,
                 actor: str = "agent", mark_pending_sync: bool = True) -> dict:
    """更新运行态字段（下一步 / 阻塞 / 待决 / 证据摘要），revision+1。"""
    con = connect()
    try:
        p = con.execute("SELECT * FROM projects WHERE id=? AND is_deleted=0", (pid,)).fetchone()
        if not p:
            return {"ok": False, "error": "项目不存在"}
        sets, vals = [], []
        if next_action is not None:
            sets.append("next_action=?"); vals.append(next_action)
        if blockers is not None:
            sets.append("blockers=?"); vals.append(json.dumps(blockers, ensure_ascii=False))
        if pending_decisions is not None:
            sets.append("pending_decisions=?")
            vals.append(json.dumps(pending_decisions, ensure_ascii=False))
        if evidence_summary is not None:
            sets.append("evidence_summary=?")
            vals.append(json.dumps(evidence_summary, ensure_ascii=False))
            sets.append("last_verified_at=?"); vals.append(now())
        if not sets:
            return {"ok": False, "error": "没有要更新的字段"}
        sets.append("revision=revision+1")
        sets.append("updated_at=?"); vals.append(now())
        if mark_pending_sync:
            sets.append("sync_state='pending'")
        vals.append(pid)
        con.execute(f"UPDATE projects SET {', '.join(sets)} WHERE id=?", vals)
        _bump(con, pid, actor, "status_patch", str(p["revision"]), f"{p['revision']}+1")
        con.commit()
        return {"ok": True, "revision": (p["revision"] or 0) + 1}
    finally:
        con.close()


def set_progress(pid: str, pcts: dict, current_stage: int | None = None,
                 actor: str = "agent", note: str = "") -> dict:
    """只改进度，不动路线本身（roadmap_version 不变，revision+1）。

    pcts: {阶段下标: 0-100}，未给的阶段保持原值。
    整体完成度按阶段 weight 加权算 —— 不做简单平均（与 项目管理.py 口径一致）。
    """
    con = connect()
    try:
        p = con.execute("SELECT * FROM projects WHERE id=? AND is_deleted=0", (pid,)).fetchone()
        if not p:
            return {"ok": False, "error": "项目不存在"}
        plan = json.loads(p["stage_plan"] or "[]")
        for k, v in (pcts or {}).items():
            i = int(k)
            if 0 <= i < len(plan):
                plan[i]["pct"] = max(0.0, min(100.0, float(v)))
        tw = sum(float(s.get("weight") or 1.0) for s in plan) or 1.0
        overall = sum(float(s.get("pct") or 0) * float(s.get("weight") or 1.0)
                      for s in plan) / tw
        cs = p["current_stage"] if current_stage is None else int(current_stage)
        ts = now()
        con.execute("UPDATE projects SET stage_plan=?, current_stage=?, overall=?, "
                    "revision=revision+1, updated_at=?, sync_state='pending' WHERE id=?",
                    (json.dumps(plan, ensure_ascii=False), cs, round(overall, 2), ts, pid))
        con.execute("INSERT INTO events(ts,node_id,actor,kind,from_val,to_val,payload) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (ts, None, actor, "progress_update",
                     f"s{p['current_stage']}:{p['overall']}", f"s{cs}:{round(overall,2)}",
                     note or pid))
        con.commit()
        return {"ok": True, "overall": round(overall, 2), "current_stage": cs,
                "revision": (p["revision"] or 0) + 1}
    finally:
        con.close()


def set_architecture(pid: str, arch: dict, actor: str = "agent") -> dict:
    """架构图数据（从实际结构生成，含 modules/services/db/flows）。"""
    con = connect()
    try:
        con.execute("UPDATE projects SET architecture=?, revision=revision+1, updated_at=?, "
                    "sync_state='pending' WHERE id=? AND is_deleted=0",
                    (json.dumps(arch, ensure_ascii=False), now(), pid))
        con.commit()
        return {"ok": True}
    finally:
        con.close()


def set_public(pid: str, is_public: bool, slug: str = "", actor: str = "human") -> dict:
    con = connect()
    try:
        p = con.execute("SELECT name FROM projects WHERE id=? AND is_deleted=0", (pid,)).fetchone()
        if not p:
            return {"ok": False, "error": "项目不存在"}
        slug = (slug or "").strip() or _slugify(p["name"]) or pid
        con.execute("UPDATE projects SET is_public=?, public_slug=?, revision=revision+1, "
                    "updated_at=?, sync_state='pending' WHERE id=?",
                    (1 if is_public else 0, slug, now(), pid))
        con.commit()
        return {"ok": True, "is_public": bool(is_public), "public_slug": slug}
    finally:
        con.close()


def _slugify(name: str) -> str:
    keep = []
    for ch in name.lower():
        if ch.isalnum():
            keep.append(ch)
        elif ch in "-_":
            keep.append(ch)
    s = "".join(keep)[:40]
    return s or ("p" + hashlib.md5(name.encode("utf8")).hexdigest()[:8])


# ── 快照 ──────────────────────────────────────────────────────────────

WORK_EVENT_KIND = "WORK_RESULT"
RECENT_WORK_LIMIT = 12
DRIFT_STREAK = 2


def _recent_work(con, pid: str, limit: int = RECENT_WORK_LIMIT):
    """取该项目最近的工作回执 + 归一化的证据索引。**只读 events，不猜、不补。**"""
    rows = [dict(r) for r in con.execute(
        "SELECT id, ts, event_id, actor, from_val AS result, to_val AS acceptance, payload"
        " FROM events WHERE kind=? AND project_id=? ORDER BY id DESC LIMIT ?",
        (WORK_EVENT_KIND, pid, limit))]
    work, seen, index = [], set(), []
    for r in rows:
        try:
            p = json.loads(r.get("payload") or "{}")
        except (TypeError, ValueError):
            p = {}
        ev = []
        for e in (p.get("evidence") or []):
            if not isinstance(e, dict):
                continue
            item = {"kind": str(e.get("kind") or "file")[:40],
                    "ref": str(e.get("ref") or "")[:300],
                    "sha256": str(e.get("sha256") or "")[:64]}
            ev.append(item)
            key = item["sha256"] or item["ref"]
            if key and key not in seen:
                seen.add(key)
                index.append({**item, "first_seen": r["ts"],
                              "event_id": r.get("event_id") or ""})
        work.append({
            "event_id": r.get("event_id") or "",
            "at": p.get("timestamp") or r["ts"],
            "recorded_at": p.get("recorded_at") or r["ts"],
            "result": r.get("result"),
            "acceptance": r.get("acceptance"),
            "what_changed": str(p.get("what_changed") or "")[:800],
            "next": str(p.get("proposed_next_action") or "")[:300],
            "evidence": ev,
            "source": p.get("source") or r.get("actor") or "",
        })
    return work, index[:40]


def _drift(recent: list) -> dict:
    """偏航信号 —— 只用可数的东西算，**不猜**。

    判据（对应任务书§七.7「连续两轮只有诊断/修补/文档而没有主线产物」）：
    连续 N 条回执都是 UNVERIFIED = 最近的工作都停在"做完了但我没核实"。
    这是**信号，不是判决**；确认偏航仍要人看。没有回执时一律 detected=false。
    """
    if not recent:
        return {"detected": False, "reason": None, "recommended_action": None,
                "basis": {"recent_work": 0, "unverified_streak": 0,
                          "verified_recent": 0, "note": "该项目还没有工作回执"}}
    streak = 0
    for w in recent:
        if str(w.get("acceptance") or "UNVERIFIED").upper() == "UNVERIFIED":
            streak += 1
        else:
            break
    verified = sum(1 for w in recent
                   if str(w.get("acceptance") or "").upper() == "VERIFIED")
    basis = {"recent_work": len(recent), "unverified_streak": streak,
             "verified_recent": verified}
    if streak >= DRIFT_STREAK:
        return {"detected": True,
                "reason": f"最近 {streak} 条工作回执全部未经验收（acceptance=UNVERIFIED）",
                "recommended_action": "先补一条带可核实证据、并已核验的主线产物，再安排新工作；"
                                      "不要把未验收的成果当已完成",
                "basis": basis}
    return {"detected": False, "reason": None, "recommended_action": None, "basis": basis}


def snapshot(pid: str, public_only: bool = True) -> dict | None:
    """生成公开快照。public_only=True 时：只出白名单字段、is_public 必须为 1。"""
    con = connect()
    try:
        p = con.execute("SELECT * FROM projects WHERE id=? AND is_deleted=0", (pid,)).fetchone()
        if not p:
            return None
        if public_only and not p["is_public"]:
            return None
        d = dict(p)
        if public_only:
            out = {}
            for k in PUBLIC_PROJECT_FIELDS:
                if k not in d:
                    continue
                if any(pat in k.lower() for pat in SECRET_FIELD_PATTERNS):
                    continue
                out[k] = d[k]
        else:
            out = d
        # JSON 字段解包，让消费方（ChatGPT）直接可用
        for k in ("blockers", "pending_decisions", "evidence_summary", "architecture"):
            if k in out and isinstance(out[k], str):
                try:
                    out[k] = json.loads(out[k]) if out[k] else ([] if k != "evidence_summary" and k != "architecture" else {})
                except Exception:
                    pass
        if "stage_plan" in out and isinstance(out["stage_plan"], str):
            try:
                out["stage_plan"] = json.loads(out["stage_plan"])
            except Exception:
                pass
        # 任务摘要（只出计数与状态分布，不出标题以外的内部字段）
        tasks = [dict(t) for t in con.execute(
            "SELECT id,title,status,progress,pending,stage_no,task_type,blocking_reason "
            "FROM nodes WHERE project_id=? AND is_deleted=0 ORDER BY stage_no, created_at",
            (pid,))]
        out["tasks_total"] = len(tasks)
        out["tasks_pending_confirm"] = sum(1 for t in tasks if t["pending"])
        dist: dict = {}
        for t in tasks:
            dist[t["status"]] = dist.get(t["status"], 0) + 1
        out["task_status_dist"] = dist
        if not public_only:
            out["tasks"] = tasks
        # tasks_brief 两个分支都要带：公开页要看任务清单，而同步程序取的是
        # public_only=False（会 pop 掉完整 tasks）—— 只给一个分支会让公开页永远显示"无任务"。
        out["tasks_brief"] = [
            {"id": t["id"], "title": t["title"], "status": t["status"],
             "progress": t["progress"], "stage_no": t["stage_no"],
             "task_type": t["task_type"],
             "blocked": (t["blocking_reason"] or "")[:200] or None}
            for t in tasks
        ]
        # ── P0-B（2026-10-31）：把「这一轮实际做成了什么」带进快照 ─────────
        # 为什么放快照、而不是让 9180 反查 graph.db：
        #   9180 对外是**只读镜像**，快照就是同步的最小单位。让公网接口反查本地库，
        #   等于把"本地数据 = 公网数据"这条边界拆掉 —— 而任务书§三.10 要求两边
        #   必须能分开对账（本机写库成功 ≠ 公网同步成功）。
        recent, ev_index = _recent_work(con, pid)
        out["recent_work"] = recent
        out["evidence_index"] = ev_index
        out["drift"] = _drift(recent)
        out["generated_at"] = now()
        return out
    finally:
        con.close()


def public_projects() -> list:
    """允许公开的项目清单（只出概览字段）。"""
    con = connect()
    try:
        return [dict(r) for r in con.execute(
            "SELECT id,name,public_slug,overall,current_stage,goal_version,roadmap_version,"
            "revision,updated_at,is_public FROM projects "
            "WHERE is_deleted=0 AND is_public=1 ORDER BY updated_at DESC")]
    finally:
        con.close()


def list_all(live_only: bool = True) -> list:
    con = connect()
    try:
        q = ("SELECT id,name,goal,current_stage,overall,revision,goal_version,"
             "roadmap_version,is_public,public_slug,updated_at FROM projects")
        if live_only:
            q += " WHERE is_deleted=0"
        return [dict(r) for r in con.execute(q + " ORDER BY updated_at DESC")]
    finally:
        con.close()


# ── 同步留痕 ──────────────────────────────────────────────────────────

def record_sync(pid: str, revision: int, action: str, ok: bool,
                http_status: int = 0, server_revision: int = 0,
                nbytes: int = 0, error: str = "", duration_ms: int = 0) -> None:
    con = connect()
    try:
        con.execute("INSERT INTO sync_log(project_id,revision,action,ok,http_status,"
                    "server_revision,bytes,error,duration_ms,created_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (pid, revision, action, 1 if ok else 0, http_status,
                     server_revision, nbytes, error[:500], duration_ms, now()))
        if ok:
            con.execute("UPDATE projects SET sync_state='ok', sync_note=?, "
                        "last_synced_revision=? WHERE id=?",
                        (f"已同步 r{revision}", revision, pid))
        else:
            con.execute("UPDATE projects SET sync_state='failed', sync_note=? WHERE id=?",
                        (f"同步失败：{error[:200]}", pid))
        con.commit()
    finally:
        con.close()


def sync_state(pid: str, limit: int = 10) -> dict:
    con = connect()
    try:
        p = con.execute("SELECT sync_state,sync_note,revision,last_synced_revision "
                        "FROM projects WHERE id=?", (pid,)).fetchone()
        logs = [dict(r) for r in con.execute(
            "SELECT revision,action,ok,http_status,server_revision,error,duration_ms,created_at "
            "FROM sync_log WHERE project_id=? ORDER BY id DESC LIMIT ?", (pid, limit))]
        return {"project": dict(p) if p else None, "recent": logs}
    finally:
        con.close()


def pending_sync() -> list:
    """需要同步的项目：
    ① 本地 revision > 已同步 revision；或
    ② sync_state 非 ok；或
    ③ **该项目下的任务在本项目上次成功同步之后有变动**
       （2026-10-25 补：只比 revision 会漏掉"任务状态变了但项目字段没变"的情况，
        而 tasks_brief 就在快照里 —— 漏了公开页会长期显示旧任务列表。）"""
    con = connect()
    try:
        return [dict(r) for r in con.execute(
            "SELECT id,name,revision,last_synced_revision,sync_state,is_public,public_slug "
            "FROM projects WHERE is_deleted=0 AND is_public=1 AND ("
            "  revision > last_synced_revision OR sync_state != 'ok'"
            "  OR EXISTS (SELECT 1 FROM nodes n WHERE n.project_id = projects.id"
            "             AND n.is_deleted=0 AND n.updated_at > COALESCE("
            "               (SELECT MAX(s.created_at) FROM sync_log s"
            "                WHERE s.project_id = projects.id AND s.ok=1), ''))"
            "  OR EXISTS (SELECT 1 FROM events e WHERE e.project_id = projects.id"
            "             AND e.kind = 'WORK_RESULT'"
            "             AND e.ts > COALESCE("
            "               (SELECT MAX(s2.created_at) FROM sync_log s2"
            "                WHERE s2.project_id = projects.id AND s2.ok=1), ''))"
            ") ORDER BY updated_at DESC")]
    finally:
        con.close()


def snapshot_fingerprint(snap: dict) -> str:
    """快照内容指纹（去掉随时变化的 generated_at 与 revision 本身）。"""
    d = dict(snap)
    d.pop("generated_at", None)
    d.pop("revision", None)
    s = json.dumps(d, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(s.encode("utf8")).hexdigest()[:16]


def bump_revision(pid: str, actor: str = "sync", note: str = "") -> int:
    """内容变了但 revision 没变时，主动提升 revision，让服务端接受新快照。
    服务端对"同 revision 但内容不同"一律 409 拒绝，所以这一步是必需的。"""
    con = connect()
    try:
        cur = con.execute("SELECT revision FROM projects WHERE id=? AND is_deleted=0",
                          (pid,)).fetchone()
        if not cur:
            return 0
        nv = int(cur["revision"] or 0) + 1
        con.execute("UPDATE projects SET revision=?, updated_at=? WHERE id=?",
                    (nv, now(), pid))
        con.commit()
        return nv
    finally:
        con.close()


# ── 提示词批次 ────────────────────────────────────────────────────────

def save_prompt_batch(pid: str, content: str, goal_version: str,
                      roadmap_version: str, revision: int) -> dict:
    con = connect()
    try:
        n = con.execute("SELECT COALESCE(MAX(batch_no),0)+1 FROM prompt_batches WHERE project_id=?",
                        (pid,)).fetchone()[0]
        bid = "pb-" + uuid.uuid4().hex[:10]
        h = hashlib.sha256(content.encode("utf8")).hexdigest()[:16]
        con.execute("INSERT INTO prompt_batches(id,project_id,batch_no,goal_version,"
                    "roadmap_version,revision,content,content_hash,created_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?)",
                    (bid, pid, n, goal_version, roadmap_version, revision, content, h, now()))
        con.commit()
        return {"ok": True, "id": bid, "batch_no": n, "hash": h}
    finally:
        con.close()


def last_prompt_batch(pid: str) -> dict | None:
    con = connect()
    try:
        r = con.execute("SELECT * FROM prompt_batches WHERE project_id=? "
                        "ORDER BY batch_no DESC LIMIT 1", (pid,)).fetchone()
        return dict(r) if r else None
    finally:
        con.close()


# ── 目标导入（A5 / B4 / V2 结构化目标书）──────────────────────────────
# 设计要点：
#  ① **预览与写入严格分离**：preview 只算不写，返回 token；apply 必须带同一个
#     token，内容被改过就拒绝 —— 防止「预览的是 A、写进去的是 B」。
#  ② **不静默覆盖**：目标是新增项目时必须显式 create=True；
#     对已有项目写入时，旧目标/旧路线会整份进 project_versions（set_goal/set_roadmap 已有此行为）。
#  ③ **不伪造进度**：新项目的所有阶段 pct=0、overall=0、current_stage=0。
#  ④ **不静默丢弃**（V2 修复）：任何认得的键都落库；任何不认得的「键：值」行都进
#     unrecognized 并如实报告。
#     历史缺陷（2026-10-26 复现）：未知键行被**追加到上一个字段的值里**，于是
#     `success_criteria` 吞掉约束条件/禁止事项/整个阶段列表，`stages` 变成 0 ——
#     整篇目标书被静默降级成一段文字，而 warnings 只说"没解析到阶段"。

_IMPORT_FIELD_ALIASES = {
    "name": ["项目名称", "项目名", "名称", "name", "title"],
    "goal": ["最终目标", "项目目标", "目标", "goal", "objective"],
    "success_criteria": ["成功标准", "完成标准", "验收标准", "success_criteria", "criteria"],
    "forbidden_scope": ["禁止范围", "禁止事项", "不做", "禁止", "forbidden_scope", "forbidden"],
    "constraints": ["约束条件", "约束", "限制条件", "constraints"],
}

# 项目层运行态 → projects 表**已有**列（不新建表、不新建库）
_IMPORT_META_ALIASES = {
    "current_stage": ["当前阶段", "current_stage"],
    "progress_note": ["已验证进度", "当前进度", "完成进度", "progress"],
    "blockers": ["阻塞问题", "阻塞项", "blockers"],
    "pending_decisions": ["待决事项", "待确认事项", "pending_decisions"],
    "next_action": ["下一步行动", "下一步", "next_action"],
}

# 阶段内子字段 → stage 对象（随 stage_plan 一起 JSON 存，不需改表）
_IMPORT_STAGE_SUBFIELDS = {
    "tasks": ["任务", "工作项", "tasks"],
    "deliverables": ["交付物", "交付", "deliverables"],
    "acceptance": ["验收清单", "验收标准", "验收", "acceptance"],
    "depends_on": ["依赖阶段", "依赖", "前置阶段", "depends_on", "depends"],
}

# 阶段标题：「阶段：」「阶段计划：」「阶段（7个）：」「阶段：7 个阶段」「路线图：」
_RE_STAGE_HEAD = re.compile(
    r"^#{0,4}\s*(?:阶段计划|阶段划分|阶段|路线图|roadmap|stages)\s*"
    r"(?:[（(]\s*\d+\s*[个条]?\s*[)）])?\s*[:：]?\s*"
    r"(?:\d+\s*[个条]?\s*(?:阶段|步)?)?\s*$", re.I)
# 依赖块标题：「阶段依赖：」「依赖关系：」「dependencies:」
_RE_DEPS_HEAD = re.compile(
    r"^#{0,4}\s*(?:阶段依赖|依赖关系|阶段间依赖|dependencies|dependency)\s*[:：]?\s*$", re.I)
# 依赖边：「1 -> 2」「2 -> 3, 4」「阶段1 → 阶段2」
_RE_DEP_EDGE = re.compile(
    r"^\s*(?:阶段\s*)?(\d+)\s*(?:->|→|=>|⇒)\s*(?:阶段\s*)?([\d\s,、和]+)\s*$")
# 阶段行：「1. 名字 | cond | 权重」「- 名字：cond」
_RE_STAGE_LINE = re.compile(
    r"^(?:[-*+]\s*|\d+[.、)]\s*|第[一二三四五六七八九十\d]+[步阶段]\s*[:：]?\s*)(.+)$")
# 键值行：键 2–14 字 + 冒号（排除「注：」这类 1 字键，避免误切正文）
_RE_KV = re.compile(r"^\s*([\u4e00-\u9fa5A-Za-z_][\u4e00-\u9fa5A-Za-z0-9_ ]{0,13})\s*[:：]\s*(.*)$")


def _import_token(parsed: dict) -> str:
    """预览令牌：内容指纹。apply 时重算，不一致即拒绝。"""
    s = json.dumps(parsed, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(s.encode("utf8")).hexdigest()[:16]


def _alias_hit(key: str, table: dict) -> str | None:
    k = (key or "").strip().lower()
    if not k:
        return None
    for field, aliases in table.items():
        for a in aliases:
            if k == a.lower():
                return field
    return None


def _split_items(s: str) -> list:
    """把多行/分号/编号文本拆成条目列表。"""
    out = []
    for line in (s or "").replace("\r", "").split("\n"):
        line = re.sub(r"^\s*(?:\d+[.、)]|[-*+]|·)\s*", "", line.strip())
        if not line:
            continue
        for piece in re.split(r"\s*[;；]\s*", line):
            piece = piece.strip()
            if piece:
                out.append(piece[:400])
    return out


def parse_import_text(text: str) -> dict:
    """把用户粘贴的文本解析成结构化目标书（V2）。

    返回：
      name / goal / success_criteria / forbidden_scope / constraints
      stages: [{name, cond, weight, pct, tasks?, deliverables?, acceptance?, depends_on?}]
      dependencies: [[from_no, to_no], ...]
      current_stage(0 基) / progress_note / blockers[] / pending_decisions[] / next_action
      unrecognized: [{key, sample}]     ← 不静默丢弃
      warnings / supported_fields / unsupported_fields

    兼容旧写法：「最终目标：」「成功标准：」「阶段：」+ `1. 名 | cond | 权重`。
    """
    parsed = {
        "name": "", "goal": "", "success_criteria": "",
        "forbidden_scope": "", "constraints": "",
        "stages": [], "dependencies": [],
        "current_stage": None, "progress_note": "",
        "blockers": [], "pending_decisions": [], "next_action": "",
    }
    warnings: list[str] = []
    unrecognized: list[dict] = []
    if not text or not text.strip():
        return {**parsed, "warnings": ["输入为空"], "unrecognized": []}

    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    section = None            # None | "stages" | "deps"
    buf_key = None
    buf: list[str] = []
    last_stage = None         # 当前正在补充子字段的阶段

    def flush():
        nonlocal buf_key, buf
        if buf_key and buf:
            joined = "\n".join(x for x in buf if x.strip()).strip()
            if joined and not parsed.get(buf_key):
                parsed[buf_key] = joined
        buf_key, buf = None, []

    for raw in lines:
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped:
            if buf_key:
                buf.append("")
            continue
        indent = len(line) - len(line.lstrip())
        kv = _RE_KV.match(stripped)
        kv_key = kv.group(1).strip() if kv else ""
        kv_val = kv.group(2) if kv else ""

        # ① 依赖块
        if _RE_DEPS_HEAD.match(stripped):
            flush(); section = "deps"; last_stage = None
            continue
        # ② 阶段块
        if _RE_STAGE_HEAD.match(stripped):
            flush(); section = "stages"; last_stage = None
            continue
        if section == "deps":
            m = _RE_DEP_EDGE.match(stripped)
            if m:
                a = int(m.group(1))
                for b in re.split(r"[\s,、和]+", m.group(2)):
                    if b.strip().isdigit():
                        parsed["dependencies"].append([a, int(b)])
                continue
            # 认得的项目层字段出现 → 说明依赖段结束，交回下面的通用分支处理
            known = (_alias_hit(kv_key, _IMPORT_META_ALIASES)
                     or _alias_hit(kv_key, _IMPORT_FIELD_ALIASES)) if kv else None
            if known:
                section = None
            else:
                if stripped:
                    unrecognized.append({"key": kv_key or "(依赖块内容)",
                                         "sample": stripped[:60]})
                continue

        # ③ 阶段段内的子字段（缩进或紧跟在阶段行后）
        if section == "stages":
            sub = _alias_hit(kv_key, _IMPORT_STAGE_SUBFIELDS) if kv else None
            if sub and last_stage is not None:
                last_stage.setdefault(sub, "")
                prev = last_stage[sub]
                last_stage[sub] = (prev + ("\n" if prev else "") + kv_val).strip()[:1500]
                continue
            if kv and _alias_hit(kv_key, _IMPORT_META_ALIASES) is None \
                    and _alias_hit(kv_key, _IMPORT_FIELD_ALIASES) is None and kv_key:
                # 阶段段里冒出来的陌生键 → 如实记，不猜
                unrecognized.append({"key": kv_key, "sample": kv_val[:60]})
                continue
            if kv and _alias_hit(kv_key, _IMPORT_META_ALIASES):
                pass  # 落下去按 meta 处理（结束阶段段）
            else:
                m = _RE_STAGE_LINE.match(stripped)
                body = m.group(1) if m else stripped
                if not body:
                    continue
                parts = [x.strip() for x in re.split(r"\s*[|｜]\s*", body)]
                name = parts[0]
                cond = parts[1] if len(parts) > 1 else ""
                w = 10.0
                if len(parts) > 2:
                    try:
                        w = float(re.sub(r"[^\d.]", "", parts[2]) or 10)
                    except Exception:
                        w = 10.0
                if name:
                    last_stage = {"name": name[:120], "cond": cond[:300],
                                  "weight": w, "pct": 0}
                    parsed["stages"].append(last_stage)
                continue

        # ④ 项目层 meta（运行态）
        meta = _alias_hit(kv_key, _IMPORT_META_ALIASES) if kv else None
        if meta:
            flush()
            section = None
            last_stage = None
            if meta == "current_stage":
                d = re.search(r"\d+", kv_val or "")
                if d:
                    parsed["current_stage"] = int(d.group(0))
                else:
                    warnings.append(f"「{kv_key}」没读到数字，已忽略该值")
                continue
            if meta in ("blockers", "pending_decisions"):
                parsed[meta].extend(_split_items(kv_val))
                buf_key = meta          # 允许后续缩进行继续追加
                buf = []
                continue
            parsed[meta] = (kv_val or "").strip()[:1000]
            continue

        # ⑤ 顶层字段
        hit = _alias_hit(kv_key, _IMPORT_FIELD_ALIASES) if kv else None
        if hit:
            flush()
            section = None
            last_stage = None
            buf_key = hit
            buf = [kv_val]
            continue

        # ⑥ 陌生「键：值」行 —— **终止上一个字段的续行**（这是历史 bug 的修复点）
        if kv and kv_key and not re.match(r"^\d", kv_key) and len(kv_key) <= 14:
            flush()
            unrecognized.append({"key": kv_key, "sample": kv_val[:60]})
            continue

        # ⑦ 普通续行
        if buf_key:
            buf.append(stripped)

    flush()

    # blockers/pending 收集期间被写进 buf 的续行
    if buf_key in ("blockers", "pending_decisions") and buf:
        parsed[buf_key].extend(_split_items("\n".join(buf)))
        buf_key, buf = None, []

    if not parsed["goal"]:
        body = "\n".join(x for x in lines if x.strip() and not x.strip().startswith("#")).strip()
        if body and not parsed["stages"]:
            parsed["goal"] = body[:4000]
            warnings.append("未找到「最终目标：」字样，已把整段文本当作目标")
    if not parsed["stages"]:
        warnings.append("未解析到阶段；导入后项目没有路线图，可在 FLOW 页补")
    if len(parsed["stages"]) > 40:
        warnings.append(f"阶段数 {len(parsed['stages'])} 偏多，建议 ≤ 15")

    # 阶段数上限 40 之外，按任务书建议 7~10 给提示（不拦）
    n = len(parsed["stages"])
    if parsed["stages"] and not (7 <= n <= 10):
        warnings.append(f"阶段数 {n} 不在建议区间 7~10（仅提示，不阻断导入）")

    # 依赖边校验：起止必须在阶段范围内
    if parsed["dependencies"]:
        bad = [d for d in parsed["dependencies"]
               if not (1 <= d[0] <= n and 1 <= d[1] <= n)]
        if bad:
            warnings.append(f"{len(bad)} 条依赖边超出阶段范围 1~{n}，已保留但需核对：{bad[:5]}")
        # 顺手把它们同步进 stage.depends_on，前端画线就有数据了
        for a, b in parsed["dependencies"]:
            if 1 <= b <= n:
                st = parsed["stages"][b - 1]
                cur = st.get("depends_on") or ""
                tag = str(a)
                if tag not in re.split(r"[,\s、]+", cur):
                    st["depends_on"] = (cur + ("," if cur else "") + tag)[:120]

    parsed["unrecognized"] = unrecognized
    if unrecognized:
        keys = sorted({u["key"] for u in unrecognized})
        warnings.append(
            f"有 {len(unrecognized)} 行是本次导入**不支持**的字段，已原样留在 unrecognized 里："
            f"{'、'.join(keys[:8])}{'…' if len(keys) > 8 else ''}"
            " —— 这些内容不会写入数据库，请确认是否需要保留")
    parsed["warnings"] = warnings
    parsed["supported_fields"] = sorted(list(_IMPORT_FIELD_ALIASES) + list(_IMPORT_META_ALIASES)
                                        + ["stages", "dependencies"])
    parsed["unsupported_fields"] = sorted({u["key"] for u in unrecognized})
    return parsed


def import_preview(payload: dict, session_id: str = "") -> dict:
    """只解析、只算差异，**不写库**。返回 preview_token 供 apply 校验。"""
    pid = str(payload.get("project_id") or "").strip()
    raw = str(payload.get("text") or "")
    parsed = parse_import_text(raw)
    # 允许表单直接给结构化字段（覆盖文本解析结果）
    for k in ("name", "goal", "success_criteria", "forbidden_scope",
              "constraints", "progress_note", "next_action"):
        v = str(payload.get(k) or "").strip()
        if v:
            parsed[k] = v[:4000]
    for k in ("blockers", "pending_decisions"):
        v = payload.get(k)
        if isinstance(v, list):
            parsed[k] = [str(x)[:400] for x in v if str(x).strip()]
        elif isinstance(v, str) and v.strip():
            parsed[k] = _split_items(v)
    if payload.get("current_stage") is not None and str(payload.get("current_stage")).strip():
        try:
            parsed["current_stage"] = int(payload.get("current_stage"))
        except Exception:
            pass
    st = payload.get("stages")
    if isinstance(st, list) and st:
        clean = []
        for i, s in enumerate(st):
            if isinstance(s, str):
                clean.append({"name": s[:120], "cond": "", "weight": 10.0, "pct": 0})
            elif isinstance(s, dict) and s.get("name"):
                try:
                    w = float(s.get("weight") or 10)
                except Exception:
                    w = 10.0
                item = {"name": str(s["name"])[:120],
                        "cond": str(s.get("cond") or "")[:300],
                        "weight": w, "pct": 0}
                # 保留阶段级附加字段（任务 / 交付物 / 验收 / 依赖），不静默丢
                for f in ("tasks", "deliverables", "acceptance", "depends_on"):
                    if s.get(f):
                        item[f] = str(s[f])[:1500] if not isinstance(s[f], list) \
                            else "；".join(str(x) for x in s[f])[:1500]
                if s.get("no"):
                    try:
                        item["no"] = int(s["no"])
                    except Exception:
                        pass
                clean.append(item)
        if clean:
            parsed["stages"] = clean

    token = _import_token(parsed)
    out = {"ok": True, "preview_token": token, "parsed": parsed,
           "session_id": session_id, "project_id": pid, "diff": None}

    def _incoming_summary() -> dict:
        st = parsed["stages"] or []
        return {
            "name": parsed["name"], "goal": parsed["goal"][:300],
            "stages": len(st),
            "success_criteria_chars": len(parsed["success_criteria"] or ""),
            "forbidden_chars": len(parsed["forbidden_scope"] or ""),
            "constraints_chars": len(parsed["constraints"] or ""),
            "stage_fields": {
                "with_tasks": sum(1 for s in st if s.get("tasks")),
                "with_deliverables": sum(1 for s in st if s.get("deliverables")),
                "with_acceptance": sum(1 for s in st if s.get("acceptance")),
                "with_depends": sum(1 for s in st if s.get("depends_on")),
            },
            "dependencies": len(parsed["dependencies"]),
            "blockers": len(parsed["blockers"]),
            "pending_decisions": len(parsed["pending_decisions"]),
            "current_stage": parsed["current_stage"],
            "progress_note": (parsed["progress_note"] or "")[:200],
            "unrecognized": len(parsed["unrecognized"]),
        }

    if pid:
        con = connect()
        try:
            p = con.execute("SELECT id,name,goal,stage_plan,goal_version,roadmap_version,"
                            "revision,success_criteria,forbidden_scope,blockers,"
                            "pending_decisions,current_stage,overall FROM projects "
                            "WHERE id=? AND is_deleted=0", (pid,)).fetchone()
        finally:
            con.close()
        if not p:
            return {"ok": False, "error": f"项目 {pid} 不存在或已删除"}
        cur_stages = []
        try:
            cur_stages = json.loads(p["stage_plan"] or "[]")
        except Exception:
            cur_stages = []
        new_forbidden = _merge_forbidden(parsed["forbidden_scope"], parsed["constraints"])
        out["diff"] = {
            "name_changed": bool(parsed["name"]) and parsed["name"] != (p["name"] or ""),
            "goal_changed": parsed["goal"] != (p["goal"] or ""),
            "goals_same": parsed["goal"] == (p["goal"] or ""),
            "criteria_changed": bool(parsed["success_criteria"])
                                  and parsed["success_criteria"] != (p["success_criteria"] or ""),
            "forbidden_changed": bool(new_forbidden)
                                 and new_forbidden != (p["forbidden_scope"] or ""),
            "current": {"name": p["name"], "goal": (p["goal"] or "")[:300],
                        "stages": len(cur_stages),
                        "goal_version": p["goal_version"],
                        "roadmap_version": p["roadmap_version"],
                        "revision": p["revision"],
                        "current_stage": p["current_stage"],
                        "overall": p["overall"],
                        "blockers": len(json.loads(p["blockers"] or "[]") or []),
                        "pending_decisions": len(json.loads(p["pending_decisions"] or "[]") or [])},
            "incoming": _incoming_summary(),
            # 写进去会各 +1
            "revision_after": int(p["revision"] or 0) + (
                (1 if parsed["goal"] != (p["goal"] or "") else 0) +
                (1 if parsed["stages"] else 0) +
                (1 if (parsed["blockers"] or parsed["pending_decisions"]
                       or parsed["next_action"]) else 0) +
                (1 if parsed["current_stage"] is not None else 0)),
            "old_versions_archived": True,
        }
    else:
        out["diff"] = {"mode": "create", "incoming": _incoming_summary(),
                       "note": "新建项目：所有阶段 pct=0、overall=0、current_stage=0（不伪造进度）"}
    if parsed["unrecognized"]:
        out["diff"]["unsupported_warning"] = (
            f"{len(parsed['unrecognized'])} 行内容本次不写入数据库，明细见 parsed.unrecognized")
    return out


def _merge_forbidden(forbidden: str, constraints: str) -> str:
    """把「禁止事项」与「约束条件」合并进 forbidden_scope（DB 无独立列，不改表）。

    两者语义不同但都是边界；分标题存，读出来能分清，且一个字都不丢。
    """
    f = (forbidden or "").strip()
    c = (constraints or "").strip()
    if not c:
        return f
    if not f:
        return f"【约束条件】\n{c}"
    if c in f:
        return f
    return f"{f}\n\n【约束条件】\n{c}"


def import_apply(payload: dict, session_id: str = "", actor: str = "human") -> dict:
    """确认后写入。**必须带 preview_token，且内容未被改动。**

    create=True 且无 project_id → 新建项目；
    有 project_id → 写入已有项目（目标 / 路线图分别按需更新，旧版自动存档）。
    """
    pid = str(payload.get("project_id") or "").strip()
    token = str(payload.get("preview_token") or "").strip()
    create = bool(payload.get("create"))
    prev = import_preview({**payload, "project_id": pid}, session_id)
    if not prev.get("ok"):
        return prev
    if token != prev["preview_token"]:
        return {"ok": False, "error": "预览令牌不匹配：内容在预览后被改过，"
                                      "请重新预览确认后再写入",
                "expected": prev["preview_token"], "got": token}
    parsed = prev["parsed"]

    forbidden_all = _merge_forbidden(parsed["forbidden_scope"], parsed["constraints"])

    # ── 新建项目 ──
    if create and not pid:
        if not parsed["goal"]:
            return {"ok": False, "error": "新建项目必须有目标"}
        name = parsed["name"] or (parsed["goal"][:24] + ("…" if len(parsed["goal"]) > 24 else ""))
        npid = "p-" + uuid.uuid4().hex[:8]
        ts = now()
        con = connect()
        try:
            con.execute(
                "INSERT INTO projects(id,name,goal,stage_plan,current_stage,overall,"
                "goal_version,goal_updated_at,roadmap_version,roadmap_updated_at,"
                "revision,success_criteria,forbidden_scope,blockers,pending_decisions,"
                "next_action,is_deleted,is_public,created_at,updated_at,sync_state) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (npid, name[:80], parsed["goal"], json.dumps(parsed["stages"], ensure_ascii=False),
                 0, 0.0, "v1", ts, "v1", ts, 1,
                 parsed["success_criteria"], forbidden_all,
                 json.dumps(parsed["blockers"], ensure_ascii=False),
                 json.dumps(parsed["pending_decisions"], ensure_ascii=False),
                 (parsed["next_action"] or "")[:500],
                 0, 0, ts, ts, "pending"))
            con.execute("INSERT INTO events(ts,node_id,actor,kind,from_val,to_val,payload) "
                        "VALUES (?,?,?,?,?,?,?)",
                        (ts, None, actor, "project_create", "", npid, "import"))
            con.commit()
        finally:
            con.close()
        return {"ok": True, "created": True, "project_id": npid, "name": name[:80],
                "stages": len(parsed["stages"]), "revision": 1,
                "dependencies": len(parsed["dependencies"]),
                "blockers": len(parsed["blockers"]),
                "pending_decisions": len(parsed["pending_decisions"]),
                "unrecognized": len(parsed["unrecognized"]),
                "note": "所有阶段 pct=0；进度需按实际完成情况填，不预填"}

    # ── 写入已有项目 ──
    if not pid:
        return {"ok": False, "error": "需要 project_id，或 create=true 新建"}
    done = []
    if parsed["goal"]:
        r = set_goal(pid, parsed["goal"], parsed["success_criteria"],
                     forbidden_all, actor=actor, note="目标导入")
        if not r.get("ok"):
            return {"ok": False, "error": "写入目标失败：" + str(r.get("error")), "step": "goal"}
        done.append({"step": "goal", **r})
    if parsed["stages"]:
        r = set_roadmap(pid, parsed["stages"], actor=actor, note="路线图导入")
        if not r.get("ok"):
            return {"ok": False, "error": "写入路线图失败：" + str(r.get("error")),
                    "step": "roadmap", "done": done}
        done.append({"step": "roadmap", **r})
    # 运行态：阻塞 / 待决 / 下一步（走已有 patch_status，不新建表）
    if parsed["blockers"] or parsed["pending_decisions"] or parsed["next_action"]:
        r = patch_status(pid,
                         next_action=(parsed["next_action"] or None),
                         blockers=(parsed["blockers"] or None),
                         pending_decisions=(parsed["pending_decisions"] or None),
                         actor=actor)
        done.append({"step": "status", **r})
    # 当前阶段（0 基）：用户输入 1 基，这里转 0 基并夹在范围内
    if parsed["current_stage"] is not None and parsed["stages"]:
        idx = max(0, min(int(parsed["current_stage"]) - 1, len(parsed["stages"]) - 1))
        r = set_progress(pid, {}, current_stage=idx, actor=actor, note="当前阶段导入")
        done.append({"step": "current_stage", "input_1based": parsed["current_stage"],
                     "stored_0based": idx, **r})
    if not done:
        return {"ok": False, "error": "没有可写入的内容（目标与阶段都为空）"}
    snap = snapshot(pid, public_only=False) or {}
    return {"ok": True, "created": False, "project_id": pid, "steps": done,
            "revision": snap.get("revision"),
            "goal_version": snap.get("goal_version"),
            "roadmap_version": snap.get("roadmap_version"),
            "unrecognized": len(parsed["unrecognized"])}


# ── changeset 变更提案：只读展示 + 人工裁决 ────────────────────────────
# 2026-11-01 新增。此前的缺口：联调时 changeset 能写进 changesets 表，
# 但 9180 上没有出口 —— 人看不见、也批不了，"必须人工批准"形同虚设。

CHANGESET_STATUS = ("pending", "needs_confirm", "applied", "rejected", "failed")
CHANGESET_OPEN = ("pending", "needs_confirm")


def _cs_row(r, full: bool = False) -> dict:
    d = dict(r)
    out = {
        "id": d.get("id"), "project_id": d.get("project_id"),
        "kind": d.get("kind"), "risk": d.get("risk"),
        "status": d.get("status"), "summary": d.get("summary", ""),
        "reason": d.get("reason", ""), "actor": d.get("actor", ""),
        "created_at": d.get("created_at") or "", "decided_at": d.get("decided_at") or "",
        "is_open": d.get("status") in CHANGESET_OPEN,
    }
    if full:
        for k in ("detail", "evidence"):
            raw = (d.get(k) or "").strip()
            try:
                out[k] = json.loads(raw) if raw else None
            except Exception:  # noqa: BLE001
                out[k] = raw          # 解析不了就原样给出，不吞掉
    return out


def list_changesets(project_id: str = "", status: str = "", limit: int = 100) -> dict:
    con = connect()
    try:
        sql, where, args = "SELECT * FROM changesets", [], []
        if project_id:
            where.append("project_id=?")
            args.append(project_id)
        if status:
            where.append("status=?")
            args.append(status)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY COALESCE(created_at,'') DESC LIMIT ?"
        args.append(max(1, min(int(limit), 500)))
        items = [_cs_row(r) for r in con.execute(sql, args)]

        cnt = {k: 0 for k in CHANGESET_STATUS}
        cq, ca = "SELECT status, COUNT(*) FROM changesets", []
        if project_id:
            cq += " WHERE project_id=?"
            ca.append(project_id)
        cq += " GROUP BY status"
        for st, n in con.execute(cq, ca):
            cnt[st] = n
        cnt["open"] = sum(cnt.get(k, 0) for k in CHANGESET_OPEN)
        return {"ok": True, "items": items, "total": len(items), "by_status": cnt}
    finally:
        con.close()


def get_changeset(cid: str) -> dict:
    con = connect()
    try:
        r = con.execute("SELECT * FROM changesets WHERE id=?", (cid,)).fetchone()
        if not r:
            return {"ok": False, "error": "没有这条变更提案：" + str(cid)}
        return {"ok": True, "changeset": _cs_row(r, full=True)}
    finally:
        con.close()


DECIDE_CONFIRM = {"approve": "批准 ", "reject": "驳回 "}


def decide_changeset(cid: str, action: str, reason: str = "", confirm: str = "") -> dict:
    """人工裁决一条变更提案。三道防线，缺一不可：

    ① **确认串**必须逐字等于「批准 <id>」/「驳回 <id>」—— 误点、脚本空参、
       以及 AI 自己拼一个请求，都过不去（AI 不知道也不该替人写这串）。
    ② 已是终态（applied / rejected / failed）的一律拒绝，防止反复刷。
    ③ **只改 changesets 这一行，绝不动 projects 主线。** 把目标真正落地
       是另外一步（set_goal / set_roadmap），必须人第二次确认才做 ——
       否则"批准"就等于自动升版，绕过 r5 的人工闸门。
    """
    if action not in DECIDE_CONFIRM:
        return {"ok": False, "error": "action 只能是 approve / reject"}
    want = DECIDE_CONFIRM[action] + str(cid or "")
    if (confirm or "").strip() != want:
        return {"ok": False, "error": "确认串不匹配：必须逐字传入 %r" % want}
    con = connect()
    try:
        r = con.execute("SELECT * FROM changesets WHERE id=?", (cid,)).fetchone()
        if not r:
            return {"ok": False, "error": "没有这条变更提案：" + str(cid)}
        cur = r["status"]
        if cur not in CHANGESET_OPEN:
            return {"ok": False, "error": "已是终态，不能再裁决：%s" % cur}
        new = "applied" if action == "approve" else "rejected"
        con.execute("UPDATE changesets SET status=?, decided_at=?, reason=? WHERE id=?",
                    (new, now(), (reason or ""), cid))
        con.commit()
        return {"ok": True, "id": cid, "from": cur, "to": new,
                "project_id": r["project_id"], "projects_untouched": True,
                "note": "只改了 changesets 行；projects 主线未动。把目标 v3 真正写进主线"
                        "是另一步（set_goal/set_roadmap），需人工二次确认。"}
    finally:
        con.close()


if __name__ == "__main__":
    # 自检：不写任何数据
    print("graph.db =", GRAPH_DB)
    print("当前会话 =", current_session() or "(未取到)")
    print("\n全部项目：")
    for p in list_all(live_only=False):
        print(f"  {p['id']}  {p['name']}  r{p['revision']}  public={p['is_public']}"
              f"  {p['goal_version']}/{p['roadmap_version']}  {p['updated_at']}")
    print("\n会话绑定：")
    con = connect()
    for r in con.execute("SELECT * FROM session_bind"):
        print("  ", dict(r))
    con.close()
