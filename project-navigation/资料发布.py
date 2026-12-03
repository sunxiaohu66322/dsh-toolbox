"""资料发布 —— 把项目文档/报告/图片/代码发布到项目导航公开站。

用法：
  python 资料发布.py --list                     列出云端已有资料
  python 资料发布.py --file <路径> [--category report] [--stage 3] [--name 显示名]
  python 资料发布.py --manifest [清单路径]       按清单批量同步（默认 资料清单.json）
  python 资料发布.py --init-manifest            生成默认清单
  python 资料发布.py --retry                    重试队列里的失败项
  python 资料发布.py --status                   显示队列与最近结果

设计：
  · 先读云端索引比对 sha256，内容一致直接跳过（不发包、不产生新版本）
  · 失败写 data/docs_queue.json，--sync/--retry 时重试
  · 只连本机 127.0.0.1:9180（不走公网、不走系统代理）
  · token 只从 配置.json 读，绝不打印
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
WS = os.path.abspath(os.path.join(HERE, ".."))
CFG_PATH = os.path.join(HERE, "配置.json")
QUEUE = os.path.join(HERE, "data", "docs_queue.json")
LOG = os.path.join(HERE, "logs", "docs.log")
MANIFEST = os.path.join(HERE, "资料清单.json")
DEFAULT_PID = "p-b0e5dcc0"

MAX_BYTES = 8 * 1024 * 1024


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def log(msg: str) -> None:
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    line = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    # 日志走 stderr：stdout 留给机器可解析的 JSON（便于脚本调用）
    print(line, file=sys.stderr)
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def cfg() -> dict:
    with open(CFG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def base_url() -> str:
    c = cfg()
    host = c.get("server", {}).get("host", "127.0.0.1")
    port = c.get("server", {}).get("port", 9180)
    if host in ("0.0.0.0", ""):
        host = "127.0.0.1"
    return f"http://{host}:{port}"


def http(method: str, path: str, body: dict | None = None, auth: bool = False,
         timeout: int = 60) -> tuple[int, bytes]:
    url = base_url() + path
    data = None
    headers = {"accept": "*/*", "user-agent": "ProjectNav-DocPublisher/1.0"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["content-type"] = "application/json; charset=utf-8"
    if auth:
        headers["authorization"] = "Bearer " + cfg().get("sync_token", "")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    # 显式禁用系统代理：本机调用绝不走 127.0.0.1:7890
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except urllib.error.URLError as e:
        return 0, str(e).encode("utf-8")


# ── 队列 ──────────────────────────────────────────────────────────────

def q_load() -> list:
    if not os.path.exists(QUEUE):
        return []
    try:
        with open(QUEUE, "r", encoding="utf-8") as f:
            return json.load(f).get("items", [])
    except (OSError, json.JSONDecodeError):
        return []


def q_save(items: list) -> None:
    os.makedirs(os.path.dirname(QUEUE), exist_ok=True)
    tmp = QUEUE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"items": items, "updated_at": now()}, f, ensure_ascii=False, indent=2)
    os.replace(tmp, QUEUE)


def q_add(item: dict, err: str) -> None:
    items = q_load()
    for it in items:
        if it.get("path") == item.get("path") and it.get("project_id") == item.get("project_id"):
            it.update({**item, "error": err[:400], "retries": it.get("retries", 0) + 1,
                       "last_at": now()})
            q_save(items)
            return
    items.append({**item, "error": err[:400], "retries": 1,
                  "first_at": now(), "last_at": now()})
    q_save(items)


def q_done(item: dict) -> None:
    items = [x for x in q_load()
             if not (x.get("path") == item.get("path")
                     and x.get("project_id") == item.get("project_id"))]
    q_save(items)


# ── 远端索引 ──────────────────────────────────────────────────────────

def remote_index(pid: str) -> dict[str, dict]:
    code, body = http("GET", f"/api/public/projects/{pid}/docs")
    if code != 200:
        return {}
    try:
        d = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return {x.get("path", ""): x for x in d.get("documents", [])}


# ── 发布 ──────────────────────────────────────────────────────────────

def resolve_path(p: str) -> str:
    if os.path.isabs(p):
        return p
    return os.path.abspath(os.path.join(WS, p))


def rel_of(abs_path: str) -> str:
    try:
        return os.path.relpath(abs_path, WS).replace("\\", "/")
    except ValueError:
        return os.path.basename(abs_path)


def publish(pid: str, abs_path: str, *, category: str = "", stage_no: int = -1,
            name: str = "", note: str = "", active: bool = True,
            remote: dict[str, dict] | None = None, force: bool = False) -> dict:
    if not os.path.exists(abs_path):
        return {"ok": False, "error": "文件不存在", "path": abs_path}
    size = os.path.getsize(abs_path)
    if size > MAX_BYTES:
        return {"ok": False, "error": f"超过 {MAX_BYTES} 字节上限（{size}）", "path": abs_path}
    with open(abs_path, "rb") as f:
        blob = f.read()
    sha = hashlib.sha256(blob).hexdigest()
    rel = rel_of(abs_path)

    if remote is None:
        remote = remote_index(pid)
    old = remote.get(rel)
    if old and old.get("sha256") == sha and not force:
        return {"ok": True, "skipped": True, "reason": "内容未变",
                "document_id": old.get("document_id"), "version": old.get("version"),
                "path": rel}

    payload = {
        "project_id": pid,
        "path": rel,
        "name": name or os.path.basename(abs_path),
        "category": category or guess_category(rel),
        "stage_no": stage_no,
        "note": note or f"sha256={sha[:12]} size={size}",
        "active": active,
        "actor": "doc-publisher",
    }
    # 文本类走 text（省 1/3 体积），其余走 base64
    try:
        payload["text"] = blob.decode("utf-8")
    except UnicodeDecodeError:
        payload["content_b64"] = base64.b64encode(blob).decode("ascii")

    code, body = http("POST", "/api/internal/docs", payload, auth=True)
    try:
        res = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        res = {"ok": False, "error": body[:200].decode("utf-8", "replace")}
    if code == 200 and res.get("ok"):
        res.update({"path": rel, "http": code})
        return res
    res.update({"ok": False, "path": rel, "http": code,
                "error": res.get("error") or f"HTTP {code}"})
    return res


def guess_category(rel: str) -> str:
    low = rel.lower()
    ext = os.path.splitext(low)[1]
    if ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg"):
        return "image"
    if ext in (".pdf",):
        return "pdf"
    if ext in (".log",):
        return "log"
    if ext in (".csv", ".tsv", ".xlsx", ".xls"):
        return "data"
    if "test" in low or "测试" in low or "验收" in low:
        return "test"
    if "design" in low or "设计" in low or "guard" in low:
        return "design"
    if "report" in low or "报告" in low:
        return "report"
    if ext in (".py", ".js", ".ts", ".html", ".css", ".json", ".yml", ".yaml"):
        return "code"
    if "control" in low or "系统.md" in low or rel.lower().endswith("_system.md"):
        return "control"
    return "doc"


# ── 清单 ──────────────────────────────────────────────────────────────

DEFAULT_MANIFEST = {
    "project_id": DEFAULT_PID,
    "note": "路径相对 workspace 根；category: control/design/report/test/code/log/image/data/doc",
    "items": [
        {"path": "项目导航/PROJECT_NAVIGATION_SYSTEM.md", "category": "control",
         "name": "项目控制文档", "stage_no": -1},
        {"path": "项目导航/PROJECT_NAVIGATION_MAINLINE_GUARD_DESIGN.md", "category": "design",
         "name": "主线保护器设计草案", "stage_no": 7},
        {"path": "项目导航/服务器.py", "category": "code", "name": "公共状态服务器", "stage_no": 6},
        {"path": "项目导航/同步.py", "category": "code", "name": "本地同步程序", "stage_no": 6},
        {"path": "项目导航/资料库.py", "category": "code", "name": "资料库模块", "stage_no": 6},
        {"path": "项目导航/导航库.py", "category": "code", "name": "导航库（数据库封装）", "stage_no": 2},
        {"path": "项目导航/资料发布.py", "category": "code", "name": "资料发布脚本", "stage_no": 6},
    ],
}


def init_manifest(force: bool = False) -> dict:
    if os.path.exists(MANIFEST) and not force:
        with open(MANIFEST, "r", encoding="utf-8") as f:
            return json.load(f)
    os.makedirs(os.path.dirname(MANIFEST), exist_ok=True)
    with open(MANIFEST, "w", encoding="utf-8") as f:
        json.dump(DEFAULT_MANIFEST, f, ensure_ascii=False, indent=2)
    return DEFAULT_MANIFEST


def load_manifest(path: str | None) -> dict:
    p = path or MANIFEST
    if not os.path.exists(p):
        return init_manifest()
    with open(p, "r", encoding="utf-8") as f:
        return json.load(f)


def do_manifest(path: str | None = None, only_pending: bool = False) -> dict:
    man = load_manifest(path)
    pid = man.get("project_id") or DEFAULT_PID
    items = man.get("items", [])
    remote = remote_index(pid)
    ok = skip = fail = 0
    details = []
    for it in items:
        if only_pending and it.get("done"):
            continue
        ap = resolve_path(it["path"])
        r = publish(pid, ap, category=it.get("category", ""),
                    stage_no=int(it.get("stage_no", -1)),
                    name=it.get("name", ""), note=it.get("note", ""),
                    active=bool(it.get("active", True)), remote=remote)
        if r.get("ok") and r.get("skipped"):
            skip += 1
            status = "跳过（未变）"
        elif r.get("ok"):
            ok += 1
            status = f"已发布 v{r.get('version')}"
        else:
            fail += 1
            status = f"失败：{r.get('error')}"
            q_add({"project_id": pid, "path": it["path"],
                   "category": it.get("category", ""),
                   "stage_no": int(it.get("stage_no", -1)),
                   "name": it.get("name", "")}, str(r.get("error")))
        details.append({"path": it["path"], "status": status,
                        "document_id": r.get("document_id", ""),
                        "version": r.get("version", 0), "size": r.get("size", 0)})
        if r.get("ok") and not r.get("skipped"):
            q_done({"project_id": pid, "path": it["path"]})
    return {"ok": fail == 0, "project_id": pid, "published": ok, "skipped": skip,
            "failed": fail, "total": len(items), "details": details}


def do_retry(limit: int = 20) -> dict:
    items = q_load()
    if not items:
        return {"ok": True, "note": "队列为空", "retried": 0}
    ok = fail = 0
    remain = []
    for it in items[:limit]:
        ap = resolve_path(it.get("path", ""))
        r = publish(it.get("project_id"), ap, category=it.get("category", ""),
                    stage_no=int(it.get("stage_no", -1)), name=it.get("name", ""))
        if r.get("ok"):
            ok += 1
        else:
            fail += 1
            it["error"] = str(r.get("error"))[:400]
            it["retries"] = int(it.get("retries", 0)) + 1
            it["last_at"] = now()
            remain.append(it)
    q_save(remain + items[limit:])
    return {"ok": fail == 0, "retried": min(limit, len(items)),
            "recovered": ok, "still_failing": fail, "queue_left": len(remain) + len(items[limit:])}


def do_list(pid: str) -> dict:
    remote = remote_index(pid)
    if not remote:
        return {"ok": False, "note": "云端暂无资料或服务不可达", "count": 0}
    return {"ok": True, "count": len(remote), "documents": [
        {"path": v.get("path"), "name": v.get("name"), "category": v.get("category"),
         "kind": v.get("kind"), "size": v.get("size"), "version": v.get("version"),
         "text_available": v.get("text_available"),
         "document_id": v.get("document_id")}
        for v in remote.values()]}


def do_status() -> dict:
    q = q_load()
    code, body = http("GET", "/health")
    try:
        h = json.loads(body.decode("utf-8"))
    except Exception:  # noqa: BLE001
        h = {}
    return {"ok": code == 200, "health": h, "queue": len(q),
            "queue_items": q[:10], "base_url": base_url()}


def main() -> int:
    ap = argparse.ArgumentParser(description="项目资料发布")
    ap.add_argument("--project", default="")
    ap.add_argument("--file", default="")
    ap.add_argument("--name", default="")
    ap.add_argument("--category", default="")
    ap.add_argument("--stage", type=int, default=-1)
    ap.add_argument("--note", default="")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--manifest", nargs="?", const="", default=None)
    ap.add_argument("--init-manifest", action="store_true")
    ap.add_argument("--retry", action="store_true")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--status", action="store_true")
    a = ap.parse_args()

    pid = a.project or DEFAULT_PID

    if a.init_manifest:
        m = init_manifest(force=a.force)
        log(f"清单已就绪：{MANIFEST}（{len(m.get('items', []))} 项）")
        return 0
    if a.status:
        print(json.dumps(do_status(), ensure_ascii=False, indent=2))
        return 0
    if a.list:
        print(json.dumps(do_list(pid), ensure_ascii=False, indent=2))
        return 0
    if a.retry:
        r = do_retry()
        log(f"重试完成：{json.dumps(r, ensure_ascii=False)}")
        return 0 if r.get("ok") else 1
    if a.manifest is not None:
        r = do_manifest(a.manifest or None)
        print(json.dumps(r, ensure_ascii=False, indent=2))
        log(f"清单同步：发布 {r['published']} 跳过 {r['skipped']} 失败 {r['failed']}")
        return 0 if r.get("ok") else 1
    if a.file:
        r = publish(pid, resolve_path(a.file), category=a.category,
                    stage_no=a.stage, name=a.name, note=a.note, force=a.force)
        print(json.dumps(r, ensure_ascii=False, indent=2))
        if not r.get("ok"):
            q_add({"project_id": pid, "path": rel_of(resolve_path(a.file)),
                   "category": a.category, "stage_no": a.stage, "name": a.name},
                  str(r.get("error")))
            return 1
        return 0
    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
