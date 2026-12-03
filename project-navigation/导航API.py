# -*- coding: utf-8 -*-
"""导航API.py —— 供 DSH 插件（host 半）与本地命令行使用的导航接口

它不是独立服务：由 服务器.py 在收到 /api/nav/* 时调用 handle()。
这样只有一个进程、一个端口、一处保活。

安全前提（由 服务器.py 统一把关，本模块不再重复）：
  · 仅回环来源且非隧道回源；
  · 只读为主，写操作仅限「会话绑定」这一类不破坏任务数据的动作。

路由：
  GET  /api/nav/session?sid=xxx   会话 → 绑定的项目 + 未绑定时给候选
  POST /api/nav/bind              {sid, project_id, batch} 人工绑定一次
  POST /api/nav/unbind            {sid}
  GET  /api/nav/projects          本地全量项目视图（含未公开）
  GET  /api/nav/project?id=xxx    单项目导航视图（目标/路线/架构/同步/提示词）
  GET  /api/nav/prompt?id=xxx     下一批执行提示词（按当前版本生成，可追溯）
  GET  /api/nav/sync-state?id=xx  同步状态与最近日志
  GET  /api/nav/overview          本机总览（项目数、公开数、待同步、失败队列）
  GET  /api/nav/docs?id=xxx       项目资料索引（插件「资料」页签数据源）
  GET  /api/nav/doc-text?doc_id=  单份资料正文（图片/二进制会如实说「无正文」）
  GET  /api/nav/guard?id=xxx      主线保护器评估卡（暂缓池数据源）
  POST /api/nav/guard/approve     {node_id, note} 人工放行（真写库 + 记事件）
"""
from __future__ import annotations

import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import 导航库 as NL  # noqa: E402
import 资料库 as DOCLIB  # noqa: E402  项目资料库（只读索引用）
import 导航日志 as LOGB  # noqa: E402  操作日志（B1–B3）
TEXT_LIMIT = 200 * 1024        # 单次正文回传上限 200KB（再大就让前端用 download）


def _log(action: str, result: str = "ok", **kw) -> dict:
    """写一条操作日志。**失败也要如实返回**，由调用方带在响应里上报（B8）。

    这里刻意不抛异常：日志坏掉不应把主流程打挂，但必须让调用方知道日志没落盘。
    """
    try:
        return LOGB.log(action, result, **kw)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"日志写入异常：{type(e).__name__}: {e}"}



def _one(query: dict, key: str, default: str = "") -> str:
    """query 里的值可能是 list 也可能是 str，统一取首个字符串。"""
    v = query.get(key)
    if isinstance(v, list):
        v = v[0] if v else ""
    return str(v or default)


def _now_ms() -> int:
    """毫秒时间戳，用于 duration_ms。"""
    return int(time.time() * 1000)


# 会话→上次已知项目。只用于「绑定结果变化时才记日志」，不是缓存，不参与任何决策。
_SESS_LAST: dict[str, str] = {}


def _prompt_text(project: dict, snap: dict) -> str:
    """按当前目标/路线图/修订号生成「下一批执行提示词」。
    原则（任务书§10）：只安排下一批、延续原目标、约束范围、要求记录真实结果。"""
    stages = snap.get("stage_plan") or []
    cur = int(snap.get("current_stage") or 0)
    st = stages[cur] if cur < len(stages) else {}
    nxt = snap.get("next_action") or "（尚未指定，请从当前阶段未完成项中确定）"
    blockers = snap.get("blockers") or []
    pending = snap.get("pending_decisions") or []
    ev = snap.get("evidence_summary") or {}

    def bullets(v, empty="无"):
        if not v:
            return f"- {empty}"
        if isinstance(v, dict):
            return "\n".join(f"- {k}：{val}" for k, val in v.items()) or f"- {empty}"
        if isinstance(v, list):
            return "\n".join(f"- {x}" for x in v) or f"- {empty}"
        return f"- {v}"

    lines = [
        f"# 下一批执行指令 · {snap.get('name','')}",
        "",
        f"项目 ID：`{snap.get('id','')}`　工作批次：待定（由本轮执行者填写）",
        f"目标版本：`{snap.get('goal_version','')}`　路线图版本：`{snap.get('roadmap_version','')}`"
        f"　状态修订号：`r{snap.get('revision','')}`",
        "",
        "## 一、最终目标（不得重新定义）",
        snap.get("goal", ""),
        "",
        f"## 二、当前位置",
        f"第 {cur + 1}/{len(stages)} 阶段 · {st.get('name','')}（当前 {float(st.get('pct') or 0):.0f}%）",
        f"整体完成度：{float(snap.get('overall') or 0):.1f}%",
        f"本阶段完成条件：{st.get('cond','（未设置）')}",
        "",
        "## 三、本批应当完成的工作",
        nxt,
        "",
        "## 四、当前阻塞",
        bullets(blockers, "无已知阻塞"),
        "",
        "## 五、等待人工拍板的事项（不要自行决定）",
        bullets(pending, "无"),
        "",
        "## 六、已有验证证据（未验证 ≠ 通过）",
        bullets(ev, "尚无硬证据 —— 本批必须产出可核验的证据（命令输出/接口返回/文件存在）"),
        "",
        "## 七、执行约束",
        "1. 只做本批范围内的下一批工作，不扩展到其它阶段；",
        "2. 普通问题自行排查并集中记录，只有真实阻塞或重大决策才请人工介入；",
        "3. 完成后必须记录真实结果（命令、输出、文件）并更新任务状态；",
        "4. AI 提出的新任务一律 pending=1，不自动转正；",
        "5. 修改前先备份，数据库只做增量迁移，不删既有列与行；",
        "6. 报「完成」必须附当轮真实产物，未验证项要明说未验证。",
        "",
        "## 八、明确不做",
        snap.get("forbidden_scope", ""),
        "",
        f"（本指令由 导航API 依据 r{snap.get('revision','')} 生成，"
        f"目标 {snap.get('goal_version','')} / 路线图 {snap.get('roadmap_version','')}；"
        "生成的批次会写入 prompt_batches 以便追溯）",
    ]
    return "\n".join(lines)


# ── 项目交接提示词（P1：INIT / CONTINUE 两模式）────────────────────────────
# 设计要点（任务令 §3.2 / §3.3）：
#   · 插件不猜意图 —— 模式由主人在面板上点选，写进 [DSH_PROJECT_HANDOFF] 标记块；
#   · 没有标记时，本地 AI 必须停下来问主人，不许自行猜测初始化或项目归属；
#   · INIT 只产出规程，不替 DSH 建项目（建项目仍走 项目管理.py，单一真源）；
#   · CONTINUE 直接复用 _prompt_text，与老链路一字不差 —— 向后兼容。

HANDOFF_BEGIN = "[DSH_PROJECT_HANDOFF]"


def _handoff_marker(mode: str, name: str = "", domain: str = "",
                    pid: str = "", goal_confirmed: bool = False) -> list:
    """项目模式标记块。字段照任务令 §3.2 原样，不发明新键。"""
    if mode == "INIT":
        return [
            HANDOFF_BEGIN,
            "PROJECT_MODE=INIT",
            "PROJECT_NAME=" + (name or "（未填写，必须由主人补齐）"),
            "PROJECT_DOMAIN=" + (domain or "（未填写）"),
            "PROJECT_ID=NEW",
            "OWNER_GOAL_CONFIRMED=" + ("true" if goal_confirmed else "false"),
        ]
    return [
        HANDOFF_BEGIN,
        "PROJECT_MODE=CONTINUE",
        "PROJECT_ID=" + (pid or "（未填写 —— 缺这项必须停下来问主人，不许猜）"),
    ]


def _handoff_init_body(name: str, domain: str, goal_confirmed: bool) -> list:
    """模式 A：项目初始化的执行规程（不含任何项目数据）。"""
    nm = name or "（未填写）"
    dm = domain or "（未填写）"
    confirmed = ("主人已确认最终目标 —— 可以直接冻结 v1。" if goal_confirmed
                 else "主人尚未确认最终目标 —— 只能建草案，目标标记 DRAFT，不得标为正式冻结。")
    return [
        "",
        "# 项目初始化执行指令（模式 A · PROJECT_MODE=INIT）",
        "",
        "## 零、这份提示词负责什么",
        "你收到的是一个新项目的**启动交接**。项目名称：" + nm + "；领域：" + dm + "。",
        "本对话中应当已有一份 ChatGPT 写的项目启动任务令（含最终目标、验收标准、范围、阶段、第一项任务）。",
        "你的职责是**把那份任务令变成真实项目档案和第一项实际工作**，不是重新决定主人想做什么。",
        "",
        "## 一、动手前必须先做的五件事（不许跳）",
        "1. 读本对话里的启动任务令。**读不到就停下，问主人一次**，不要凭空编目标。",
        "2. 查现有项目清单，避免重复创建：`python 任务图谱/项目管理.py list`"
        "（或 9134 `GET /api/projects`）。名称相同不等于同一项目 —— 判定不了一律问主人，**绝不自动合并**。",
        "3. 确认最终目标原文。职责分工：最终目标由主人与 ChatGPT 定；DSH 只负责落实与记录，**不改写目标**。",
        "4. 确认验收标准是否可验证。写「功能完善 / 体验良好」这类空话 → 标记为不可验证并请主人补，**不得自行判定通过**。",
        "5. 确认当前会话身份，用于之后的工作回执与绑定。",
        "",
        "## 二、建立初始结构（只建粗粒度，3–7 个阶段，不要拆出几百个任务）",
        "**A. 最终目标** —— 长期保存，不因局部 Bug 与技术改造而改变。",
        "**B. 验收标准** —— 必须可验证（能跑的命令 / 能看的产物 / 能对的数据），逐条写。",
        "**C. 项目范围** —— 明确「现在做什么」与「暂时不做什么」，后者同样写进档案。",
        "**D. 实施阶段** —— 3–7 个，每个阶段要有：名称 / 阶段目标 / 主要交付物 / 验收条件 / 关键依赖 / 当前状态。",
        "**E. 当前主线** —— 现在在第几阶段、当前最重要交付物是什么、第一项任务是什么、"
        "为什么它能推动最终目标、做完下一步是什么。",
        "**F. 支线** —— 只有存在独立交付物、明确依赖或关键路径影响时才建。"
        "普通 Bug、调查、日志、技术细节**不得自动升格为支线**。",
        "**G. 初始进度** —— 没有实际工作证据时**不得伪造百分比**："
        "未开始的阶段标 `NOT_STARTED`；已开始但无验收证据标 `ACTIVE` / `UNVERIFIED`。"
        "**建立任务图本身不得让正式完成率上升。**",
        "",
        "## 三、然后执行第一项真实任务",
        "按任务令里指定（或你在 E 中确定）的第一项任务实际动手做完：真的产出文件、真的跑通测试、"
        "真的看到结果。**「建了任务、写了文档」不算完成任何一项工作。**",
        "完成后用现有回执机制上报：`python 任务图谱/报.py --receipt <json>`，"
        "必须带 `event_id`（稳定幂等）、`what_changed`、`evidence`（文件引用 + sha256）。",
        "回执的 `acceptance` 一律先写 `UNVERIFIED` —— **未验收 ≠ 完成**。",
        "",
        "## 四、公网同步",
        "回执成功后触发一次同步，并核对 `source_revision == published_revision`。"
        "HTTP 200 不等于同步成功，**必须以修订号对账为准**。",
        "",
        "## 五、红线（违反即本次初始化无效）",
        "1. 不改最终目标、不删验收标准、不降低验收要求；",
        "2. 不把支线提升为主线，不以局部 Bug 为由扩大项目范围；",
        "3. 不把未验收成果标成正式完成；",
        "4. AI 提议一律 `pending=1`，等人在画布上确认；",
        "5. 不新建第二个数据库 / 端口 / 域名，不复用别的项目的 ID；",
        "6. 重大路线变更走既有 changeset + 人工批准，保留旧版本与修改理由。",
        "",
        "## 六、第一次回复应当包含",
        "① 项目是否新建 / 关联到哪个已有项目（附 project_id）；② 目标与验收标准已写入的确认；"
        "③ 阶段列表与当前主线；④ 第一项任务是什么、为什么；⑤ 你准备最先做的那一步。",
        "",
        "## 七、如果这份提示词没有 [DSH_PROJECT_HANDOFF] 标记",
        "那说明主人没有点插件，或者点了但没选模式。**停下来问一句「这是新项目初始化还是继续已有项目」**，"
        "**不要自行判断**，也不要凭标题相似度把工作挂到某个项目上。",
        "",
        "（本规程由 导航API 生成；本接口只读，不写任何库。项目创建仍由 项目管理.py 执行。）",
    ]


def _handoff_continue_body(pid: str) -> list:
    """模式 B：日常推进的补充约束（正文主体复用 _prompt_text）。"""
    return [
        "",
        "## 九、模式 B 补充约束（PROJECT_MODE=CONTINUE）",
        "1. 只做上面「本批应当完成的工作」范围内的活，不扩展到其它阶段；",
        "2. 本轮任务必须能推动最终验收条件 —— 推动不了就说明理由并请主人改主线，**不要自己改**；",
        "3. 完成后提交工作回执（`event_id` 稳定幂等）+ 证据，`acceptance` 不自行判通过；",
        "4. 不擅自改最终目标与路线图；确有必要 → 走 changeset + 人工批准；",
        "5. 回执后核对公网修订号，`source_revision == published_revision` 才算同步成功。",
        "",
        "（本指令由 导航API 依据项目 " + (pid or "?") + " 的当前快照生成，只读不写库。）",
    ]


def _handoff_text(mode: str, snap: dict | None = None, name: str = "",
                  domain: str = "", pid: str = "",
                  goal_confirmed: bool = False) -> str:
    """生成带明确模式标记的统一项目管理提示词。"""
    lines = _handoff_marker(mode, name=name, domain=domain, pid=pid,
                            goal_confirmed=goal_confirmed)
    if mode == "INIT":
        lines += _handoff_init_body(name, domain, goal_confirmed)
    else:
        lines += ["", _prompt_text(snap or {}, snap or {})]
        lines += _handoff_continue_body(pid)
    return "\n".join(lines)


def handle(method: str, path: str, query: dict, body: dict) -> tuple:
    """返回 (status_code, obj_or_text, content_type)"""
    try:
        if method == "GET" and path == "/api/nav/overview":
            projs = NL.list_all(live_only=True)
            return 200, {
                "ok": True,
                "projects": projs,
                "total": len(projs),
                "public": sum(1 for p in projs if p.get("is_public")),
                "pending_sync": [p["id"] for p in NL.pending_sync()],
                "current_session": NL.current_session(),
            }, "application/json; charset=utf-8"

        if method == "GET" and path == "/api/nav/projects":
            return 200, {"ok": True, "projects": NL.list_all(live_only=True)}, \
                "application/json; charset=utf-8"

        if method == "GET" and path == "/api/nav/session":
            sid = (query.get("sid") or [""])[0] if isinstance(query.get("sid"), list) \
                else (query.get("sid") or "")
            t0 = _now_ms()
            r = NL.resolve_session(sid)
            # 放宽：返回绑定项目或候选
            # 日志策略：这是前端每 tick 都调的接口，**只在绑定结果变化时记**
            # （否则每 15 秒一条，把真操作淹掉）。变化点 = 绑上了 / 解绑了 / 改绑了。
            cur = (r.get("project") or {}).get("id", "") if r.get("ok") else ""
            prev = _SESS_LAST.get(sid)
            if prev != cur:
                _SESS_LAST[sid] = cur
                if not sid:
                    _log("session.resolve", "fail", error_code="no_sid",
                         duration_ms=_now_ms() - t0,
                         detail="请求未带 sid；按设计不回落到服务进程会话")
                elif cur:
                    _log("session.resolve", "ok", session_id=sid, project_id=cur,
                         duration_ms=_now_ms() - t0, detail={"from": prev, "to": cur})
                else:
                    _log("session.resolve", "skip", session_id=sid,
                         duration_ms=_now_ms() - t0,
                         detail={"from": prev, "to": "", "reason": r.get("error", "")})
            r["logged"] = prev != cur
            return 200, r, "application/json; charset=utf-8"

        if method == "POST" and path == "/api/nav/bind":
            sid = str(body.get("sid") or "")
            pid = str(body.get("project_id") or "")
            if not sid or not pid:
                return 400, {"ok": False, "error": "缺 sid 或 project_id"}, \
                    "application/json; charset=utf-8"
            r = NL.bind_session(sid, pid, batch=str(body.get("batch") or ""),
                                bound_by=str(body.get("bound_by") or "human"),
                                note=str(body.get("note") or ""))
            _SESS_LAST[sid] = pid if r.get("ok") else _SESS_LAST.get(sid)
            _log("session.bind", "ok" if r.get("ok") else "fail",
                 session_id=sid, project_id=pid,
                 error_code="" if r.get("ok") else "bind_rejected",
                 detail={"note": body.get("note", ""), "error": r.get("error", "")})
            return (200 if r.get("ok") else 409), r, "application/json; charset=utf-8"

        if method == "POST" and path == "/api/nav/unbind":
            sid = str(body.get("sid") or "")
            if not sid:
                return 400, {"ok": False, "error": "缺 sid"}
            return 200, NL.unbind_session(sid), "application/json; charset=utf-8"

        if method == "GET" and path == "/api/nav/project":
            pid = (query.get("id") or "")
            if isinstance(pid, list):
                pid = pid[0] if pid else ""
            snap = NL.snapshot(pid, public_only=False) if pid else None
            if not snap:
                return 404, {"ok": False, "error": "项目不存在", "id": pid}, \
                    "application/json; charset=utf-8"
            out = {
                "ok": True,
                "project": snap,
                "sync": NL.sync_state(pid, 8),
                "last_prompt": NL.last_prompt_batch(pid),
                "public_url": (f"/p/{snap.get('public_slug')}"
                               if snap.get("is_public") else ""),
            }
            return 200, out, "application/json; charset=utf-8"

        if method == "GET" and path == "/api/nav/prompt":
            pid = (query.get("id") or "")
            if isinstance(pid, list):
                pid = pid[0] if pid else ""
            snap = NL.snapshot(pid, public_only=False) if pid else None
            if not snap:
                return 404, {"ok": False, "error": "项目不存在", "id": pid}, \
                    "application/json; charset=utf-8"
            text = _prompt_text(snap, snap)
            save = str((query.get("save") or "") if not isinstance(query.get("save"), list)
                       else query.get("save")[0]) in ("1", "true", "yes")
            meta = {}
            if save:
                meta = NL.save_prompt_batch(
                    pid, text, snap.get("goal_version", ""),
                    snap.get("roadmap_version", ""), int(snap.get("revision") or 0))
            return 200, {"ok": True, "project_id": pid,
                         "goal_version": snap.get("goal_version"),
                         "roadmap_version": snap.get("roadmap_version"),
                         "revision": snap.get("revision"),
                         "saved": meta, "text": text}, \
                "application/json; charset=utf-8"

        # ── 项目交接提示词（P1 新增；只读，不建项目、不写库）──────────────
        # 模式由调用方显式给出 —— 本接口不猜意图（任务令 §3.2）。
        if method == "GET" and path == "/api/nav/handoff":
            mode = (_one(query, "mode") or "").strip().upper()
            if mode not in ("INIT", "CONTINUE"):
                return 400, {"ok": False,
                             "error": "mode 必须是 INIT 或 CONTINUE —— 本接口不猜意图"}, \
                    "application/json; charset=utf-8"
            pid = _one(query, "id")
            name = _one(query, "name")
            domain = _one(query, "domain")
            confirmed = _one(query, "owner_goal_confirmed").strip().lower() in ("1", "true", "yes")
            if mode == "CONTINUE":
                if not pid:
                    return 400, {"ok": False, "error": "CONTINUE 模式必须给 id"}, \
                        "application/json; charset=utf-8"
                snap = NL.snapshot(pid, public_only=False)
                if not snap:
                    return 404, {"ok": False, "error": "项目不存在", "id": pid}, \
                        "application/json; charset=utf-8"
                return 200, {"ok": True, "mode": "CONTINUE", "project_id": pid,
                             "revision": snap.get("revision"),
                             "goal_version": snap.get("goal_version"),
                             "roadmap_version": snap.get("roadmap_version"),
                             "same_name_projects": [],
                             "text": _handoff_text("CONTINUE", snap=snap, pid=pid)}, \
                    "application/json; charset=utf-8"
            # INIT：同名项目只提示、绝不自动合并（任务令 §3.3）
            dup = []
            if name:
                try:
                    dup = [p.get("id") for p in NL.list_all(live_only=False)
                           if str(p.get("name") or "").strip() == name.strip()]
                except Exception:
                    dup = []
            return 200, {"ok": True, "mode": "INIT", "project_id": None,
                         "same_name_projects": dup,
                         "name": name, "domain": domain,
                         "owner_goal_confirmed": confirmed,
                         "text": _handoff_text("INIT", name=name, domain=domain,
                                               goal_confirmed=confirmed)}, \
                "application/json; charset=utf-8"

        if method == "GET" and path == "/api/nav/sync-state":
            pid = (query.get("id") or "")
            if isinstance(pid, list):
                pid = pid[0] if pid else ""
            if not pid:
                return 400, {"ok": False, "error": "缺 id"}, "application/json; charset=utf-8"
            return 200, {"ok": True, **NL.sync_state(pid, 10)}, \
                "application/json; charset=utf-8"

        # ── 资料（插件「资料」页签）────────────────────────────────
        # 只读；正文超 200KB 不回传（前端改走 download），图片/二进制如实标 readable=false。
        if method == "GET" and path == "/api/nav/docs":
            pid = _one(query, "id")
            if not pid:
                return 400, {"ok": False, "error": "缺 id"}, \
                    "application/json; charset=utf-8"
            # 必须先校验 id 形态：pid 会被拼进资料目录路径，非法 id 直接 400，
            # 不能让它漏到 DOCLIB 里变成路径穿越（自检实测 "../../etc" 会 500）。
            if not re.match(r"^[A-Za-z0-9_-]{1,64}$", pid):
                return 400, {"ok": False, "error": "project_id 非法"}, \
                    "application/json; charset=utf-8"
            idx = DOCLIB.load_index(pid)
            if not idx.get("documents"):
                idx = DOCLIB.rebuild_index(pid)
            docs = []
            for d in idx.get("documents", []):
                did = d.get("document_id", "")
                docs.append({**d,
                             "text_url": f"/api/public/docs/{did}/text",
                             "raw_url": f"/raw/{did}",
                             "download_url": f"/download/{did}"})
            return 200, {"ok": True, "project_id": pid, "count": len(docs),
                         "index_updated_at": idx.get("updated_at", ""),
                         "documents": docs}, "application/json; charset=utf-8"

        if method == "GET" and path == "/api/nav/doc-text":
            did = _one(query, "doc_id")
            if not re.match(r"^[0-9a-f]{16}$", did or ""):
                return 400, {"ok": False, "error": "doc_id 非法"}, \
                    "application/json; charset=utf-8"
            meta = DOCLIB.load_meta(did)
            if not meta:
                return 404, {"ok": False, "error": "文档不存在", "document_id": did}, \
                    "application/json; charset=utf-8"
            tp, ver = DOCLIB.text_path(did)
            if not tp or not os.path.exists(tp):
                # 不伪造正文：图片/PDF/压缩包就直说没有可读文本
                return 200, {"ok": True, "document_id": did, "readable": False,
                             "name": meta.get("name", ""), "kind": meta.get("kind", ""),
                             "ext": meta.get("ext", ""),
                             "note": "该资料没有可读正文（图片/二进制），请直接用原文件地址打开",
                             "raw_url": f"/raw/{did}",
                             "download_url": f"/download/{did}"}, \
                    "application/json; charset=utf-8"
            truncated = False
            with open(tp, "r", encoding="utf-8", errors="replace") as f:
                text = f.read(TEXT_LIMIT + 1)
            if len(text) > TEXT_LIMIT:
                text = text[:TEXT_LIMIT]
                truncated = True
            return 200, {"ok": True, "document_id": did, "readable": True,
                         "name": meta.get("name", ""), "kind": meta.get("kind", ""),
                         "ext": meta.get("ext", ""),
                         "version": (ver or {}).get("version"),
                         "chars": len(text), "truncated": truncated,
                         "text": text, "raw_url": f"/raw/{did}",
                         "download_url": f"/download/{did}"}, \
                "application/json; charset=utf-8"

        # ── 目标导入（A5 / B4）：预览与写入严格分离 ──────────────
        # 预览只算不写；写入必须带同一个 preview_token，内容改过就拒绝。
        # 这是任务书「导入新目标不得直接覆盖已有项目，必须先预览、确认，再保存」的落点。
        if method == "POST" and path == "/api/nav/import-preview":
            sid = str(body.get("sid") or "")
            t0 = _now_ms()
            r = NL.import_preview(body, sid)
            _p = r.get("parsed") or {}
            _log("import.preview", "ok" if r.get("ok") else "fail",
                 session_id=sid, project_id=str(body.get("project_id") or ""),
                 duration_ms=_now_ms() - t0,
                 error_code="" if r.get("ok") else "preview_failed",
                 detail={"ok": r.get("ok"), "error": r.get("error", ""),
                         "goal_len": len(str(_p.get("goal") or "")),
                         "stages": len(_p.get("stages") or []),
                         # V2：可追溯「有没有东西被丢掉」
                         "dependencies": len(_p.get("dependencies") or []),
                         "blockers": len(_p.get("blockers") or []),
                         "pending_decisions": len(_p.get("pending_decisions") or []),
                         "current_stage": _p.get("current_stage"),
                         "unrecognized": len(_p.get("unrecognized") or []),
                         "unsupported_fields": (_p.get("unsupported_fields") or [])[:10],
                         "stage_fields": {
                             "tasks": sum(1 for s in (_p.get("stages") or []) if s.get("tasks")),
                             "deliverables": sum(1 for s in (_p.get("stages") or []) if s.get("deliverables")),
                             "acceptance": sum(1 for s in (_p.get("stages") or []) if s.get("acceptance")),
                             "depends": sum(1 for s in (_p.get("stages") or []) if s.get("depends_on")),
                         }})
            return (200 if r.get("ok") else 400), r, "application/json; charset=utf-8"

        if method == "POST" and path == "/api/nav/import-apply":
            sid = str(body.get("sid") or "")
            t0 = _now_ms()
            r = NL.import_apply(body, sid, actor=str(body.get("actor") or "human"))
            pid = str(r.get("project_id") or body.get("project_id") or "")
            lg = _log("import.apply", "ok" if r.get("ok") else "fail",
                      session_id=sid, project_id=pid, duration_ms=_now_ms() - t0,
                      error_code="" if r.get("ok") else "apply_failed",
                      evidence_ref=(f"revision={r.get('revision')}" if r.get("ok") else ""),
                      detail={"created": r.get("created"), "revision": r.get("revision"),
                              "goal_version": r.get("goal_version"),
                              "roadmap_version": r.get("roadmap_version"),
                              "steps": [s.get("step") for s in (r.get("steps") or [])],
                              "error": r.get("error", "")})
            # 绑定当前会话到该项目（新建项目时必需；写入已有项目时若未绑也顺手绑上）
            if r.get("ok") and pid and sid:
                b = NL.bind_session(sid, pid, batch="import", bound_by="human",
                                    note="目标导入后绑定")
                r["bind"] = b
                _log("session.bind", "ok" if b.get("ok") else "fail",
                     session_id=sid, project_id=pid,
                     error_code="" if b.get("ok") else "bind_failed",
                     detail={"note": "目标导入后自动绑定", "error": b.get("error", "")})
            if not lg.get("ok"):
                r["log_warning"] = lg.get("error")   # B8：日志没落盘要出声
            return (200 if r.get("ok") else 400), r, "application/json; charset=utf-8"

        # ── 操作日志查询（B2 / B3）────────────────────────────────
        if method == "GET" and path == "/api/nav/logs":
            r = LOGB.query(session_id=_one(query, "sid"),
                           project_id=_one(query, "id"),
                           action=_one(query, "action"),
                           result=_one(query, "result"),
                           since=_one(query, "since"),
                           limit=int(_one(query, "limit") or 200) or 200)
            if not r.get("ok"):
                return 500, r, "application/json; charset=utf-8"
            r["valid_results"] = list(LOGB.VALID_RESULTS)
            r["result_meaning"] = {
                "ok": "执行成功（有实际证据）",
                "fail": "执行失败（有错误码/原因）",
                "skip": "未执行（被跳过或前置条件不满足）",
                "unverifiable": "无法验证（缺环境或缺证据）",
            }
            return 200, r, "application/json; charset=utf-8"

        # ── 提示词链路取证（B6）──────────────────────────────────
        # 生成 → 保存 → 用户复制/发送 → 标记已发。四步各有一次日志，
        # 才能回答「提示词到底发没发到 DSH」；不标记就永远是「无法验证」。
        if method == "POST" and path == "/api/nav/prompt/sent":
            pid = str(body.get("id") or "")
            sid = str(body.get("sid") or "")
            if not pid:
                return 400, {"ok": False, "error": "缺 id"}, \
                    "application/json; charset=utf-8"
            last = NL.last_prompt_batch(pid) or {}
            how = str(body.get("how") or "clipboard")   # clipboard / paste / manual
            r = _log("prompt.sent", "ok", session_id=sid, project_id=pid,
                     evidence_ref=f"prompt_batch={last.get('id','')}",
                     detail={"how": how, "batch_no": last.get("batch_no"),
                             "content_hash": last.get("content_hash"),
                             "revision": last.get("revision"),
                             "chars": len(last.get("content") or "")})
            return 200, {"ok": r.get("ok"), "marked": True, "log": r,
                         "prompt_batch": last.get("id", ""),
                         "note": "已记录「用户把这一批提示词交出去了」。"
                                 "这一步只能证明我方已交付，不能证明 DSH 已接收并执行。"}, \
                "application/json; charset=utf-8"

        # ── 插件自身事件（B1）：只接受白名单动作，不是任意写日志的入口 ──
        PLUGIN_ACTIONS = {"plugin.open", "plugin.refresh", "plugin.close", "flow.open"}
        if method == "POST" and path == "/api/nav/plugin-event":
            act = str(body.get("action") or "")
            if act not in PLUGIN_ACTIONS:
                return 400, {"ok": False, "error": f"action 必须是 {sorted(PLUGIN_ACTIONS)} 之一"}, \
                    "application/json; charset=utf-8"
            sid = str(body.get("sid") or "")
            pid = str(body.get("project_id") or "")
            lg = _log(act, "ok", session_id=sid, project_id=pid,
                      detail={"version": str(body.get("version") or "")[:40],
                              "note": str(body.get("note") or "")[:200]})
            return (200 if lg.get("ok") else 500), \
                {"ok": lg.get("ok"), "log": lg}, "application/json; charset=utf-8"

        # ── 主线保护器（暂缓池）──────────────────────────────────
        # 观察模式：只分类记录，不拦截任何任务执行。
        if method == "GET" and path == "/api/nav/guard":
            pid = _one(query, "id")
            import 主线保护 as GUARD  # 惰性导入：用到才连 graph.db
            r = GUARD.list_cards(pid or None, only_blocked=False)
            r["mode"] = "observe"
            r["mode_note"] = "观察模式：只分类、记录理由与评估卡，不自动阻止任务执行"
            return 200, r, "application/json; charset=utf-8"

        if method == "POST" and path == "/api/nav/guard/approve":
            nid = str(body.get("node_id") or "")
            if not nid:
                return 400, {"ok": False, "error": "缺 node_id"}, \
                    "application/json; charset=utf-8"
            import 主线保护 as GUARD
            r = GUARD.approve(nid, note=str(body.get("note") or ""), actor="human")
            return (200 if r.get("ok") else 404), r, "application/json; charset=utf-8"

        # ── changeset 变更提案（2026-11-01 新增）──────────────────────
        if method == "GET" and path == "/api/nav/changesets":
            pid = _one(query, "project_id") or _one(query, "id")
            st = _one(query, "status")
            lim = _one(query, "limit") or "100"
            try:
                lim_i = int(lim)
            except Exception:  # noqa: BLE001
                lim_i = 100
            r = NL.list_changesets(project_id=pid, status=st, limit=lim_i)
            r["filter"] = {"project_id": pid, "status": st, "limit": lim_i}
            return 200, r, "application/json; charset=utf-8"

        if method == "GET" and path == "/api/nav/changeset":
            cid = _one(query, "id")
            if not cid:
                return 400, {"ok": False, "error": "缺 id"}, \
                    "application/json; charset=utf-8"
            r = NL.get_changeset(cid)
            return (200 if r.get("ok") else 404), r, "application/json; charset=utf-8"

        if method == "POST" and path == "/api/nav/changeset/decide":
            cid = str(body.get("id") or "")
            act = str(body.get("action") or "")
            r = NL.decide_changeset(cid, act,
                                    reason=str(body.get("reason") or ""),
                                    confirm=str(body.get("confirm") or ""))
            _log("changeset.decide", "ok" if r.get("ok") else "fail",
                 project_id=str(body.get("project_id") or ""),
                 detail={"id": cid, "action": act, "err": r.get("error", "")})
            return (200 if r.get("ok") else 400), r, "application/json; charset=utf-8"

        return 404, {"ok": False, "error": "unknown nav route", "path": path}, \
            "application/json; charset=utf-8"
    except Exception as e:  # noqa: BLE001
        return 500, {"ok": False, "error": f"{e!r}"}, "application/json; charset=utf-8"
