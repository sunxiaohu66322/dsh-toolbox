# -*- coding: utf-8 -*-
"""同步.py —— 本地状态 → 公共服务器（事件触发 + 定期兜底 + 失败重试）

它做什么（任务书§6）：
  · 读 graph.db 的公开项目快照（字段白名单在 导航库.snapshot 里）
  · POST 到公共服务器 /api/internal/sync（Bearer token）
  · 成功/失败都写 sync_log；成功后把 last_synced_revision 记上
  · 失败进本地队列 data/queue.json，下次自动重试（指数退避）
  · 拒绝旧版本覆盖：服务端 409 → 记冲突，不重试
  · 定期比对本地与服务端 revision，发现遗漏自动补推

用法：
    python 同步.py --push                # 把全部待同步项目推一次（默认动作）
    python 同步.py --push --project=ID   # 只推一个
    python 同步.py --check               # 只比对本地/服务端修订号，不推送
    python 同步.py --watch --interval=60 # 常驻：每 60 秒检查待同步并补推
    python 同步.py --queue               # 看本地失败队列
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable  # 用当前解释器跑子进程，避免写死路径
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import 导航库 as NL  # noqa: E402

CFG_PATH = os.path.join(HERE, "配置.json")
QUEUE_PATH = os.path.join(HERE, "data", "queue.json")
LOG_PATH = os.path.join(HERE, "logs", "sync.log")

MAX_RETRY = 3
BACKOFF = (1, 3, 8)  # 秒


def log(msg: str) -> None:
    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def cfg() -> dict:
    if not os.path.exists(CFG_PATH):
        log("缺 配置.json（先跑一次 服务器.py 生成）")
        return {}
    with open(CFG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


# ── 队列 ──────────────────────────────────────────────────────────────

def q_load() -> dict:
    if not os.path.exists(QUEUE_PATH):
        return {}
    try:
        with open(QUEUE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def q_save(q: dict) -> None:
    os.makedirs(os.path.dirname(QUEUE_PATH), exist_ok=True)
    tmp = QUEUE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(q, f, ensure_ascii=False, indent=2)
    os.replace(tmp, QUEUE_PATH)


def q_put(pid: str, revision: int, err: str) -> None:
    q = q_load()
    rec = q.get(pid) or {"project_id": pid, "attempts": 0}
    rec["revision"] = revision
    rec["attempts"] = int(rec.get("attempts", 0)) + 1
    rec["last_error"] = err[:300]
    rec["last_try_at"] = NL.now()
    q[pid] = rec
    q_save(q)


def q_done(pid: str) -> None:
    q = q_load()
    if pid in q:
        del q[pid]
        q_save(q)


# ── 推送 ──────────────────────────────────────────────────────────────

HS_PATH = os.path.join(HERE, "data", "synced_hash.json")


def hs_load() -> dict:
    if not os.path.exists(HS_PATH):
        return {}
    try:
        with open(HS_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d.get("projects", {}) if isinstance(d, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def hs_save(pid: str, fp: str) -> None:
    d = hs_load()
    d[pid] = fp
    os.makedirs(os.path.dirname(HS_PATH), exist_ok=True)
    tmp = HS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"projects": d, "updated_at": datetime.now().isoformat(timespec="seconds")},
                  f, ensure_ascii=False, indent=2)
    os.replace(tmp, HS_PATH)


def push_one(pid: str, c: dict, action: str = "push") -> dict:
    base = (os.environ.get("NAV_SYNC_URL")
            or f"http://127.0.0.1:{c.get('server',{}).get('port',9180)}")
    url = base.rstrip("/") + "/api/internal/sync"
    token = c.get("sync_token", "")
    if not token:
        return {"ok": False, "error": "未配置 sync_token"}

    snap = NL.snapshot(pid, public_only=False)
    if not snap:
        return {"ok": False, "error": "项目不存在或已删除"}
    if not snap.get("is_public"):
        return {"ok": False, "skipped": True, "error": "项目未设为公开，跳过"}

    # 内容指纹：任务变化不会改 revision，但快照内容确实变了。
    # 服务端对"同 revision 不同内容"一律 409，所以这里先比对指纹，变了就升 revision。
    fp = NL.snapshot_fingerprint(snap)
    hs = hs_load()
    if hs.get(pid) != fp:
        # 首次推送（无记录）也要升版本：库里 revision 可能已经被别的路径用过，
        # 服务端对"同 revision 不同内容"直接判 unchanged/409，任务变化就传不上去。
        NL.bump_revision(pid, actor="sync", note="快照内容指纹变化（多为任务状态变动）")
        snap = NL.snapshot(pid, public_only=False) or snap
        fp = NL.snapshot_fingerprint(snap)

    # 只把公开字段发出去（快照层已白名单，这里再收一次，双保险）
    payload = dict(snap)
    payload.pop("tasks", None)   # 完整任务明细不外发，只发 tasks_brief
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    rev = int(payload.get("revision") or 0)

    last_err, status, dur = "", 0, 0
    for attempt in range(MAX_RETRY):
        t0 = time.time()
        try:
            req = urllib.request.Request(
                url, data=body, method="POST",
                headers={"content-type": "application/json; charset=utf-8",
                         "authorization": "Bearer " + token,
                         "user-agent": "dsh-project-nav-sync/1.0"})
            with urllib.request.urlopen(req, timeout=15) as r:
                dur = int((time.time() - t0) * 1000)
                status = r.status
                resp = json.loads(r.read().decode("utf-8") or "{}")

            # 服务端说"无变化"：如果本地指纹与上次记录不同，说明内容确实变了，
            # 是服务端按旧 data 判的 —— 升版本再推一次（否则会留下"报成功但没写盘"的假象）。
            if resp.get("unchanged"):
                if hs.get(pid) != fp:
                    NL.bump_revision(pid, actor="sync",
                                     note="服务端判定无变化但本地指纹不同")
                    s2 = NL.snapshot(pid, public_only=False) or {}
                    if s2 and attempt < MAX_RETRY - 1:
                        p2 = dict(s2)
                        p2.pop("tasks", None)
                        body = json.dumps(p2, ensure_ascii=False).encode("utf-8")
                        rev = int(p2.get("revision") or 0)
                        fp = NL.snapshot_fingerprint(s2)
                        log(f"{pid} 服务端判无变化但内容已变 → 升到 r{rev} 重推")
                        continue
                NL.record_sync(pid, rev, action, True, status, rev, len(body), "", dur)
                q_done(pid)
                hs_save(pid, fp)
                return {"ok": True, "project_id": pid, "revision": rev,
                        "unchanged": True, "bytes": len(body), "http": status}

            NL.record_sync(pid, rev, action, True, status,
                           int(resp.get("revision") or rev), len(body), "", dur)
            q_done(pid)
            hs_save(pid, fp)
            return {"ok": True, "project_id": pid, "revision": rev,
                    "bytes": len(body), "http": status}
        except urllib.error.HTTPError as e:
            dur = int((time.time() - t0) * 1000)
            status = e.code
            try:
                detail = json.loads(e.read().decode("utf-8") or "{}")
            except Exception:  # noqa: BLE001
                detail = {}
            last_err = f"HTTP {e.code} {detail.get('error','')}".strip()
            if e.code in (401, 403):
                # 鉴权错不重试（重试也没用）
                NL.record_sync(pid, rev, action, False, status, 0, len(body), last_err, dur)
                q_put(pid, rev, last_err)
                return {"ok": False, "error": last_err, "fatal": True}
            if e.code == 409:
                srv_rev = int(detail.get("server_revision") or 0)
                if srv_rev == rev and attempt < MAX_RETRY - 1:
                    # 同版本但内容不同 = 本地内容更新了而 revision 没跟上 →
                    # 升版本重推。服务端 rev 更大时才是真冲突（不覆盖别人的新数据）。
                    NL.bump_revision(pid, actor="sync", note="同版本内容不同，升版本重推")
                    s2 = NL.snapshot(pid, public_only=False) or {}
                    if s2:
                        p2 = dict(s2)
                        p2.pop("tasks", None)
                        body = json.dumps(p2, ensure_ascii=False).encode("utf-8")
                        rev = int(p2.get("revision") or 0)
                        fp = NL.snapshot_fingerprint(s2)
                        log(f"{pid} 服务端 r{srv_rev} 内容不同 → 升到 r{rev} 重推")
                        continue
                NL.record_sync(pid, rev, "conflict", False, status, srv_rev,
                               len(body), "服务端版本更新，拒绝旧数据覆盖", dur)
                q_done(pid)
                return {"ok": False, "conflict": True,
                        "server_revision": srv_rev,
                        "error": detail.get("error", "版本冲突")}
            if e.code == 429:
                last_err = "服务端限流 (429)"
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            dur = int((time.time() - t0) * 1000)
            status = 0
            last_err = f"网络不可达：{e}"
        if attempt < MAX_RETRY - 1:
            time.sleep(BACKOFF[attempt])

    NL.record_sync(pid, rev, action, False, status, 0, len(body), last_err, dur)
    q_put(pid, rev, last_err)
    return {"ok": False, "error": last_err, "retries": MAX_RETRY}


def do_push(only: str | None = None, action: str = "push") -> dict:
    c = cfg()
    if not c:
        return {"ok": False, "error": "缺配置"}
    targets = NL.pending_sync()
    if only:
        # 显式指定项目时，即使 revision 已同步也推一次（用于人工复核）
        snap = NL.snapshot(only, public_only=False)
        if not snap:
            return {"ok": False, "error": f"项目 {only} 不存在"}
        targets = [{"id": only, "revision": snap.get("revision"),
                    "last_synced_revision": snap.get("last_synced_revision"),
                    "sync_state": snap.get("sync_state")}]
    if not targets:
        log("无待同步项目")
        return {"ok": True, "pushed": 0, "targets": 0}

    results = []
    for t in targets:
        r = push_one(t["id"], c, action)
        results.append(r)
        if r.get("ok"):
            log(f"✅ {t['id']} r{r['revision']} → {r['bytes']}B (HTTP {r['http']})")
        elif r.get("conflict"):
            log(f"⚠️ {t['id']} 版本冲突：服务端 r{r.get('server_revision')} ≥ 本地 r{t['revision']}")
        elif r.get("skipped"):
            log(f"· {t['id']} 跳过：{r.get('error')}")
        else:
            log(f"❌ {t['id']} 失败：{r.get('error')}")
    return {"ok": all(x.get("ok") or x.get("conflict") or x.get("skipped")
                      for x in results),
            "pushed": sum(1 for x in results if x.get("ok")),
            "results": results}


def do_check() -> dict:
    """比对本地与服务端修订号，列出不一致。只读，不改任何东西。"""
    c = cfg()
    port = c.get("server", {}).get("port", 9180)
    base = (os.environ.get("NAV_SYNC_URL") or f"http://127.0.0.1:{port}").rstrip("/")
    rows = []
    for p in NL.list_all(live_only=True):
        local_rev = p["revision"]
        srv_rev, srv_state = None, "?"
        try:
            with urllib.request.urlopen(f"{base}/api/public/projects/{p['id']}", timeout=8) as r:
                d = json.loads(r.read().decode("utf-8"))
                srv_rev = d.get("revision")
                srv_state = "present"
        except urllib.error.HTTPError as e:
            srv_state = "absent" if e.code == 404 else f"http{e.code}"
        except (urllib.error.URLError, OSError):
            srv_state = "unreachable"
        need = (p["is_public"] == 1 and srv_state == "present"
                and (srv_rev or 0) < local_rev) or \
               (p["is_public"] == 1 and srv_state == "absent")
        rows.append({"id": p["id"], "name": p["name"], "public": bool(p["is_public"]),
                     "local_rev": local_rev, "server_rev": srv_rev,
                     "server_state": srv_state, "needs_push": need})
    q = q_load()
    return {"ok": True, "server": base, "projects": rows,
            "need_push": [r["id"] for r in rows if r["needs_push"]],
            "failed_queue": list(q.values())}


def docs_fingerprint() -> tuple[float, float, int]:
    """资料自动发布的触发判据：清单文件 mtime + 清单内所有文件的最新 mtime。
    任一变化 = 有资料需要重新核对（具体是否真要上传由发布端按 sha256 判定）。"""
    mf = os.path.join(HERE, "资料清单.json")
    if not os.path.exists(mf):
        return 0.0, 0.0, 0
    try:
        mt = os.path.getmtime(mf)
        with open(mf, "r", encoding="utf-8") as f:
            man = json.load(f)
        ws = os.path.dirname(HERE)
        newest = 0.0
        n = 0
        for it in man.get("items", []):
            p = str(it.get("path") or "")
            if not p:
                continue
            ap = p if os.path.isabs(p) else os.path.join(ws, p)
            try:
                newest = max(newest, os.path.getmtime(ap))
                n += 1
            except OSError:
                pass
        return mt, newest, n
    except (OSError, json.JSONDecodeError):
        return 0.0, 0.0, 0


def do_docs() -> dict:
    """跑一次资料发布（子进程，避免与发布脚本的中文模块名互相 import）。
    返回解析后的结果；失败只记录不抛，绝不影响快照同步。"""
    script = os.path.join(HERE, "资料发布.py")
    if not os.path.exists(script):
        return {"ok": False, "error": "资料发布.py 不存在"}
    try:
        p = subprocess.run([PY, script, "--manifest"], cwd=HERE,
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=180)
        try:
            return json.loads(p.stdout or "{}")
        except json.JSONDecodeError:
            return {"ok": False, "error": (p.stderr or p.stdout or "")[:300]}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "资料发布超时（180s）"}
    except OSError as e:
        return {"ok": False, "error": f"无法启动发布脚本：{e}"}


def do_watch(interval: int = 60) -> int:
    """常驻同步：graph.db 一变就推（事件驱动），另有定期全量比对兜底。
    这样结算/改目标/改路线之后不需要等下一个轮询周期。"""
    log(f"watch 启动：监听 graph.db 变化 + 每 {interval}s 全量比对（Ctrl+C 停止）")
    last_mtime = 0.0
    last_full = 0.0
    docs_fp = docs_fingerprint()[:2]
    try:
        last_mtime = os.path.getmtime(NL.GRAPH_DB)
    except OSError:
        pass
    while True:
        try:
            # ① 事件：库文件变了
            try:
                m = os.path.getmtime(NL.GRAPH_DB)
            except OSError:
                m = last_mtime
            if m != last_mtime:
                last_mtime = m
                time.sleep(0.8)          # 等写入落定（WAL/事务）
                r = do_push(action="event")
                if r.get("pushed"):
                    log(f"事件触发同步：{r['pushed']} 个项目")

            # ② 兜底：定期全量比对，修正事件遗漏
            if time.time() - last_full > interval:
                last_full = time.time()
                chk = do_check()
                miss = chk.get("need_push") or []
                if miss:
                    log(f"定期比对发现 {len(miss)} 个落后 → 补推")
                    for pid in miss:
                        push_one(pid, cfg(), "auto-fix")
                q = q_load()
                if q:
                    log(f"失败队列 {len(q)} 项，重试")
                    do_push(action="retry")

            # ③ 资料：清单或清单内文件有变化 → 自动发布（按 sha256 去重，不会重复上传）
            fp = docs_fingerprint()[:2]
            if fp != docs_fp:
                docs_fp = fp
                time.sleep(0.5)
                r = do_docs()
                if r.get("ok"):
                    if r.get("published"):
                        log(f"资料自动发布：新增/更新 {r['published']} 份，"
                            f"跳过 {r.get('skipped', 0)} 份（未变）")
                else:
                    log(f"资料自动发布失败：{str(r.get('error'))[:200]}（已进重试队列）")
        except Exception as e:  # noqa: BLE001
            log(f"watch 循环异常：{e!r}")
        time.sleep(2)


def main() -> int:
    args = sys.argv[1:]
    only = next((a.split("=", 1)[1] for a in args if a.startswith("--project=")), None)
    interval = 60
    for a in args:
        if a.startswith("--interval="):
            try:
                interval = max(10, int(a.split("=", 1)[1]))
            except ValueError:
                pass

    if "--watch" in args:
        try:
            return do_watch(interval)
        except KeyboardInterrupt:
            log("watch 停止")
            return 0

    if "--check" in args:
        r = do_check()
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0 if not r["need_push"] else 3

    if "--queue" in args:
        print(json.dumps(q_load(), ensure_ascii=False, indent=2))
        return 0

    if "--docs" in args:
        r = do_docs()
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0 if r.get("ok") else 1

    if "--force" in args:
        c = cfg()
        if not only:
            print(json.dumps({"ok": False, "error": "需要 --project=<id>"},
                             ensure_ascii=False))
            return 2
        r = push_one(only, c, "force")
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0 if r.get("ok") else 1

    r = do_push(only)
    print(json.dumps(r, ensure_ascii=False, indent=2))
    return 0 if r.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
