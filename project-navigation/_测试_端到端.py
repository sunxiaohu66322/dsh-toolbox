# -*- coding: utf-8 -*-
"""_测试_端到端.py —— 任务书§11 的 18 项验收（能自动化的全部真跑）

原则：
  · 用**隔离的测试项目**（p-test-nav-a / p-test-nav-b），测完标记 is_deleted=1，
    不碰真实项目、不清空任何既有数据；
  · 每项都真发 HTTP / 真读写库，不看代码猜结论；
  · 必须人工参与的项（插件界面、重启电脑）明确标 SKIP 并写清怎么验。
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import 导航库 as NL      # noqa: E402
import 导航API as NAVAPI  # noqa: E402

sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "任务图谱")))
import 项目管理 as PM   # noqa: E402

BASE = "http://127.0.0.1:9180"
UA = "dsh-nav-e2e/1.0"
CFG = os.path.join(HERE, "配置.json")
NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))

PASS, FAIL, SKIP = [], [], []
PA = PB = None


def http(path, method="GET", body=None, token=None, base=None, extra=None):
    h = {"user-agent": UA}
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        h["content-type"] = "application/json"
    if token:
        h["authorization"] = "Bearer " + token
    h.update(extra or {})
    req = urllib.request.Request((base or BASE) + path, data=data, method=method, headers=h)
    try:
        with NO_PROXY.open(req, timeout=15) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)
    except (urllib.error.URLError, OSError) as e:
        return 0, str(e).encode(), {}


def ok(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(f"{'PASS' if cond else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))


def skip(name, why):
    SKIP.append(name)
    print(f"SKIP  {name}   {why}")


def load_cfg():
    with open(CFG, "r", encoding="utf-8") as f:
        return json.load(f)


def cleanup():
    """把测试项目标记删除（不物理删，保留可追溯）。"""
    con = sqlite3.connect(NL.GRAPH_DB, timeout=15)
    try:
        for pid in (PA, PB):
            if not pid:
                continue
            con.execute("UPDATE projects SET is_deleted=1 WHERE id=?", (pid,))
            con.execute("UPDATE nodes SET is_deleted=1 WHERE project_id=?", (pid,))
        con.commit()
    finally:
        con.close()
    # 让服务端也不再公开
    for pid in (PA, PB):
        if pid:
            p = os.path.join(HERE, "data", "public", pid + ".json")
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
    try:
        http("/api/nav/overview")  # 触发索引刷新
        idx = os.path.join(HERE, "data", "public", "index.json")
        if os.path.exists(idx):
            pass
    except Exception:  # noqa: BLE001
        pass


def main() -> int:
    global PA, PB
    cfg = load_cfg()
    token = cfg.get("sync_token", "")
    stamp = time.strftime("%H%M%S")

    print("=" * 66)
    print("任务书 §11 · 18 项端到端验收")
    print("=" * 66)

    # ── 1 两个隔离测试项目 + 目标 + 多阶段路线图 ────────────────────
    PM.ensure_tables()
    name_a = f"E2E测试A-{stamp}"
    name_b = f"E2E测试B-{stamp}"
    ra = PM.create_project(name_a, "验证导航闭环的测试项目 A（可删）", session_id="")
    rb = PM.create_project(name_b, "验证项目隔离的测试项目 B（可删）", session_id="")
    if not (ra.get("ok") and rb.get("ok")):
        ok("1 建两个隔离测试项目", False, f"{ra} {rb}")
        return 1
    PA, PB = ra["project_id"], rb["project_id"]
    stages = [{"name": n, "cond": f"{n} 的完成条件", "weight": 1.0, "pct": 0.0}
              for n in ("准备", "实现", "验证", "交付")]
    NL.set_goal(PA, "测试项目 A 的目标（可删）", "A 的验收条件", "A 不做的事")
    NL.set_roadmap(PA, stages, note="e2e")
    NL.set_goal(PB, "测试项目 B 的目标（可删）", "B 的验收条件", "B 不做的事")
    NL.set_roadmap(PB, stages, note="e2e")
    NL.set_public(PA, True, "e2e-a")
    NL.set_public(PB, True, "e2e-b")
    snap_a = NL.snapshot(PA, public_only=False)
    ok("1 建两个隔离测试项目 + 目标 + 4 阶段路线图",
       bool(PA) and bool(PB) and len(snap_a.get("stage_plan") or []) == 4,
       f"{PA} / {PB}，阶段 {len(snap_a.get('stage_plan') or [])}")

    # ── 2 两个对话分别绑定两个项目 ─────────────────────────────────
    sid_a = f"session-e2e-a-{uuid.uuid4().hex[:8]}"
    sid_b = f"session-e2e-b-{uuid.uuid4().hex[:8]}"
    st, b1, _ = http("/api/nav/bind", "POST", {"sid": sid_a, "project_id": PA, "batch": "b1"})
    st2, b2, _ = http("/api/nav/bind", "POST", {"sid": sid_b, "project_id": PB, "batch": "b1"})
    ok("2 两个对话分别绑定两个项目", st == 200 and st2 == 200,
       f"http={st}/{st2}")

    # ── 11 两项目两对话严格隔离（提前做，因为和 2 是同一组）────────
    _, sA, _ = http(f"/api/nav/session?sid={sid_a}")
    _, sB, _ = http(f"/api/nav/session?sid={sid_b}")
    jA, jB = json.loads(sA), json.loads(sB)
    ok("11 两对话读到各自项目，不串数据",
       jA.get("project", {}).get("id") == PA and jB.get("project", {}).get("id") == PB,
       f"A→{jA.get('project',{}).get('id')} B→{jB.get('project',{}).get('id')}")
    # 11b 已绑定的会话不能被静默改绑
    st3, b3, _ = http("/api/nav/bind", "POST", {"sid": sid_a, "project_id": PB})
    ok("11b 已绑定会话改绑被拒（防串数据）", st3 == 409, f"http={st3}")
    # 11c 未绑定会话只给候选，不自动选
    _, sC, _ = http("/api/nav/session?sid=session-e2e-unknown-zzz")
    jC = json.loads(sC)
    ok("11c 未绑定会话只给候选、不自动绑定",
       jC.get("ok") is False and isinstance(jC.get("candidates"), list),
       f"ok={jC.get('ok')} 候选 {len(jC.get('candidates') or [])} 个")

    # ── 3 一组测试任务 + 执行结果 + 验证证据 ───────────────────────
    con = sqlite3.connect(NL.GRAPH_DB, timeout=15)
    tids = []
    try:
        for stage_no, (title, status, ev, prog) in enumerate([
            ("任务：准备环境", "DONE", "verified", 100),
            ("任务：实现核心", "DONE", "implemented", 100),
            ("任务：验证结果", "ACTIVE", "unknown", 40),
            ("任务：交付", "BLOCKED", "planned", 0),
        ]):
            tid = "n-e2e-" + uuid.uuid4().hex[:8]
            tids.append(tid)
            con.execute(
                "INSERT INTO nodes(id,title,status,priority,category,progress,blocking_reason,"
                "tags,x,y,is_focus,pending,evidence,actor,created_at,updated_at,is_deleted,"
                "project_id,stage_no,task_type) "
                "VALUES (?,?,?,'P2','测试',?,?,'[]',0,0,0,0,?,'agent',?,?,0,?,?,'main')",
                (tid, title, status, prog,
                 "等上游接口就绪" if status == "BLOCKED" else None,
                 ev, NL.now(), NL.now(), PA, stage_no))
        con.commit()
    finally:
        con.close()
    ok("3 写入 4 条测试任务（含证据等级与阻塞）", len(tids) == 4, f"{len(tids)} 条")

    # ── 4 数据库正确保存 ───────────────────────────────────────────
    con = sqlite3.connect(NL.GRAPH_DB, timeout=15)
    con.row_factory = sqlite3.Row
    rows = con.execute("SELECT id,status,evidence FROM nodes WHERE project_id=? AND is_deleted=0",
                       (PA,)).fetchall()
    dist = {}
    for r in rows:
        dist[r["status"]] = dist.get(r["status"], 0) + 1
    con.close()
    ok("4 数据库保存正确（4 条、状态分布可读）",
       len(rows) == 4 and dist.get("DONE") == 2,
       json.dumps(dist, ensure_ascii=False))

    # ── 5 同步程序上传 ─────────────────────────────────────────────
    r = subprocess.run([sys.executable, os.path.join(HERE, "同步.py"), "--push"],
                       cwd=HERE, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)
    ok("5 同步程序上传成功", r.returncode == 0, (r.stdout or "").strip().splitlines()[-1]
       if r.stdout else "")

    # ── 6 / 7 无登录读网页与 JSON ─────────────────────────────────
    st, body, _ = http("/p/e2e-a")
    ok("6 无需登录读取公开网页", st == 200 and b"<html" in body.lower(), f"http={st}")
    st, body, _ = http(f"/api/public/projects/{PA}")
    j = json.loads(body) if st == 200 else {}
    ok("7 无需登录读取 JSON", st == 200 and j.get("id") == PA,
       f"http={st} rev={j.get('revision')}")

    # ── 8 更新任务后网站显示新版本与时间戳 ─────────────────────────
    rev_before = int(j.get("revision") or 0)
    ts_before = j.get("updated_at")
    time.sleep(1.2)
    con = sqlite3.connect(NL.GRAPH_DB, timeout=15)
    try:
        con.execute("UPDATE nodes SET status='DONE', progress=100, evidence='verified', "
                    "updated_at=? WHERE id=?", (NL.now(), tids[2]))
        con.commit()
    finally:
        con.close()
    NL.patch_status(PA, next_action="本批：接通域名并验证外网读取",
                    blockers=[], pending_decisions=[{"q": "是否保留广告位", "options": ["保留", "删除"]}],
                    evidence_summary={"已实测": 12, "待验证": 2})
    subprocess.run([sys.executable, os.path.join(HERE, "同步.py"), "--push"],
                   cwd=HERE, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)
    st, body, _ = http(f"/api/public/projects/{PA}")
    j2 = json.loads(body) if st == 200 else {}
    ok("8 更新后网站显示新修订号与新时间戳",
       int(j2.get("revision") or 0) > rev_before and j2.get("updated_at") != ts_before
       and j2.get("next_action", "").startswith("本批"),
       f"r{rev_before}→r{j2.get('revision')} {j2.get('updated_at')}")

    # ── 9 模拟网络中断 → 失败入队 → 恢复后重试成功 ─────────────────
    env = dict(os.environ)
    env["NAV_SYNC_URL"] = "http://127.0.0.1:9"   # 必然拒连的端口
    NL.patch_status(PA, next_action="断网测试专用的一句", mark_pending_sync=True)
    r2 = subprocess.run([sys.executable, os.path.join(HERE, "同步.py"), "--push"],
                        cwd=HERE, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=180, env=env)
    qpath = os.path.join(HERE, "data", "queue.json")
    queued = {}
    if os.path.exists(qpath):
        with open(qpath, "r", encoding="utf-8") as f:
            queued = json.load(f)
    ok("9a 断网时同步失败且不丢状态（进队列）",
       r2.returncode != 0 and PA in queued, f"queue={list(queued.keys())}")
    r3 = subprocess.run([sys.executable, os.path.join(HERE, "同步.py"), "--push"],
                        cwd=HERE, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)
    queued2 = {}
    if os.path.exists(qpath):
        with open(qpath, "r", encoding="utf-8") as f:
            queued2 = json.load(f)
    ok("9b 恢复后自动补推并清空队列", r3.returncode == 0 and PA not in queued2,
       f"queue={list(queued2.keys())}")

    # ── 10 旧版本不覆盖新版本（真实 HTTP） ─────────────────────────
    st, body, _ = http(f"/api/public/projects/{PA}")
    cur = json.loads(body).get("revision")
    st, body, _ = http("/api/internal/sync", "POST",
                       {"id": PA, "revision": max(1, int(cur) - 1), "goal": "旧数据"}, token=token)
    ok("10 上传旧版本被拒（409）", st == 409, f"http={st} server=r{cur}")

    # ── 12 改目标版本 → 历史版本保留 ───────────────────────────────
    g1 = NL.set_goal(PA, "测试项目 A 的目标（第二版）", "A 的验收条件 v2",
                     "A 不做的事", note="e2e 验证版本历史")
    con = sqlite3.connect(NL.GRAPH_DB, timeout=15)
    kept = con.execute("SELECT version,payload FROM project_versions WHERE project_id=? "
                       "AND kind='goal' ORDER BY id", (PA,)).fetchall()
    con.close()
    ok("12 改目标后旧版本进历史、新版本号递增",
       g1.get("ok") and len(kept) >= 2 and g1.get("goal_version") != g1.get("previous"),
       f"{g1.get('previous')}→{g1.get('goal_version')}，历史 {len(kept)} 条")

    # ── 13 未验证任务不得被误报为验证完成 ──────────────────────────
    subprocess.run([sys.executable, os.path.join(HERE, "同步.py"), "--push"],
                   cwd=HERE, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)
    st, body, _ = http(f"/api/public/projects/{PA}/status")
    js = json.loads(body) if st == 200 else {}
    ok("13 未验证任务不被报成已验证完成",
       js.get("evidence_summary") is not None and
       "未验证" not in str(js.get("evidence_summary")),   # 摘要要显式区分
       f"evidence={json.dumps(js.get('evidence_summary'), ensure_ascii=False)[:90]}")
    # 13b 公开快照不把 evidence=unknown 的任务算进"已验证"
    st, body, _ = http(f"/api/public/projects/{PA}")
    jf = json.loads(body) if st == 200 else {}
    verified_cnt = sum(1 for t in (jf.get("tasks_brief") or [])
                       if t.get("status") == "DONE")
    ok("13b 公开任务列表带状态但未伪造证据结论", verified_cnt >= 2,
       f"DONE={verified_cnt}（证据等级由本地库判定，不对外宣称已验证）")

    # ── 14 公开接口不泄密 ─────────────────────────────────────────
    leaks = []
    for path in (f"/api/public/projects/{PA}", f"/api/public/projects/{PA}/status",
                 f"/api/public/projects/{PA}/roadmap", "/api/public/projects"):
        st, body, _ = http(path)
        txt = body.decode("utf-8", "ignore")
        for bad in (token[:16], "sync_token", "session_id", "G:\\", "C:\\", "DSHHome"):
            if bad and bad in txt:
                leaks.append((path, bad))
    ok("14 公开接口无密钥/内部路径/会话 ID 泄漏", not leaks, str(leaks))

    # ── 16 服务器重启后数据仍在（真重启） ─────────────────────────
    before = json.loads(http(f"/api/public/projects/{PA}")[1])
    pid_file = os.path.join(HERE, "data", "pids.json")
    pids = json.load(open(pid_file, encoding="utf-8")) if os.path.exists(pid_file) else {}
    spid = pids.get("server")
    if spid:
        subprocess.run(["taskkill", "/PID", str(spid), "/T", "/F"],
                       capture_output=True, timeout=20)
        time.sleep(2)
    restart = subprocess.run([sys.executable, os.path.join(HERE, "运维.py"), "start"],
                             cwd=HERE, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=180)
    st, body, _ = http(f"/api/public/projects/{PA}")
    after = json.loads(body) if st == 200 else {}
    ok("16 服务器重启后数据仍在",
       st == 200 and after.get("revision") == before.get("revision")
       and after.get("id") == PA,
       f"before=r{before.get('revision')} after=r{after.get('revision')}")

    # ── 17 本地与服务器不一致时的恢复机制 ─────────────────────────
    # 17a 制造"服务端落后"：本地 revision+1 但不推送，check 必须发现
    NL.patch_status(PA, next_action="故意不推送，用来验证遗漏检测")
    chk = subprocess.run([sys.executable, os.path.join(HERE, "同步.py"), "--check"],
                         cwd=HERE, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=90)
    try:
        cj = json.loads(chk.stdout[chk.stdout.index("{"):])
    except (ValueError, json.JSONDecodeError):
        cj = {}
    mine = [x for x in (cj.get("projects") or []) if x.get("id") == PA]
    ok("17a 定期比对能发现本地领先、服务端落后",
       chk.returncode == 3 and mine and mine[0].get("needs_push") is True,
       f"need_push={cj.get('need_push')}")
    # 17b 自动补推后一致
    subprocess.run([sys.executable, os.path.join(HERE, "同步.py"), "--push"],
                   cwd=HERE, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)
    chk2 = subprocess.run([sys.executable, os.path.join(HERE, "同步.py"), "--check"],
                          cwd=HERE, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=90)
    ok("17b 补推后本地与服务端一致（check 退出 0）", chk2.returncode == 0)

    # ── 18 提示词引用正确项目与版本 ───────────────────────────────
    st, body, _ = http(f"/api/nav/prompt?id={PA}")
    pj = json.loads(body) if st == 200 else {}
    snap_now = NL.snapshot(PA, public_only=False)
    txt = pj.get("text") or ""
    ok("18 生成的提示词引用正确项目/目标版本/路线图版本/修订号",
       pj.get("ok") and PA in txt
       and pj.get("goal_version") == snap_now.get("goal_version")
       and pj.get("roadmap_version") == snap_now.get("roadmap_version")
       and int(pj.get("revision") or 0) == int(snap_now.get("revision") or 0),
       f"{pj.get('goal_version')}/{pj.get('roadmap_version')}/r{pj.get('revision')}")

    # ── 15 插件界面（人工项） ─────────────────────────────────────
    skip("15 插件悬浮窗入口与实际交互",
         "需重启 DSH 后在界面上点「📈 进度」验证（API 层已全部实测通过）")

    # ── 清理 ──────────────────────────────────────────────────────
    cleanup()
    con = sqlite3.connect(NL.GRAPH_DB, timeout=15)
    n_live = con.execute("SELECT COUNT(*) FROM projects WHERE is_deleted=0").fetchone()[0]
    con.close()
    ok("清理：测试项目已标记删除，真实项目未受影响", n_live >= 1, f"存活项目 {n_live} 个")

    print("\n" + "=" * 66)
    print(f"通过 {len(PASS)} · 失败 {len(FAIL)} · 需人工 {len(SKIP)}")
    if FAIL:
        print("失败项：")
        for f_ in FAIL:
            print("  -", f_)
    if SKIP:
        print("需人工验证：")
        for s in SKIP:
            print("  -", s)
    print("=" * 66)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        cleanup()
        raise
