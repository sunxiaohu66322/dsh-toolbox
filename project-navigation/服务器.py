# -*- coding: utf-8 -*-
"""服务器.py —— 公共项目状态服务器（只读对外 + 内部同步）

定位（任务书§4、§6、§7）：
  · 本地完整库 graph.db 仍是内部真源；本服务**只保存经过筛选的公开快照**；
  · 对外只读：无需账号密码，给 ChatGPT / 浏览器读；
  · 对内上传：POST /api/internal/sync 必须带 Bearer token；
  · 零依赖：Python 标准库（与 图服务.py 同技术栈，不引入框架）。

对外接口：
  GET  /health                                     只读健康检查
  GET  /api/public/projects                        项目清单
  GET  /api/public/projects/{id}                   项目概览
  GET  /api/public/projects/{id}/roadmap           路线图 + 版本
  GET  /api/public/projects/{id}/status            进度/阻塞/下一步 + 新鲜度
  GET  /api/public/projects/{id}/history           有限公开变更历史
  GET  /api/public/projects/{id}/digest            精简导航摘要（给读不了网页的模型）
  GET  /p/{slug}                                   人读的网页（HTML）
  GET  /                                           入口页（列出公开项目）

内部接口：
  POST /api/internal/sync                          上传快照（Bearer token）
  GET  /api/internal/state                         本机查看同步状态（仅回环地址）

安全（任务书§6）：
  · 上传大小上限、请求频率上限、project_id 白名单正则
  · 版本冲突：服务端 revision >= 上传 revision 且内容不同 → 409 拒绝旧数据覆盖
  · 字段白名单在服务端二次过滤（即便上传方出错也不外泄）
  · 只保存快照 JSON，不落任何可执行内容；路径由 project_id 正则+slug 派生，不接受外部路径
  · 每次上传前把旧快照另存 .bak，最多保留 20 份
"""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
import shutil
import socket
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, unquote, parse_qs, quote

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import 导航API as NAVAPI  # noqa: E402  本机导航接口（回环专用）
import 资料库 as DOCLIB  # noqa: E402  项目资料库（文档发布/读取）
DATA = os.path.join(HERE, "data")
PUB = os.path.join(DATA, "public")
CFG_PATH = os.path.join(HERE, "配置.json")
LOG_PATH = os.path.join(HERE, "logs", "server.log")

ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
SLUG_RE = re.compile(r"^[a-z0-9_-]{1,64}$")

# ── 导航校准：外部协作协议地址 ────────────────────────────────────────
# 供 digest 与报告尾注引用。改协议版本时只改这一处。
# 取不到真实链接时留空，尾注会跳过这一行（不编造地址）。
PROTOCOL_URL = os.environ.get(
    "NAV_PROTOCOL_URL",
    # 2026-11-01（P1）：改指《AI 总指挥协议 V3》（新增第九/十/十一节：新项目启动、
    # 本地初始化、跨轮次持续监督）。旧版历史仍可读：
    #   V1 → 68021bc34023db68（?v=1 起）；更早 → 25dfa3ed2a5470b1。
    "https://nav.1319766413.lifestyle/api/public/docs/c201948c0fe2774a/text",
)
MAX_BODY = 512 * 1024          # 512 KB：快照远小于此，超了必是异常
MAX_DOC_BODY = 12 * 1024 * 1024  # 12 MB：资料上传（base64 膨胀约 4/3，实际单文件上限 8MB）
RATE_WINDOW = 60               # 秒
RATE_MAX_PUBLIC = 240          # 每 IP 每分钟公开读
RATE_MAX_INTERNAL = 60         # 每 IP 每分钟内部写
HISTORY_MAX = 60               # 每项目公开历史保留条数
BAK_MAX = 20

# 服务端二次白名单：即便上传方出错，这些字段之外一律丢弃
ALLOW_FIELDS = {
    "id", "name", "goal", "goal_version", "goal_updated_at",
    "roadmap_version", "roadmap_updated_at", "revision", "updated_at",
    "last_verified_at", "current_stage", "overall", "next_action",
    "blockers", "pending_decisions", "evidence_summary",
    "success_criteria", "forbidden_scope", "stage_plan", "architecture",
    "tasks_total", "tasks_pending_confirm", "task_status_dist", "tasks_brief",
    # P0-B（2026-10-31）：工作回执 / 证据索引 / 偏航信号。
    # ⚠️ 这三行是必需的：sanitize() 是**服务端第二道白名单**，不在这里放行，
    #    同步.py 即使把字段传上来，落盘时也会被静默丢掉 —— 表现为 brief 永远空。
    "recent_work", "evidence_index", "drift",
    "generated_at",
}
FORBID_PAT = ("token", "secret", "password", "passwd", "cookie",
              "session_id", "xmind_path", "cwd", "db_path")


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def load_cfg() -> dict:
    if os.path.exists(CFG_PATH):
        with open(CFG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    # 首次运行：生成配置与随机 token
    cfg = {
        "server": {"host": "127.0.0.1", "port": 9180},
        "sync_token": secrets.token_hex(32),
        "public_base_url": "",
        "domain": "1319766413.lifestyle",
        "created_at": now_iso(),
        "note": "sync_token 是本机内部上传密钥，绝不写入公开页面/日志/快照",
    }
    with open(CFG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    try:
        os.chmod(CFG_PATH, 0o600)
    except OSError:
        pass
    return cfg


def log(line: str) -> None:
    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(f"[{ts}] {line}\n")
    except OSError:
        pass


# ── 存储 ──────────────────────────────────────────────────────────────

def p_path(pid: str) -> str:
    return os.path.join(PUB, pid + ".json")


def p_hist(pid: str) -> str:
    return os.path.join(PUB, pid + ".history.jsonl")


def _replace_with_retry(src: str, dst: str, tries: int = 10, wait: float = 0.04) -> None:
    """Windows 上 os.replace 会因目标文件正被其他进程持有句柄而抛 PermissionError(WinError 32)。

    实测（2026-10-25）：本服务的同步器（同步.py）、索引刷新与端到端测试会同时读同一批
    json 快照，并发下必然撞上 —— 表现为该次上传直接 500 且落盘失败，日志里只有一条
    "另一个程序正在使用此文件"。这是 Windows 文件语义，不是逻辑错误，故用短退避重试。
    重试仍失败则抛出，由调用方如实返回错误 —— 绝不静默丢弃这次写入。
    """
    last: PermissionError | None = None
    for i in range(tries):
        try:
            os.replace(src, dst)
            return
        except PermissionError as e:
            last = e
            time.sleep(wait * (i + 1))
    try:
        os.remove(src)
    except OSError:
        pass
    if last is not None:
        raise last


def load_project(pid: str) -> dict | None:
    p = p_path(pid)
    if not os.path.exists(p):
        return None
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


def resolve_project_key(key: str) -> str:
    """把 id 或 public_slug 统一解析成 id。

    为什么需要：网页入口是 /p/{slug}，而 API 路径用的是 /api/public/projects/{id}。
    只认 id 会让按网页 slug 拼接口的读取方（外部 AI、脚本）拿到 404，
    属于「同一项目的两种写法只通一种」，不是设计意图。
    解析不到的 key 原样返回，交由调用方按 404 处理。
    """
    if not key:
        return key
    if os.path.exists(p_path(key)):
        return key
    for p in load_index().get("projects", []):
        if p.get("slug") == key or p.get("public_slug") == key:
            return p.get("id") or key
    return key


def load_index() -> dict:
    p = os.path.join(PUB, "index.json")
    if not os.path.exists(p):
        return {"projects": [], "updated_at": ""}
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {"projects": [], "updated_at": ""}


def rebuild_index() -> dict:
    items = []
    if os.path.isdir(PUB):
        for fn in sorted(os.listdir(PUB)):
            if not fn.endswith(".json") or fn in ("index.json",):
                continue
            pid = fn[:-5]
            if not ID_RE.match(pid):
                continue
            d = load_project(pid)
            if not d:
                continue
            items.append({
                "id": d.get("id", pid),
                "name": d.get("name", ""),
                "slug": d.get("public_slug", "") or pid,
                "goal_version": d.get("goal_version", ""),
                "roadmap_version": d.get("roadmap_version", ""),
                "revision": d.get("revision", 0),
                "overall": d.get("overall", 0),
                "current_stage": d.get("current_stage", 0),
                "updated_at": d.get("updated_at", ""),
                "last_verified_at": d.get("last_verified_at", ""),
            })
    items.sort(key=lambda x: str(x.get("updated_at", "")), reverse=True)
    idx = {"projects": items, "count": len(items), "updated_at": now_iso()}
    os.makedirs(PUB, exist_ok=True)
    tmp = os.path.join(PUB, "index.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(idx, f, ensure_ascii=False, indent=2)
    # 同一根因：并发读 index.json 时 os.replace 会抛 WinError 32（见 _replace_with_retry）
    _replace_with_retry(tmp, os.path.join(PUB, "index.json"))
    return idx


def sanitize(d: dict) -> dict:
    out = {}
    for k, v in d.items():
        lk = str(k).lower()
        if lk not in ALLOW_FIELDS:
            continue
        if any(p in lk for p in FORBID_PAT):
            continue
        out[k] = v
    return _scrub(out)


# ── 值级脱敏 ──────────────────────────────────────────────────────────
# 2026-10-25：字段白名单只防「键名」，防不住「内容」—— next_action 里
# 直接写着 I:\DSHHome\DSH-Desktop-Start.cmd，公开页就把它放出去了。
# 这里对**序列化后的值**再扫一遍：盘符/UNC 绝对路径收成「…\最后一段」
# （保留可读性，用户仍看得懂下一步要跑什么），凭据形态直接抹掉。
PATH_RE = re.compile(
    # 2026-10-25 实测踩坑：原式 `[A-Za-z]:[\\/]` 会把 https:// 里的 `s:/` 当成盘符，
    # 于是业务入口 URL 被抹成 `http…\douyin`，公开页上点不动。
    # 加负向前瞻 `(?<![A-Za-z])`：盘符前不能紧跟字母（C:\ 前是空格/开头 → 仍匹配；
    # https: 的 s 前是 p → 不匹配）。协议 URL 就此放行，绝对路径照旧收。
    r"(?<![A-Za-z])(?:[A-Za-z]:[\\/]|\\\\)[^\s\"'<>|,;)\]}]*")
BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]{8,}")
HEX32_RE = re.compile(r"\b[0-9a-fA-F]{32,}\b")
KEYVAL_RE = re.compile(r"(?i)\b(token|secret|password|passwd|apikey|api_key)\s*[=:]\s*\S+")


def _scrub_text(s: str) -> str:
    if not isinstance(s, str) or not s:
        return s
    s = PATH_RE.sub(lambda m: "…\\" + re.split(r"[\\/]", m.group(0).rstrip("\\/"))[-1], s)
    s = BEARER_RE.sub("Bearer <已隐藏>", s)
    s = KEYVAL_RE.sub(lambda m: m.group(1) + "=<已隐藏>", s)
    s = HEX32_RE.sub("<已隐藏>", s)
    return s


def _scrub(obj):
    if isinstance(obj, str):
        return _scrub_text(obj)
    if isinstance(obj, dict):
        return {k: _scrub(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_scrub(x) for x in obj]
    return obj


def freshness(d: dict) -> dict:
    """新鲜度判定：让消费方一眼看出「这是不是旧数据」。"""
    upd = d.get("updated_at") or ""
    age_h = None
    if upd:
        try:
            t = datetime.fromisoformat(upd)
            age_h = round((datetime.now() - t).total_seconds() / 3600, 1)
        except ValueError:
            age_h = None
    stale = age_h is None or age_h > 24
    return {
        "updated_at": upd,
        "age_hours": age_h,
        "stale": stale,
        "stale_reason": ("未取到更新时间" if age_h is None
                         else (f"已 {age_h} 小时未更新" if stale else None)),
    }


# ── 频率限制 ──────────────────────────────────────────────────────────

class Rate:
    def __init__(self):
        self.hits: dict = {}
        self.lock = threading.Lock()

    def allow(self, ip: str, kind: str, limit: int) -> bool:
        key = (ip, kind)
        t = time.time()
        with self.lock:
            arr = [x for x in self.hits.get(key, []) if t - x < RATE_WINDOW]
            if len(arr) >= limit:
                self.hits[key] = arr
                return False
            arr.append(t)
            self.hits[key] = arr
            return True


RATE = Rate()


# ── HTML ──────────────────────────────────────────────────────────────

CSS = """
:root{--bg:#0f1115;--card:#171a21;--fg:#e6e8ee;--dim:#9aa3b2;--line:#262b36;
--ok:#34d399;--warn:#fbbf24;--bad:#f87171;--acc:#60a5fa}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);
font:15px/1.65 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
.wrap{max-width:920px;margin:0 auto;padding:28px 20px 64px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:15px;margin:26px 0 10px;color:var(--acc);
letter-spacing:.02em}.muted{color:var(--dim);font-size:13px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;
padding:16px 18px;margin:12px 0}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px}
.kv{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px 12px}
.kv .k{font-size:12px;color:var(--dim)}.kv .v{font-size:17px;font-weight:600;margin-top:2px}
.stage{display:flex;gap:10px;align-items:flex-start;padding:9px 0;border-bottom:1px dashed var(--line)}
.stage:last-child{border-bottom:0}
.stage .n{width:24px;height:24px;flex:0 0 24px;border-radius:50%;background:#232835;
color:var(--dim);display:flex;align-items:center;justify-content:center;font-size:12px}
.stage.done .n{background:rgba(52,211,153,.18);color:var(--ok)}
.stage.cur .n{background:rgba(96,165,250,.2);color:var(--acc)}
.stage .t{flex:1}.stage .p{font-variant-numeric:tabular-nums;color:var(--dim);font-size:13px}
.bar{height:5px;background:#20242e;border-radius:3px;overflow:hidden;margin-top:6px}
.bar i{display:block;height:100%;background:linear-gradient(90deg,#3b82f6,#34d399)}
.tag{display:inline-block;font-size:12px;padding:1px 7px;border-radius:999px;
border:1px solid var(--line);color:var(--dim);margin-right:6px}
.tag.ok{color:var(--ok);border-color:rgba(52,211,153,.4)}
.tag.warn{color:var(--warn);border-color:rgba(251,191,36,.4)}
.tag.bad{color:var(--bad);border-color:rgba(248,113,113,.4)}
ul{margin:6px 0;padding-left:20px}li{margin:3px 0}
code{background:#20242e;padding:1px 5px;border-radius:4px;font-size:13px}
a{color:var(--acc);text-decoration:none}a:hover{text-decoration:underline}
pre{background:#12151c;border:1px solid var(--line);border-radius:8px;padding:12px;
overflow:auto;font-size:12.5px;max-height:420px}
"""


def esc(s) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def page(title: str, body: str) -> str:
    return (f"<!doctype html><html lang=zh-CN><head><meta charset=utf-8>"
            f"<meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<meta name=robots content='noindex,nofollow,noarchive,nosnippet'>"
            f"<meta name=googlebot content='noindex,nofollow,noarchive,nosnippet'>"
            f"<title>{esc(title)}</title><style>{CSS}</style></head>"
            f"<body><div class=wrap>{body}</div></body></html>")


def render_index(idx: dict) -> str:
    rows = ""
    for p in idx.get("projects", []):
        ov = p.get("overall") or 0
        rows += (f"<div class=card><a href='/p/{esc(p['slug'])}'><b>{esc(p['name'])}</b></a>"
                 f"<div class=muted>{esc(p['id'])} · 修订 r{esc(p['revision'])} · "
                 f"目标 {esc(p['goal_version'])} · 路线图 {esc(p['roadmap_version'])}"
                 f" · 更新 {esc(p['updated_at'])}</div>"
                 f"<div class=bar><i style='width:{float(ov or 0):.1f}%'></i></div>"
                 f"<div class=muted>整体 {float(ov or 0):.1f}%</div></div>")
    if not rows:
        rows = "<div class=card>暂无公开项目。</div>"
    return page("项目导航 · 全部项目",
                f"<h1>项目导航</h1><div class=muted>公开只读视图 · "
                f"生成于 {esc(idx.get('updated_at',''))}</div>{rows}"
                f"<h2>接口</h2><div class=card><code>GET /api/public/projects</code><br>"
                f"<code>GET /api/public/projects/{{id}}</code><br>"
                f"<code>GET /api/public/projects/{{id}}/roadmap</code><br>"
                f"<code>GET /api/public/projects/{{id}}/status</code><br>"
                f"<code>GET /api/public/projects/{{id}}/history</code><br>"
                f"<code>GET /api/public/projects/{{id}}/digest</code></div>")


def render_changesets(data: dict, pid: str = "") -> str:
    """变更提案只读列表。

    2026-11-01 新增：此前 changeset 只能写进 graph.db，9180 上没有出口，
    "必须人工批准"实际无法执行。本页只读 —— 批准动作走
    POST /api/nav/changeset/decide，且要求逐字确认串，不在网页里一键完成。
    """
    bs = data.get("by_status") or {}
    items = data.get("items") or []
    chips = "".join(
        f"<span class=tag>{esc(k)} {int(bs.get(k, 0) or 0)}</span> " for k in
        ("open", "pending", "needs_confirm", "applied", "rejected", "failed"))
    rows = ""
    for c in items:
        st = c.get("status") or ""
        cls = "bad" if st in ("rejected", "failed") else ("ok" if st == "applied" else "warn")
        dec = c.get("decided_at") or "—"
        link = f"/changesets?id={esc(c.get('id'))}"
        rows += (f"<tr>"
                 f"<td><a href='{link}'><code>{esc(c.get('id'))}</code></a></td>"
                 f"<td>{esc(c.get('project_id'))}</td>"
                 f"<td>{esc(c.get('kind'))}</td>"
                 f"<td>{esc(c.get('risk'))}</td>"
                 f"<td><span class='tag {cls}'>{esc(st)}</span></td>"
                 f"<td>{esc((c.get('summary') or '')[:200])}</td>"
                 f"<td class=muted>{esc(c.get('created_at'))}</td>"
                 f"<td class=muted>{esc(dec)}</td></tr>")
    if not rows:
        rows = "<tr><td colspan=8 class=muted>没有匹配的变更提案。</td></tr>"
    body = (f"<style>.tbl{{width:100%;border-collapse:collapse;font-size:13px}}"
            f".tbl th,.tbl td{{border-bottom:1px solid #e5e7eb;padding:6px 8px;"
            f"text-align:left;vertical-align:top}}"
            f".tbl th{{background:#f8fafc;font-weight:600;white-space:nowrap}}"
            f".pre{{background:#0f172a;color:#e2e8f0;padding:10px;border-radius:6px;"
            f"overflow:auto;max-height:420px;font-size:12px;white-space:pre-wrap}}"
            f".tag.warn{{background:#fef3c7;color:#92400e}}</style>"
            f"<h1>变更提案 · changesets</h1>"
            f"<div class=muted>只读视图 · "
            f"{'项目 ' + esc(pid) if pid else '全部项目'} · 共 {len(items)} 条</div>"
            f"<div class=card>{chips}</div>"
            f"<div class=card style='overflow:auto'><table class=tbl>"
            f"<tr><th>id</th><th>项目</th><th>类型</th><th>风险</th><th>状态</th>"
            f"<th>摘要</th><th>提出</th><th>裁决</th></tr>{rows}</table></div>"
            f"<div class=muted>批准/驳回不在本页完成："
            f"<code>POST /api/nav/changeset/decide</code> 需要逐字确认串"
            f"「批准 &lt;id&gt;」/「驳回 &lt;id&gt;」，且只改提案行、不动项目主线。</div>")
    return page("项目导航 · 变更提案", body)


def render_changeset_one(d: dict) -> str:
    c = d.get("changeset") or {}
    def block(v):
        if v is None:
            return "<div class=muted>（空）</div>"
        if isinstance(v, (dict, list)):
            return f"<pre class=pre>{esc(json.dumps(v, ensure_ascii=False, indent=2))}</pre>"
        return f"<pre class=pre>{esc(v)}</pre>"
    return page("变更提案 · " + str(c.get("id", "")),
                f"<h1>变更提案 {esc(c.get('id'))}</h1>"
                f"<div class=card><b>状态</b> {esc(c.get('status'))} · "
                f"<b>项目</b> {esc(c.get('project_id'))} · "
                f"<b>类型</b> {esc(c.get('kind'))} · "
                f"<b>风险</b> {esc(c.get('risk'))}<br>"
                f"<b>提出</b> {esc(c.get('created_at'))} · "
                f"<b>裁决</b> {esc(c.get('decided_at') or '—')}<br>"
                f"<b>摘要</b> {esc(c.get('summary'))}<br>"
                f"<b>理由</b> {esc(c.get('reason') or '—')}</div>"
                f"<h2>变更明细 detail</h2>{block(c.get('detail'))}"
                f"<h2>证据 evidence</h2>{block(c.get('evidence'))}"
                f"<div class=muted><a href='/changesets'>← 返回列表</a></div>")


def render_project(d: dict) -> str:
    fr = freshness(d)
    stale_tag = (f"<span class='tag bad'>数据陈旧 · {esc(fr['stale_reason'])}</span>"
                 if fr["stale"] else "<span class='tag ok'>数据新鲜</span>")
    stages = d.get("stage_plan") or []
    cur = int(d.get("current_stage") or 0)
    sh = ""
    for i, s in enumerate(stages):
        pct = float(s.get("pct") or 0)
        cls = "done" if pct >= 99.9 else ("cur" if i == cur else "")
        sh += (f"<div class='stage {cls}'><div class=n>{i+1}</div><div class=t>"
               f"<div><b>{esc(s.get('name',''))}</b> "
               f"<span class=muted>{esc(s.get('cond',''))[:120]}</span></div>"
               f"<div class=bar><i style='width:{pct:.1f}%'></i></div></div>"
               f"<div class=p>{pct:.0f}%</div></div>")
    def listify(v, empty="无"):
        if not v:
            return f"<div class=muted>{empty}</div>"
        if isinstance(v, str):
            return f"<div class=card>{esc(v)}</div>"
        if isinstance(v, dict):
            v = [f"{k}：{val}" for k, val in v.items()]
        return "<ul>" + "".join(f"<li>{esc(x)}</li>" for x in v) + "</ul>"

    ev = d.get("evidence_summary") or {}
    evh = ""
    if isinstance(ev, dict) and ev:
        evh = "<div class=grid>" + "".join(
            f"<div class=kv><div class=k>{esc(k)}</div><div class=v>{esc(v)}</div></div>"
            for k, v in ev.items()) + "</div>"
    elif isinstance(ev, list) and ev:
        evh = "<ul>" + "".join(f"<li>{esc(x)}</li>" for x in ev) + "</ul>"
    else:
        evh = "<div class=muted>尚无验证证据记录（未验证不等于通过）</div>"

    tasks = d.get("tasks_brief") or []
    th = ""
    if tasks:
        th = "<ul>" + "".join(
            f"<li><span class='tag'>{esc(t.get('status',''))}</span>"
            f"{esc(t.get('title',''))}"
            + (f" <span class='tag bad'>阻塞：{esc(t.get('blocked'))}</span>" if t.get("blocked") else "")
            + "</li>" for t in tasks[:40]) + "</ul>"
    else:
        th = "<div class=muted>尚未挂接任务</div>"

    # 业务入口：让统一门户能直接进真实业务页面，而不只是文档与 JSON 接口。
    # 数据来自 projects.architecture.biz_entry（随快照同步进 public JSON）。
    # 为空时不渲染 —— 未接入业务页面的项目，页面与改动前完全一致。
    _arch = d.get("architecture")
    _arch = _arch if isinstance(_arch, dict) else {}
    biz_url = str(_arch.get("biz_entry") or "").strip()
    biz_name = str(_arch.get("biz_name") or "业务主界面").strip()
    biz_note = str(_arch.get("biz_note") or "").strip()
    bizh = ""
    if biz_url:
        bizh = (f"<h2>业务入口</h2>"
                f"<div class=card style='border-color:rgba(96,165,250,.55)'>"
                f"<a href='{esc(biz_url)}' target='_blank' rel='noopener'>"
                f"<b>▶ {esc(biz_name)}</b></a>"
                f"<div class=muted style='margin-top:6px;font-size:13px'>{esc(biz_url)}</div>"
                + (f"<div class=muted style='margin-top:2px;font-size:13px'>{esc(biz_note)}</div>"
                   if biz_note else "")
                + f"</div>")

    body = f"""
<h1>{esc(d.get('name',''))}</h1>
<div class=muted>{esc(d.get('id',''))} · 目标 {esc(d.get('goal_version',''))}
 · 路线图 {esc(d.get('roadmap_version',''))} · 修订 r{esc(d.get('revision',0))}{' · ' + stale_tag}</div>
{bizh}
<h2>动态导航视图</h2>
<div class=card><a href="/ui/a"><b>方案 A · 纵向主线</b></a> —— 目标、锁定状态、当前阶段、
整体进度、阻塞与偏航、完整阶段主线，一屏纵向读完<br>
<a href="/ui/b"><b>方案 B · Flow 图谱</b></a> —— 阶段与任务的关系图，可缩放/平移/拖拽，
点节点看详情与验收证据</div>

<h2>JSON 接口</h2>
<div class=card><a href="/api/public/projects/{esc(d.get('id',''))}">项目概览</a> ·
<a href="/api/public/projects/{esc(d.get('id',''))}/roadmap">路线图</a> ·
<a href="/api/public/projects/{esc(d.get('id',''))}/status">状态</a> ·
<a href="/api/public/projects/{esc(d.get('id',''))}/history">历史</a> ·
<a href="/api/public/projects/{esc(d.get('id',''))}/digest">精简摘要</a></div>

<h2>最终目标</h2><div class=card>{esc(d.get('goal',''))}</div>

<h2>进度</h2>
<div class=grid>
<div class=kv><div class=k>整体完成度</div><div class=v>{float(d.get('overall') or 0):.1f}%</div></div>
<div class=kv><div class=k>当前阶段</div><div class=v>第 {cur+1} 阶段</div></div>
<div class=kv><div class=k>任务数</div><div class=v>{esc(d.get('tasks_total',0))}</div></div>
<div class=kv><div class=k>待人工确认</div><div class=v>{esc(d.get('tasks_pending_confirm',0))}</div></div>
<div class=kv><div class=k>最近更新</div><div class=v style="font-size:14px">{esc(d.get('updated_at',''))}</div></div>
<div class=kv><div class=k>最近验证</div><div class=v style="font-size:14px">{esc(d.get('last_verified_at') or '未验证')}</div></div>
</div>

<h2>阶段路线图</h2><div class=card>{sh or '<div class=muted>未设置</div>'}</div>

<h2>下一步行动</h2>{listify(d.get('next_action'), '未指定')}

<h2>阻塞事项</h2>{listify(d.get('blockers'), '无阻塞')}

<h2>待决策事项</h2>{listify(d.get('pending_decisions'), '无待决')}

<h2>验证证据</h2><div class=card>{evh}</div>

<h2>任务清单（前 40 条）</h2><div class=card>{th}</div>

<h2>验收条件</h2>{listify(d.get('success_criteria'))}

<h2>明确不做</h2>{listify(d.get('forbidden_scope'))}

<h2>变更提案</h2><div class=card>
<a href='/changesets?project_id={esc(d.get('id',''))}'>查看本项目全部 changeset</a>
<span class=muted>　　只读；批准需另走 POST /api/nav/changeset/decide（逐字确认串）</span></div>
"""
    return page(f"{d.get('name','')} · 项目导航", body)


BRIEF_SCHEMA_VERSION = "1.0"
STALE_AFTER_SECONDS = 900


def _source_state(pid: str) -> dict:
    """从 graph.db 取**源头**修订号与心跳。取不到就如实返 None，绝不编。"""
    out = {"source_revision": None, "source_updated_at": None,
           "heartbeat_at": None, "read_error": None}
    try:
        import 导航库 as NL  # 局部导入：不为这一个接口给 9180 加启动期硬依赖
        con = NL.connect()
        try:
            row = con.execute("SELECT revision, updated_at FROM projects"
                              " WHERE id=? AND is_deleted=0", (pid,)).fetchone()
            if row:
                out["source_revision"] = int(row["revision"] or 0)
                out["source_updated_at"] = row["updated_at"] or None
            hb = con.execute("SELECT MAX(created_at) FROM sync_log"
                             " WHERE project_id=? AND ok=1", (pid,)).fetchone()
            out["heartbeat_at"] = (hb[0] if hb else None) or None
        finally:
            con.close()
    except Exception as e:  # noqa: BLE001
        out["read_error"] = repr(e)[:200]
    return out


def build_brief(pid: str, d: dict) -> dict:
    """P0-B 活快照（2026-10-31）：一次 fetch 拿到
    「目标 / 路线 / 当前主线 / 实际成果 / 证据 / 阻塞 / 偏航 / 新鲜度」。

    数据只有两处来源：① 9180 已发布的快照 d（业务面）；② graph.db 的修订号与心跳（对账面）。
    **取不到的值一律 null** —— 不编进度、不编支线、不编证据；没有支线就是空数组。
    """
    stages = d.get("stage_plan") or []
    if isinstance(stages, str):
        try:
            stages = json.loads(stages)
        except ValueError:
            stages = []
    if not isinstance(stages, list):
        stages = []

    cur_i = d.get("current_stage")
    cur_i = cur_i if isinstance(cur_i, int) else None
    cur_stage = None
    if cur_i is not None and 0 <= cur_i < len(stages) and isinstance(stages[cur_i], dict):
        cur_stage = stages[cur_i]
    # ⚠ current_stage 在本库里是 **0 基下标**（实测 p-b0e5dcc0：current_stage=2
    #   → stage_plan[2]「实现对话级 DSH 导航插件」85%）。阶段对象自带 no 时以它为准。
    stage_id = None
    if cur_stage is not None:
        stage_id = cur_stage.get("no", (cur_i + 1) if cur_i is not None else None)

    src = _source_state(pid)
    pub_rev = int(d.get("revision") or 0)

    # ── 新鲜度：区分"业务更新时间"和"心跳" ───────────────────────────
    # 任务书§6.1 明令不许拿心跳冒充业务进度时间，所以两者分开给、分别解释。
    pub_at = d.get("updated_at") or ""
    age_s = None
    if pub_at:
        try:
            age_s = int((datetime.now() - datetime.fromisoformat(pub_at)).total_seconds())
        except ValueError:
            age_s = None
    sync_err = None
    if src.get("read_error"):
        sync_err = "读不到本地源头库，无法对账：" + src["read_error"]
    elif src["source_revision"] is not None and src["source_revision"] != pub_rev:
        sync_err = f"本地 r{src['source_revision']} ≠ 公网 r{pub_rev}（尚未同步）"
    is_stale = bool(sync_err) or age_s is None or age_s > STALE_AFTER_SECONDS

    acceptance = []
    sc = (d.get("success_criteria") or "").strip()
    if sc:
        acceptance = [x.strip(" ;；。,") for x in re.split(r"[\r\n]+", sc) if x.strip()]

    branches = []
    for st in stages:
        if not isinstance(st, dict):
            continue
        for b in (st.get("branches") or []):
            if isinstance(b, dict):
                branches.append({"stage": st.get("no"), "name": b.get("name"),
                                 "brief": b.get("brief"), "pct": b.get("pct")})

    return {
        "schema_version": BRIEF_SCHEMA_VERSION,
        "project": {
            "id": d.get("id") or pid,
            "name": d.get("name") or "",
            # 有路线图才敢说它在推进；没有就是 null，不硬贴 ACTIVE
            "status": "ACTIVE" if stages else None,
            "slug": d.get("public_slug") or None,
        },
        "goal": {
            "text": d.get("goal") or None,
            "version": d.get("goal_version") or None,
            "acceptance": acceptance,
        },
        "roadmap": {
            "version": d.get("roadmap_version") or None,
            "stages": stages,
        },
        "focus": {
            "stage_id": stage_id,
            "stage_name": (cur_stage or {}).get("name"),
            "stage_pct": (cur_stage or {}).get("pct"),
            "overall": d.get("overall"),
            "critical_next_action": d.get("next_action") or None,
            # why = 这一阶段的验收条件（做完它要满足什么），不是编的"目的"
            "why": (cur_stage or {}).get("cond"),
        },
        "branches": branches,
        "recent_work": d.get("recent_work") or [],
        "blockers": d.get("blockers") or [],
        "drift": d.get("drift") or {"detected": None, "reason": None,
                                    "recommended_action": None,
                                    "basis": {"note": "该快照未携带偏航信号"}},
        "decisions_required": d.get("pending_decisions") or [],
        "evidence_index": d.get("evidence_index") or [],
        "versions": {
            "goal": d.get("goal_version") or None,
            "roadmap": d.get("roadmap_version") or None,
            "revision": pub_rev,
            "source_revision": src["source_revision"],
            "history_url": f"/api/public/projects/{pid}/history",
        },
        "freshness": {
            "source_revision": src["source_revision"],
            "published_revision": pub_rev,
            "source_updated_at": src["source_updated_at"],
            "published_at": pub_at or None,
            "heartbeat_at": src["heartbeat_at"],        # = 最近一次成功推送时间
            "stale_after_seconds": STALE_AFTER_SECONDS,
            "is_stale": is_stale,
            "age_seconds": age_s,
            "sync_error": sync_err,
        },
        "ai_readme": {
            "protocol_version": BRIEF_SCHEMA_VERSION,
            "instructions_url": PROTOCOL_URL or "",
        },
    }


def render_digest(d: dict) -> str:
    """给读不了网页的模型用的纯文本摘要。"""
    fr = freshness(d)
    stages = d.get("stage_plan") or []
    cur = int(d.get("current_stage") or 0)
    lines = [
        f"# {d.get('name','')}（{d.get('id','')}）",
        f"目标版本 {d.get('goal_version')} · 路线图版本 {d.get('roadmap_version')} "
        f"· 修订 r{d.get('revision')} · 更新 {d.get('updated_at')}"
        + (" ⚠️ 数据陈旧：" + str(fr["stale_reason"]) if fr["stale"] else ""),
        "",
        "## 最终目标",
        str(d.get("goal", "")),
        "",
        f"## 当前进度：整体 {float(d.get('overall') or 0):.1f}%，处于第 {cur+1}/{len(stages)} 阶段",
    ]
    for i, s in enumerate(stages):
        mark = "✔" if float(s.get("pct") or 0) >= 99.9 else ("→" if i == cur else "·")
        lines.append(f"  {mark} {i+1}. {s.get('name','')} {float(s.get('pct') or 0):.0f}%"
                     + (f"（完成条件：{s.get('cond','')}）" if s.get("cond") else ""))
    lines += ["", "## 下一步", str(d.get("next_action") or "未指定")]
    bl = d.get("blockers") or []
    lines += ["", "## 阻塞"] + ([f"- {x}" for x in bl] if isinstance(bl, list) else [f"- {bl}"])
    pd = d.get("pending_decisions") or []
    lines += ["", "## 待决策"] + ([f"- {x}" for x in pd] if isinstance(pd, list) else [f"- {pd}"])
    ev = d.get("evidence_summary") or {}
    lines += ["", "## 验证证据"]
    if isinstance(ev, dict) and ev:
        lines += [f"- {k}: {v}" for k, v in ev.items()]
    else:
        lines.append("- 尚无硬证据；未验证 ≠ 通过")
    lines += ["", "## 验收条件", str(d.get("success_criteria") or "")]
    lines += ["", "## 明确不做", str(d.get("forbidden_scope") or "")]
    # ── 导航校准提醒（给读这份摘要的外部 AI）──────────────────────────
    # 这是「提示词层」的提醒，不是能强制约束外部 AI 的底层机制：
    # 对方只有真的读到这段文字才起作用；不读就无效。措辞不得声称具备强制力。
    lines += [
        "",
        "## 导航校准提醒（给外部审核方 / ChatGPT）",
        "1. 先核对本文开头的 project_id、目标版本、路线图版本、修订号、更新时间；"
        "若与你手上那份不一致，说明你读的是旧快照，请重新拉取，不要用旧数据下结论。",
        "2. 进度只认本文与资料索引里的报告；不要用历史聊天的完成率替代当前 revision。",
        "3. 区分四种状态：DSH 自述完成 ≠ 有运行证据 ≠ 测试通过 ≠ 用户验收通过。",
        "4. 发现偏航先写依据（对比锁定目标哪一条），不要直接改正式目标或路线图；"
        "目标与路线变更须用户明确批准。",
        "5. 下发下一步任务书前先查「待决策」「阻塞」两节，避免重复已完成的功能。",
        f"6. 协作协议全文：{PROTOCOL_URL}",
    ]
    lines += ["", f"（快照生成时间 {d.get('generated_at','')}；本摘要不含内部路径与密钥）"]
    return "\n".join(lines)


# ── HTTP ──────────────────────────────────────────────────────────────

class H(BaseHTTPRequestHandler):
    server_version = "ProjectNav/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # 静音默认 stderr，改写自己的日志
        pass

    # ── 全站反搜索引擎索引（2026-10-29 新增）──────────────────────────
    # 为什么挂在 end_headers 而不是逐个分支加：所有响应路径（_send / _serve_ui /
    # 上货台反代 / 抖音反代 / 注册表反代 / 301 跳转 / 404）最终都走这里，一处覆盖全站，
    # 将来新加的前缀也不会漏。
    # 两层分工：
    #   · robots.txt  Disallow: /  → 劝守规矩的爬虫连抓都别抓（新域名最有效）
    #   · X-Robots-Tag noindex     → 万一被抓到，明令不许进索引、不留快照、不出摘要
    # 只靠 robots.txt 时，Google 可能以「无摘要」形式收录 URL；只靠 noindex 时，
    # 爬虫仍会反复抓全站。两层叠起来才同时解决这两件事。
    ROBOTS_TAG = ("noindex, noarchive, nosnippet, "
                  "noimageindex, notranslate")

    def end_headers(self):
        try:
            self.send_header("x-robots-tag", self.ROBOTS_TAG)
        except Exception:  # noqa: BLE001
            pass
        super().end_headers()

    # ---- helpers ----
    def _send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8",
              extra: dict | None = None):
        self.send_response(code)
        self.send_header("content-type", ctype)
        self.send_header("content-length", str(len(body)))
        self.send_header("cache-control", "no-store")
        self.send_header("x-content-type-options", "nosniff")
        self.send_header("referrer-policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    # ── 导航可视化原型（web/dist 静态资源） ───────────────────────
    # /ui  /ui/  /ui/a  /ui/b  → dist/index.html（SPA：前端按路径选视图）
    # /ui/assets/<file>        → dist/assets/<file>
    UI_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web", "dist")
    _UI_MIME = {
        ".html": "text/html; charset=utf-8",
        ".js": "text/javascript; charset=utf-8",
        ".mjs": "text/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".json": "application/json; charset=utf-8",
        ".svg": "image/svg+xml",
        ".ico": "image/x-icon",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".webp": "image/webp",
        ".woff2": "font/woff2",
        ".map": "application/json; charset=utf-8",
    }

    def _serve_ui(self, rel: str):
        import posixpath
        root = os.path.abspath(self.UI_DIR)
        rel = posixpath.normpath("/" + (rel or "")).lstrip("/")   # 归一化，先吃掉 ../
        full = os.path.abspath(os.path.join(root, rel)) if rel else os.path.join(root, "index.html")
        # 目录穿越兜底：解析后的绝对路径必须仍在 dist 内
        if not (full == root or full.startswith(root + os.sep)):
            log(f"UI-TRAVERSAL-DENY {self._ip()} {self.path}")
            return self._html(404, page("404", "<h1>资源不存在</h1>"))
        if not os.path.isfile(full):
            # SPA 兜底：未知的 /ui/xxx 一律回 index.html
            full = os.path.join(root, "index.html")
        if not os.path.isfile(full):
            return self._html(404, page("404", "<h1>导航界面尚未构建</h1>"
                                                 "<div class=muted>请先在 项目导航/web 执行 vite build</div>"))
        ext = os.path.splitext(full)[1].lower()
        ctype = self._UI_MIME.get(ext, "application/octet-stream")
        with open(full, "rb") as f:
            body = f.read()
        is_asset = "/assets/" in full.replace("\\", "/")
        self.send_response(200)
        self.send_header("content-type", ctype)
        self.send_header("content-length", str(len(body)))
        # assets 文件名带内容哈希 → 可长缓存；index.html 必须每次校验
        self.send_header("cache-control",
                         "public, max-age=31536000, immutable" if is_asset else "no-store")
        self.send_header("x-content-type-options", "nosniff")
        self.send_header("referrer-policy", "no-referrer")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    # ── 上货台业务入口反代（2026-10-25 新增）────────────────────────
    # 为什么这样接：运营域名 nav.* 已由 cloudflared 隧道打到本机 9180，
    # 上货台的 Web 服务（上货台\web_diag\webapp.py）监听本机 9186。
    # 与其再开一条隧道/再配一层 DNS，不如在本服务上加一个前缀，复用现有通道。
    #
    # 三条约束：
    #   ① 上游写死 127.0.0.1:9186，不做「任意 URL 转发」，避免变成开放代理
    #   ② 认证由上游负责（上货台自己的令牌），本层只透传 ?t= 与 Cookie
    #   ③ 前端已改成相对路径（api/xxx），所以这里不需要重写 HTML
    SHT_UPSTREAM = ("127.0.0.1", 9186)
    SHT_PREFIX = "/shanghuotai"

    def _proxy_shanghuotai(self, sub: str, query: str = "", body: bytes | None = None):
        import http.client as _http
        up_host, up_port = self.SHT_UPSTREAM
        path = "/" + (sub or "")
        if query:
            path += "?" + query
        try:
            conn = _http.HTTPConnection(up_host, up_port, timeout=240)
            hdrs = {"Host": "%s:%d" % (up_host, up_port)}
            for k in ("Accept", "Accept-Language", "Content-Type", "Cookie",
                      "X-Token", "Range", "If-None-Match"):
                v = self.headers.get(k)
                if v:
                    hdrs[k] = v
            # 浏览器点一次性链接时令牌在 query 上，转成上游认的头
            qs = parse_qs(query or "")
            if qs.get("t") and "X-Token" not in hdrs:
                hdrs["X-Token"] = qs["t"][0]
            if body:
                hdrs["Content-Length"] = str(len(body))
            conn.request(self.command, path, body=body, headers=hdrs)
            r = conn.getresponse()
            data = r.read()
            self.send_response(r.status)
            for k, v in r.getheaders():
                if k.lower() in ("transfer-encoding", "connection",
                                 "content-length", "content-encoding"):
                    continue
                self.send_header(k, v)
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)
            conn.close()
        except Exception as e:  # noqa: BLE001
            log(f"SHT-PROXY-ERR {self._ip()} {path} {type(e).__name__}: {e}")
            return self._json(502, {
                "ok": False,
                "error": "上货台后端不可达",
                "upstream": "%s:%d" % (up_host, up_port),
                "detail": f"{type(e).__name__}: {e}",
                "hint": "确认 上货台\\web_diag\\webapp.py 在跑（SHT_WEB_PORT=9186）",
            })

    # ── 抖音知识库业务入口反代（2026-10-25 新增）────────────────────
    # 与上货台同一模式：复用 nav.* 这条已通的隧道，不再多配 DNS。
    # 差别：抖音已有独立域名 douyin.1319766413.lifestyle（独立 ingress），
    #      本层只是「从统一门户也能进」，两者并存，互不影响。
    # 路径同名（/douyin、/douyin/*、/api/douyin/*）⇒ 不需要重写任何路径。
    # 安全：上游 9123 按 CF 头判内外（_via_edge）；本层原样透传 CF-Connecting-IP
    #      与 CF-Ray ⇒ 上游仍判为外部 ⇒ 只读闸门照常生效，不会因多一层而放宽。
    DY_UPSTREAM = ("127.0.0.1", 9123)

    def _proxy_douyin(self, path: str, query: str = "", body: bytes | None = None):
        import http.client as _http
        up_host, up_port = self.DY_UPSTREAM
        full = "/" + path.lstrip("/")
        if query:
            full += "?" + query
        try:
            conn = _http.HTTPConnection(up_host, up_port, timeout=120)
            hdrs = {"Host": "%s:%d" % (up_host, up_port)}
            for k in ("Accept", "Accept-Language", "Content-Type", "Cookie", "Range",
                      "If-None-Match", "Referer", "User-Agent",
                      "CF-Connecting-IP", "CF-Ray", "CF-Visitor", "X-Forwarded-For"):
                v = self.headers.get(k)
                if v:
                    hdrs[k] = v
            if body:
                hdrs["Content-Length"] = str(len(body))
            conn.request(self.command, full, body=body, headers=hdrs)
            r = conn.getresponse()
            data = r.read()
            self.send_response(r.status)
            for k, v in r.getheaders():
                if k.lower() in ("transfer-encoding", "connection",
                                 "content-length", "content-encoding"):
                    continue
                self.send_header(k, v)
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)
            conn.close()
        except Exception as e:  # noqa: BLE001
            log(f"DY-PROXY-ERR {self._ip()} {full} {type(e).__name__}: {e}")
            return self._json(502, {
                "ok": False,
                "error": "抖音工位后端不可达",
                "upstream": "%s:%d" % (up_host, up_port),
                "detail": f"{type(e).__name__}: {e}",
                "hint": "确认 重建车间\\抖音工位服务.py 在跑（端口 9123）",
            })

    # ── 9181 工作台原型（反代到本机 19181，2026-10-28 新增）──────────
    # 需求：把 http://127.0.0.1:19181/ 这份静态原型（写作工作台新版界面）
    # 挂到公网 nav.* 上，让第三方 AI 能直接读结构，不必靠截图。
    # 与上货台/抖音同一模式：复用已通的 cloudflared 隧道，不加 DNS、不加隧道。
    # 之所以能直接前缀化而不重写 HTML：index.html 全部引用都是相对路径
    # （app.css / data.js / app.js），浏览器会带上前缀 ⇒ 无需改写。
    PROTO_UPSTREAM = ("127.0.0.1", 19181)
    PROTO_PREFIX = "/proto"

    # 给外部 AI 评审用的读法说明（服务端内联，不往原型目录里塞文件，
    # 因为那个目录是主人正在编辑的工作台原型，保持干净）。
    PROTO_LLMS = """# 写作工作台原型（9181 · 新版界面）

这是什么：本机 19181 端口上的静态原型，用来说明「写作工作台」新版界面的信息架构与
交互方式。它不是可运行的产品：没有后端、没有数据库，全部数据都在 data.js 里。

入口：https://nav.1319766413.lifestyle/proto/
本说明：https://nav.1319766413.lifestyle/proto/llms.txt

## 文件与职责

- index.html  约 4.8 KB  三栏骨架。容器 id 一览：
  topbar（顶栏：统计 #topStats、AI 工具、导出 #btnExportTop、模型设置 #btnModelTop）；
  col-left（左栏：书目列表 #bookList、#leftMeta）；
  col-mid（中栏：页签轨道 #tabs、页面容器 #pages）；
  col-right（右栏：属性面板 #colRight / #rightBody）。
- app.js      约 64 KB   渲染与交互：页签切换、卡片、面板、各触发器。
- data.js     约 18 KB   数据层。每条数据显式标注 REAL（取自本机真实文件）或
  MOCK（演示用假数据，界面上带「MOCK」徽章）。文件顶部注释列明真实来源。
- app.css     约 36 KB   样式与布局。

## 建议的阅读顺序（给 AI 评审）

1. index.html —— 先拿到布局骨架与容器 id。
2. data.js 顶部注释 —— 那里写明真实数据来源与字段含义。
3. app.js 里 id 与容器的绑定 —— 得知每个区块实际渲染什么。
4. data.js 中标 MOCK 的段是演示值，不要当成真实业务数据引用。

## 请注意

- 没有可调用的 API。页面里出现的 /api/xxx 是「建议接口」文字，不是可用接口。
- MOCK 数值只用于演示版式，不可当作真实统计。
- 公网只读、无鉴权；本机原始地址 http://127.0.0.1:19181/

## 版本

由「项目导航」9180 以 /proto 前缀反代到 19181，随原型文件更新即时生效
（无缓存：反代层把上游 Cache-Control 原样透传）。
"""

    # ── 公网前缀路由注册表（2026-10-28 新增）─────────────────────────
    # 目的：把本机任意端口挂到 nav.* 的公网前缀下，供自己或第三方 AI 直接读结构。
    # 为什么是「文件 + 每请求热读」而不是写死常量：本 9180 实例常驻在 session 0，
    # 普通 taskkill 拿不到权限，改代码就得借 SYSTEM 计划任务重启；把路由放进文件后，
    # 加一条前缀只是写一行 JSON，**完全不碰进程**。
    # 安全边界：上游 host 只接受回环地址，不做「任意 URL 转发」，不会变成开放代理。
    # 注：下方 PROTO_* 常量与 _proxy_proto 已由本注册表接管（proto 条目在 JSON 里），
    # 保留为死代码，待下次清理时一并删除。
    PP_FILE = os.path.join(HERE, "公网前缀.json")
    PP_RESERVED = {
        "api", "ui", "p", "ping", "health", "docs", "static", "assets",
        "douyin", "shanghuotai", "_pub", "favicon.ico",
    }
    _pp_cache = {"mtime": 0.0, "map": {}}

    @classmethod
    def _pp_load(cls) -> dict:
        """热读前缀注册表。任何异常都退回空表——宁可不服务，也不乱转发。"""
        try:
            st = os.stat(cls.PP_FILE)
        except OSError:
            return {}
        if st.st_mtime == cls._pp_cache["mtime"]:
            return cls._pp_cache["map"]
        try:
            with open(cls.PP_FILE, "r", encoding="utf-8") as f:
                raw = json.load(f)
            out = {}
            for k, v in (raw.get("prefixes") or {}).items():
                if not isinstance(v, dict) or not v.get("enabled", True):
                    continue
                try:
                    port = int(v.get("port"))
                except (TypeError, ValueError):
                    continue
                host = str(v.get("upstream_host") or "127.0.0.1")
                if host not in ("127.0.0.1", "::1", "localhost"):
                    log(f"PP-SKIP {k}: 上游不是回环地址({host})")
                    continue
                if not (1 <= port <= 65535):
                    continue
                out[str(k).strip("/").lower()] = {
                    "port": port, "host": host,
                    "title": str(v.get("title") or ""),
                    "notes": str(v.get("notes") or ""),
                    "llms": v.get("llms"),
                }
            cls._pp_cache = {"mtime": st.st_mtime, "map": out}
            return out
        except Exception as e:  # noqa: BLE001
            log(f"PP-LOAD-ERR {type(e).__name__}: {e}")
            return cls._pp_cache["map"]

    def _pp_base(self) -> str:
        dom = ""
        try:
            dom = (self.server.cfg or {}).get("domain") or ""  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            dom = ""
        return "https://" + (dom or "nav.1319766413.lifestyle")

    def _pp_llms(self, pre: str, rec: dict) -> str:
        """给外部 AI 的读法说明。

        优先级（重要）：① 上游自己的 /llms.txt（200 且非空）→ ② 注册表里填的 llms
        → ③ 按模板生成。
        上游优先是必须的：说明书类站点自带 llms.txt，用模板盖掉会让外部 AI
        读到一份"端口介绍"而不是真正的系统总纲。
        """
        # ① 上游优先
        try:
            import http.client as _http
            c = _http.HTTPConnection(rec["host"], rec["port"], timeout=2.0)
            c.request("GET", "/llms.txt")
            r = c.getresponse()
            body = r.read()
            c.close()
            if r.status == 200 and len(body) > 40:
                txt = body.decode("utf-8", "replace")
                # 有些上游是 SPA（Vite/Vue dev server）：对任何路径都回 index.html。
                # 那不是说明书，当成 llms.txt 会让外部 AI 读到一坨 HTML。
                # 判据只看开头是不是标记语言，不做内容猜测。
                _h = txt.lstrip()[:200].lower()
                if not (_h.startswith("<!doctype") or _h.startswith("<html")
                        or _h.startswith("<?xml") or "<head" in _h):
                    return txt
        except Exception:  # noqa: BLE001
            pass
        # ② 注册表里显式填的
        if isinstance(rec.get("llms"), str) and rec["llms"].strip():
            return rec["llms"]
        # ③ 模板
        base = self._pp_base()
        return (
            f"# {rec['title'] or ('本机 %d 端口' % rec['port'])}\n\n"
            f"这是什么：本机 127.0.0.1:{rec['port']} 上的服务，经项目导航 9180 以 /{pre}\n"
            f"前缀反代到公网，供人或第三方 AI 直接读取，不必靠截图。\n\n"
            f"入口：{base}/{pre}/\n"
            f"本说明：{base}/{pre}/llms.txt\n"
            f"本机原始地址：http://127.0.0.1:{rec['port']}/\n\n"
            f"## 说明\n\n{rec['notes'] or '（未填）'}\n\n"
            f"## 请注意\n\n"
            f"- 公网只读：本前缀只接受 GET / HEAD，写操作一律 405。\n"
            f"- 无鉴权：知道地址即可访问，不要在此暴露私密数据。\n"
            f"- 上游没跑时返回 502 JSON（含 upstream 与 hint），不是 404。\n"
            f"- 前缀与上游的对应关系在「项目导航\\公网前缀.json」，随改随生效。\n"
        )

    # ── HTML 根绝对路径补前缀（2026-11-06 新增 · 公网前缀断点修复）────────────
    # 断点：上游（如 9100）把资源写成根绝对路径 src="/studio/assets/x.js"。公网挂在
    # /aifactory/ 前缀下，浏览器把 /studio/... 当站点根 → 全部 404，iframe 里白屏。
    # 做法：只对 text/html 把 src/href/data-src/action 的 "/x" 改成 "/<前缀>/x"。
    # 跳过：// 协议相对、已带本前缀的（防重复）。http(s)://、data:、#、mailto:、
    # javascript: 本来就不以 "/" 开头，天然不匹配，不需要额外分支。
    # 不碰 JS/CSS/JSON/二进制：重写 JS 里的 fetch 属于改逻辑，先只做 HTML，
    # 用真浏览器实测缺什么再补（不要一上来就重写 JS）。
    _PP_ATTR_RE = re.compile(
        r"(?P<head>\b(?:src|href|data-src|action)\s*=\s*)"
        r"(?P<q>[\"'])(?P<val>[^\"']*)(?P=q)",
        re.I,
    )

    # 注入到每个被重写的 HTML 文档里的极小 shim：只补 fetch / XHR 的根绝对路径。
    # 为什么不用「重写 JS 正文」：bundle 2.5MB，正则一改就可能整页白屏；shim 是运行时一层，
    # 出错最多不管，不会毁掉静态资源。
    _PP_SHIM = """<script data-pp-shim="1">(function(){
var P="__PREFIX__";
function fix(u){try{var s=String(u);
if(s.charAt(0)!=="/"||s.slice(0,2)==="//"){return u;}
if(s.slice(0,P.length)===P||s===P.slice(0,-1)){return u;}
return P+s.replace(/^\\/+/,"");}catch(e){return u;}}
var F=window.fetch;
if(F){window.fetch=function(a,b){try{
if(typeof a==="string"){a=fix(a);}
else if(a&&a.url){a=new Request(fix(a.url),a);}}catch(e){}
return F.call(this,a,b);};}
var O=XMLHttpRequest.prototype.open;
XMLHttpRequest.prototype.open=function(){try{
if(arguments.length>1){arguments[1]=fix(arguments[1]);}}catch(e){}
return O.apply(this,arguments);};
var E=window.EventSource;
if(E){window.EventSource=function(u,c){try{u=fix(u);}catch(e){} return new E(u,c);};}
})();</script>"""

    @classmethod
    def _pp_rewrite_html(cls, data: bytes, pre: str) -> bytes:
        """把 HTML 里的根绝对路径补上当前公网前缀。任何异常都原样返回。"""
        try:
            txt = data.decode("utf-8")
        except UnicodeDecodeError:
            return data
        pref = "/" + str(pre).strip("/") + "/"

        def _sub(m):
            head, q, val = m.group("head"), m.group("q"), m.group("val")
            if not val.startswith("/") or val.startswith("//"):
                return m.group(0)
            if val.startswith(pref) or val == pref.rstrip("/"):
                return m.group(0)
            return head + q + pref + val.lstrip("/") + q

        try:
            out = cls._PP_ATTR_RE.sub(_sub, txt)
        except Exception:  # noqa: BLE001
            return data
        # 第二层：SPA 的 JS 内部还会自己 fetch("/studio/api/...")，HTML 改成属性路径盖不住。
        # 实测（2026-11-06 08:02 公网直开）剩下 6 条 404 全是 JS 内 fetch 的根绝对路径：
        # /studio/api/v1/project、/studio/api/v1/events、/api/log/status、/api/log/page。
        # 因此给每个 HTML 文档注入一段极小的 shim，只在同源、且不以 // 开头的请求上补前缀。
        # 不改 2.5MB 的 bundle：改 JS 正文等于改逻辑，而且一个字节写坏就整页白屏。
        if "data-pp-shim" not in out:
            shim = cls._PP_SHIM.replace("__PREFIX__", pref)
            m = re.search(r"<head[^>]*>", out, re.I)
            out = (out[:m.end()] + shim + out[m.end():]) if m else (shim + out)
        return out.encode("utf-8")

    def _proxy_pub(self, pre: str, rec: dict, sub: str, query: str = ""):
        """通用只读反代。与 _proxy_proto 同一实现，只是上游可变。"""
        import http.client as _http
        up_host, up_port = rec["host"], rec["port"]
        path = "/" + (sub or "")
        if query:
            path += "?" + query
        method = "HEAD" if self.command == "HEAD" else self.command
        body = None
        if method in ("POST", "PUT", "PATCH", "DELETE"):
            # 一次读完请求体：提前 return 会在 keep-alive 上残留半截（见 _read_body 注释）
            try:
                _raw, _n = self._read_body(MAX_DOC_BODY)
                body = _raw if _n > 0 else None
            except Exception:  # noqa: BLE001
                body = None
        try:
            conn = _http.HTTPConnection(up_host, up_port, timeout=60)
            hdrs = {"Host": "%s:%d" % (up_host, up_port)}
            for k in ("Accept", "Accept-Language", "Range", "If-None-Match",
                      "If-Modified-Since", "User-Agent", "Content-Type"):
                v = self.headers.get(k)
                if v:
                    hdrs[k] = v
            conn.request(method, path, body=body, headers=hdrs)
            r = conn.getresponse()
            data = r.read()
            _hs = r.getheaders()
            _ctype = ""
            for _k, _v in _hs:
                if _k.lower() == "content-type":
                    _ctype = (_v or "").lower()
                    break
            # 只重写 2xx 的 HTML；错误页、304、JSON、JS、CSS、图片一律原样透传
            if data and "text/html" in _ctype and 200 <= r.status < 300:
                _orig = len(data)
                data = self._pp_rewrite_html(data, pre)
                if len(data) != _orig:
                    log(f"PP-REWRITE /{pre}{path} html {_orig}B -> {len(data)}B")
            self.send_response(r.status)
            for k, v in _hs:
                if k.lower() in ("transfer-encoding", "connection",
                                 "content-length", "content-encoding"):
                    continue
                self.send_header(k, v)
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            if method != "HEAD":
                self.wfile.write(data)
            conn.close()
        except Exception as e:  # noqa: BLE001
            log(f"PP-PROXY-ERR {self._ip()} /{pre}{path} {type(e).__name__}: {e}")
            return self._json(502, {
                "ok": False,
                "error": "前缀 /%s 的上游不可达" % pre,
                "upstream": "%s:%d" % (up_host, up_port),
                "detail": f"{type(e).__name__}: {e}",
                "hint": "确认本机该端口有服务在监听；前缀表见 项目导航\\公网前缀.json",
            })

    def _proxy_proto(self, sub: str, query: str = ""):
        import http.client as _http
        up_host, up_port = self.PROTO_UPSTREAM
        path = "/" + (sub or "")
        if query:
            path += "?" + query
        try:
            conn = _http.HTTPConnection(up_host, up_port, timeout=30)
            hdrs = {"Host": "%s:%d" % (up_host, up_port)}
            for k in ("Accept", "Accept-Language", "Range", "If-None-Match",
                      "If-Modified-Since", "User-Agent"):
                v = self.headers.get(k)
                if v:
                    hdrs[k] = v
            conn.request("GET" if self.command == "HEAD" else self.command,
                         path, headers=hdrs)
            r = conn.getresponse()
            data = r.read()
            self.send_response(r.status)
            for k, v in r.getheaders():
                if k.lower() in ("transfer-encoding", "connection",
                                 "content-length", "content-encoding"):
                    continue
                self.send_header(k, v)
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)
            conn.close()
        except Exception as e:  # noqa: BLE001
            log(f"PROTO-PROXY-ERR {self._ip()} {path} {type(e).__name__}: {e}")
            return self._json(502, {
                "ok": False,
                "error": "9181 工作台原型不可达",
                "upstream": "%s:%d" % (up_host, up_port),
                "detail": f"{type(e).__name__}: {e}",
                "hint": "确认 python -m http.server 19181 在跑"
                        "（目录 J:\\SimonApp\\AI-Workspace\\V4-工作组\\C-9181工作台\\proto）",
            })

    def _json(self, code: int, obj, extra: dict | None = None):
        self._send(code, json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8"),
                   "application/json; charset=utf-8", extra)

    def _html(self, code: int, html: str):
        self._send(code, html.encode("utf-8"), "text/html; charset=utf-8")

    def _ip(self) -> str:
        """真实客户端 IP：优先 Cloudflare 注入的 CF-Connecting-IP。
        隧道回源时 client_address 恒为 127.0.0.1，直接用它会让所有公网请求
        共享同一个限流桶（也让人误以为对面是本机）——2026-10-25 实测踩到。"""
        cf = (self.headers.get("cf-connecting-ip") or "").strip()
        if cf:
            return cf
        xff = (self.headers.get("x-forwarded-for") or "").split(",")[0].strip()
        if xff:
            return xff
        return self.client_address[0] if self.client_address else "?"

    def _via_edge(self) -> bool:
        """是否经 Cloudflare 隧道/代理进来。内部接口一律不接受这种来源。"""
        h = self.headers
        return bool(h.get("cf-ray") or h.get("cf-connecting-ip")
                    or h.get("x-forwarded-for") or h.get("cf-visitor"))

    def _auth_ok(self) -> bool:
        cfg = self.server.cfg  # type: ignore[attr-defined]
        h = self.headers.get("authorization", "")
        token = cfg.get("sync_token", "")
        if not token:
            return False
        if h.startswith("Bearer "):
            got = h[7:].strip()
            return secrets.compare_digest(got, token)
        return False

    def _read_body(self, limit: int) -> tuple[bytes, int]:
        """把请求体整段读完（超限也要读掉，只保留前 limit 字节）。

        2026-10-25 实测踩坑：提前 return（403/401/429）而不读 body，HTTP/1.1
        keep-alive 连接上会残留半截 body，服务端把下一个请求的第一行当成
        `Bad request syntax ('{"project_id": ...')` → 后续所有请求 400。
        因此所有 POST 分支统一在这里一次读完。
        """
        try:
            n = int(self.headers.get("content-length") or 0)
        except (TypeError, ValueError):
            n = 0
        if n <= 0:
            return b"", 0
        buf = bytearray()
        left = n
        while left > 0:
            try:
                chunk = self.rfile.read(min(65536, left))
            except OSError:
                break
            if not chunk:
                break
            left -= len(chunk)
            if len(buf) < limit:
                buf.extend(chunk[:limit - len(buf)])
        return bytes(buf), n

    def _resolve_slug(self, slug: str) -> str | None:
        idx = load_index()
        for p in idx.get("projects", []):
            if p.get("slug") == slug:
                return p["id"]
        if ID_RE.match(slug):
            d = load_project(slug)
            if d:
                return slug
        return None

    def _pp_write(self, p: str):
        """公网前缀的写方法闸门（2026-11-06 · LinkOS 作品管理）。

        默认全站只读；只放行 /aifactory/studio/api/... 的 DELETE/PUT/PATCH，
        让 4567 的删除 / 改名 / 归档三类按钮经 9100 打到后端。
        其余前缀、其余子路径、其余方法一概 405，不开放任意写。
        返回 None 表示放行；否则是已发出的响应。
        """
        if self.command not in ("DELETE", "PUT", "PATCH"):
            return None
        u = urlparse(self.path)
        pp = unquote(u.path)
        _ppmap = self._pp_load()
        _hit = ""
        for _k in sorted(_ppmap, key=len, reverse=True):
            if _k in self.PP_RESERVED:
                continue
            if pp.rstrip("/") == "/" + _k or pp.startswith("/" + _k + "/"):
                _hit = _k
                break
        _rest = pp[len("/" + _hit):].lstrip("/") if _hit else ""
        if _hit != "aifactory" or not _rest.startswith("studio/api/"):
            # 提前 return 也必须把 body 读干净，否则 keep-alive 上残留半截（见 _read_body）
            self._read_body(MAX_DOC_BODY)
            return self._json(405, {"ok": False, "error": "只读前缀：该写操作未放行",
                                    "method": self.command, "path": pp})
        # 放行分支：body 由 _proxy_pub 内部一次读完，这里不重复读
        _pprec = _ppmap[_hit]
        return self._proxy_pub(_hit, _pprec, _rest, u.query)

    # ---- HEAD / DELETE / PUT ----
    def do_HEAD(self):
        self.do_GET()

    def do_DELETE(self):
        return self._pp_write(self.path)

    def do_PUT(self):
        return self._pp_write(self.path)

    def do_PATCH(self):
        return self._pp_write(self.path)

    def do_GET(self):
        ip = self._ip()
        u = urlparse(self.path)
        p = unquote(u.path)
        try:
            # ── 反爬：robots.txt 全站禁止 + sitemap 明确不存在 ──────────
            # 放在公开限流与所有业务路由之前：爬虫请求不占额度，也不会因为
            # 撞上 429 而反复重试。robots.txt 文件本身 Google 总会抓，不需要 Allow。
            if p.lower() == "/robots.txt":
                _rb = chr(10).join([
                    "# 本站为个人工具的临时对外视图，不供搜索引擎收录。",
                    "# 本文件由 项目导航/服务器.py 内联生成，不落盘。",
                    "# 默认放行：AI 阅读器与普通浏览都必须能读；防收录由 x-robots-tag noindex 负责。",
                    "# （2026-10-29：原先 * 段是 Disallow:/，会把 ChatGPT/Claude 这类阅读代理一起挡在门外）",
                    "User-agent: *",
                    "Allow: /",
                    "",
                    "# ── 搜索引擎一律不收（原意图保留：具体 UA 段覆盖上面的 *）──",
                    "User-agent: Googlebot",
                    "Disallow: /",
                    "User-agent: Googlebot-Image",
                    "Disallow: /",
                    "User-agent: Bingbot",
                    "Disallow: /",
                    "User-agent: Baiduspider",
                    "Disallow: /",
                    "User-agent: YandexBot",
                    "Disallow: /",
                    "User-agent: Sogou web spider",
                    "Disallow: /",
                    "User-agent: 360Spider",
                    "Disallow: /",
                    "User-agent: HaosouSpider",
                    "Disallow: /",
                    "User-agent: Bytespider",
                    "Disallow: /",
                    "User-agent: DuckDuckBot",
                    "Disallow: /",
                    "User-agent: Slurp",
                    "Disallow: /",
                    "",
                    "# ── AI 阅读放行：这些是有人在对话里让 AI 读这一页，不是爬索引 ──",
                    "User-agent: GPTBot",
                    "Allow: /",
                    "User-agent: ChatGPT-User",
                    "Allow: /",
                    "User-agent: OAI-SearchBot",
                    "Allow: /",
                    "User-agent: ClaudeBot",
                    "Allow: /",
                    "User-agent: Claude-Web",
                    "Allow: /",
                    "User-agent: PerplexityBot",
                    "Allow: /",
                    "User-agent: CCBot",
                    "Allow: /",
                    "User-agent: Applebot",
                    "Allow: /",
                    "",
                ]) + chr(10)
                return self._send(200, _rb.encode("utf-8"), "text/plain; charset=utf-8")
            if p.lower() in ("/sitemap.xml", "/sitemap_index.xml", "/sitemap"):
                return self._send(404, b"", "text/plain; charset=utf-8")

            if p == "/health":
                idx = load_index()
                try:
                    ds = DOCLIB.stats()
                except Exception:  # noqa: BLE001
                    ds = {}
                return self._json(200, {
                    "ok": True, "service": "project-nav", "version": "1.1",
                    "projects": idx.get("count", 0),
                    "index_updated_at": idx.get("updated_at", ""),
                    "documents": ds.get("documents", 0),
                    "time": now_iso(),
                })

            if p == "/api/internal/state":
                # 双重闸门：① 必须是本机来源（非隧道回源）② 必须带 Bearer token。
                # 2026-10-25 实测：隧道回源时 client_address=127.0.0.1，
                # 只靠 IP 判断会让公网也能读到本接口 —— 因此加 _via_edge() 与 token 两道。
                if self._via_edge():
                    log(f"INTERNAL-EDGE-DENY {ip} {p}")
                    return self._json(403, {"ok": False, "error": "内部接口不接受经隧道/代理的访问"})
                if ip not in ("127.0.0.1", "::1"):
                    return self._json(403, {"ok": False, "error": "回环地址专用"})
                if not self._auth_ok():
                    return self._json(401, {"ok": False, "error": "未授权"})
                idx = load_index()
                cfg = self.server.cfg  # type: ignore[attr-defined]
                return self._json(200, {
                    "ok": True, "projects": idx.get("count", 0),
                    "index_updated_at": idx.get("updated_at", ""),
                    "token_configured": bool(cfg.get("sync_token")),
                    "token_hint": (cfg.get("sync_token", "")[:4] + "…") if cfg.get("sync_token") else "",
                    "public_base_url": cfg.get("public_base_url", ""),
                    "domain": cfg.get("domain", ""),
                    "data_dir": PUB,
                })

            if p in ("/changesets", "/changesets/") or p == "/changesets.html":
                # 只读变更提案视图：与本机导航接口同一道闸门（回环 + 非隧道回源）。
                # 内容含项目内部设计细节与端口实测，不对外。2026-11-01 新增。
                if self._via_edge() or ip not in ("127.0.0.1", "::1"):
                    log(f"CHANGESET-DENY {ip} {p}")
                    return self._html(403, page("403", "<div class=card>仅限本机查看。</div>"))
                import 导航库 as NAVLIB  # 局部导入：不给 9180 加启动期硬依赖
                cid = (parse_qs(u.query).get("id") or [""])[0]
                if cid:
                    r = NAVLIB.get_changeset(cid)
                    if not r.get("ok"):
                        return self._html(404, page("404", "<div class=card>"
                                                    + esc(r.get("error", "")) + "</div>"))
                    return self._html(200, render_changeset_one(r))
                pid = (parse_qs(u.query).get("project_id") or [""])[0]
                st = (parse_qs(u.query).get("status") or [""])[0]
                data = NAVLIB.list_changesets(project_id=pid, status=st, limit=200)
                return self._html(200, render_changesets(data, pid))

            if p.startswith("/api/nav/"):
                # 本机导航接口：只给 DSH 插件的 host 半与本地命令行用
                if self._via_edge():
                    log(f"NAV-EDGE-DENY {ip} {p}")
                    return self._json(403, {"ok": False, "error": "导航接口不接受经隧道/代理的访问"})
                if ip not in ("127.0.0.1", "::1"):
                    return self._json(403, {"ok": False, "error": "回环地址专用"})
                code, obj, _ctype = NAVAPI.handle("GET", p, parse_qs(u.query), {})
                return self._json(code, obj)

            if not RATE.allow(ip, "pub", RATE_MAX_PUBLIC):
                log(f"RATE-LIMIT {ip} {p}")
                return self._json(429, {"ok": False, "error": "请求过于频繁"})

            # ── 上货台业务入口（反代到本机 9186，认证在上游）──────────
            # 刻意放在公开限流之前：一页商品墙就是几十个 /api/media 请求，
            # 240/分钟的公开额度会把正常浏览也挡住。真正的门槛是上游令牌。
            if p in (self.SHT_PREFIX, self.SHT_PREFIX + "/index.html"):
                self.send_response(301)
                self.send_header("location", self.SHT_PREFIX + "/" + (("?" + u.query) if u.query else ""))
                self.send_header("content-length", "0")
                self.end_headers()
                return
            if p == self.SHT_PREFIX + "/":
                return self._proxy_shanghuotai("", u.query)
            if p.startswith(self.SHT_PREFIX + "/"):
                return self._proxy_shanghuotai(p[len(self.SHT_PREFIX) + 1:], u.query)

            # ── 抖音知识库业务入口（反代到本机 9123）───────────────────
            # 只读闸门在上游（9123 自己按 CF 头判内外），本层不做二次判断：
            # 多一层判断只会让规则分叉，而不会更安全。
            if p in ("/douyin", "/douyin/") or p.startswith("/douyin/") \
                    or p.startswith("/api/douyin/"):
                return self._proxy_douyin(p, u.query)

            # ── 通用公网前缀（注册表驱动，热生效，2026-10-28 新增）─────────
            # 放在所有硬编码业务块之后：专用入口优先，注册表只接管没被占用的前缀。
            # 加一条前缀 = 往 公网前缀.json 写一行，不重启本进程（入口见 公网发布.py）。
            _ppmap = self._pp_load()
            if _ppmap:
                # 最长前缀优先，支持 1–3 级：map / proj/map / proj/v2/map
                _path = p.rstrip("/") or "/"
                _hit = ""
                for _k in sorted(_ppmap, key=len, reverse=True):
                    if _k in self.PP_RESERVED:
                        continue
                    if _path == "/" + _k or p.startswith("/" + _k + "/"):
                        _hit = _k
                        break
                if _hit:
                    _pprec = _ppmap[_hit]
                    _rest = p[len("/" + _hit):].lstrip("/")
                    # 只对「不带尾斜杠」与 /index.html 发 301；带尾斜杠的必须继续往下走，
                    # 否则 /pre/ → 301 /pre/ → 301 … 自我死循环（踩过一次）
                    if p == "/" + _hit or p == "/" + _hit + "/index.html":
                        self.send_response(301)
                        self.send_header("location", "/%s/%s" % (
                            _hit, ("?" + u.query) if u.query else ""))
                        self.send_header("content-length", "0")
                        self.end_headers()
                        return
                    if _rest == "llms.txt":
                        return self._send(200, self._pp_llms(_hit, _pprec).encode("utf-8"),
                                          "text/plain; charset=utf-8")
                    return self._proxy_pub(_hit, _pprec, _rest, u.query)

            # ── 导航可视化原型（公网只读，无需登录） ─────────────────
            if p in ("/ui", "/ui/", "/ui/a", "/ui/b"):
                return self._serve_ui("index.html")
            if p.startswith("/ui/"):
                return self._serve_ui(p[len("/ui/"):])

            if p in ("/", "/index.html"):
                return self._html(200, render_index(load_index()))

            if p.startswith("/p/"):
                slug = p[3:].strip("/")
                if not SLUG_RE.match(slug):
                    return self._html(404, page("404", "<h1>项目不存在</h1>"))
                pid = self._resolve_slug(slug)
                d = load_project(pid) if pid else None
                if not d:
                    return self._html(404, page("404", "<h1>项目不存在</h1><div class=muted>"
                                                "该项目未公开或尚未同步</div>"))
                return self._html(200, render_project(d))

            # ── 项目资料库（公开只读，无需登录） ─────────────────────
            # /api/public/docs/<doc_id>          元数据 + 版本列表
            # /api/public/docs/<doc_id>/text     正文（纯文本，给模型直接读）
            # /raw/<doc_id>                      原文件内联（图片/PDF 可在浏览器直接看）
            # /download/<doc_id>                 原文件下载（attachment）
            md = re.match(r"^/api/public/docs/([0-9a-f]{16})(/text)?$", p)
            if md:
                did, want_text = md.group(1), bool(md.group(2))
                meta = DOCLIB.load_meta(did)
                if not meta:
                    return self._json(404, {"ok": False, "error": "文档不存在",
                                            "document_id": did})
                if want_text:
                    tp, ver = DOCLIB.text_path(did)
                    if not tp or not os.path.exists(tp):
                        return self._json(404, {
                            "ok": False, "error": "该资料没有可读正文（图片/PDF/二进制），"
                                                  "请用 /raw 或 /download",
                            "document_id": did, "kind": meta.get("kind", ""),
                            "raw": f"/raw/{did}", "download": f"/download/{did}",
                        })
                    with open(tp, "rb") as f:
                        body = f.read()
                    # 注意：HTTP 头只能是 latin-1；文档名常含中文，必须百分号编码，
                    # 否则 send_header 抛 UnicodeEncodeError → 连接被直接掐断（实测 http=0/502）。
                    return self._send(200, body, "text/plain; charset=utf-8", {
                        "x-doc-version": str(ver.get("version", 0)),
                        "x-doc-kind": str(meta.get("kind", "")),
                        "x-doc-name": quote(str(meta.get("name", "")), safe=""),
                    })
                latest = (meta.get("versions") or [{}])[-1]
                return self._json(200, {
                    **DOCLIB.index_entry(meta),
                    "versions": [{
                        "version": v.get("version"), "size": v.get("size"),
                        "sha256": v.get("sha256"), "at": v.get("at"),
                        "text_available": v.get("text_available"),
                        "note": v.get("note", ""),
                        "text": f"/api/public/docs/{did}/text?v={v.get('version')}"
                                if v.get("text_available") else "",
                        "raw": f"/raw/{did}?v={v.get('version')}",
                        "download": f"/download/{did}?v={v.get('version')}",
                    } for v in (meta.get("versions") or [])],
                    "latest_version": latest.get("version", 0),
                })

            mf = re.match(r"^/(raw|download)/([0-9a-f]{16})$", p)
            if mf:
                mode, did = mf.group(1), mf.group(2)
                q = parse_qs(u.query)
                try:
                    want_v = int(q.get("v", [""])[0]) if q.get("v") else None
                except ValueError:
                    want_v = None
                meta = DOCLIB.load_meta(did)
                if not meta:
                    return self._json(404, {"ok": False, "error": "文档不存在"})
                bp, ver = DOCLIB.blob_path(did, want_v)
                if not bp or not os.path.exists(bp):
                    return self._json(404, {"ok": False, "error": "版本不存在"})
                with open(bp, "rb") as f:
                    body = f.read()
                ctype = DOCLIB.mime_of(meta.get("ext", ""))
                disp = "inline" if mode == "raw" else "attachment"
                fname = (meta.get("name") or os.path.basename(meta.get("path", "")) or did)
                fname = re.sub(r'[^\w\u4e00-\u9fa5.\-]+', "_", fname)[:120]
                return self._send(200, body, ctype, {
                    "content-disposition": f"{disp}; filename*=UTF-8''{quote(fname)}",
                    "x-doc-version": str(ver.get("version", 0)),
                    "x-doc-sha256": ver.get("sha256", ""),
                })

            if p == "/api/public/projects":
                return self._json(200, load_index())

            m = re.match(r"^/api/public/projects/([A-Za-z0-9_-]{1,64})"
                         r"(?:/(roadmap|status|history|digest|docs|brief))?$", p)
            if m:
                # pid 参数既接受项目 id（p-xxxx），也接受 public_slug（如 dsh-navigation），
                # 与 /p/{slug} 网页入口保持一致，避免读取方按 slug 拼接口时 404。
                pid, sub = resolve_project_key(m.group(1)), m.group(2)
                d = load_project(pid)
                if sub == "docs":
                    idx = DOCLIB.load_index(pid)
                    # ⚠️ 先判身份，再碰索引文件。
                    # 旧顺序是先 rebuild_index 再判 404，于是任何不存在的 key
                    # （slug、拼错的 id、临时测试名）请求一次 docs，就会在
                    # data/public/ 下凭空写出 <key>.docs.json（count=0）——
                    # 那是垃圾快照，还会被当成"这个项目存在"的证据。
                    # 现改为：项目快照不存在、索引也为空 → 直接 404，不落任何文件。
                    if not d and not idx.get("documents"):
                        return self._json(404, {"ok": False, "error": "项目不存在或未公开",
                                                "project_id": pid})
                    if not idx.get("documents"):
                        idx = DOCLIB.rebuild_index(pid)
                    # 资料索引独立于状态快照：允许"只发资料、未同步状态"的项目
                    # （测试项目、临时报告集都得能读），但要如实标注快照是否存在。
                    latest_ctrl = next((x for x in idx.get("documents", [])
                                        if x.get("category") == "control"), None)
                    latest_report = next((x for x in idx.get("documents", [])
                                          if x.get("category") == "report"), None)
                    if not d and not idx.get("documents"):
                        return self._json(404, {"ok": False, "error": "项目不存在或未公开",
                                                "project_id": pid})
                    return self._json(200, {
                        "project_id": pid,
                        "name": (d or {}).get("name", ""),
                        "snapshot_available": bool(d),
                        "count": idx.get("count", 0),
                        "index_updated_at": idx.get("updated_at", ""),
                        "latest_control_doc": latest_ctrl,
                        "latest_report": latest_report,
                        "documents": idx.get("documents", []),
                        "hint": "正文用 urls.text（纯文本，模型可直接读）；"
                                "图片/PDF 用 urls.raw；下载原文件用 urls.download",
                    })
                if not d:
                    return self._json(404, {"ok": False, "error": "项目不存在或未公开",
                                            "project_id": pid})
                if sub is None:
                    return self._json(200, d)
                if sub == "roadmap":
                    return self._json(200, {
                        "project_id": pid, "name": d.get("name", ""),
                        "goal_version": d.get("goal_version", ""),
                        "roadmap_version": d.get("roadmap_version", ""),
                        "revision": d.get("revision", 0),
                        "current_stage": d.get("current_stage", 0),
                        "stages": d.get("stage_plan", []),
                        "success_criteria": d.get("success_criteria", ""),
                        "forbidden_scope": d.get("forbidden_scope", ""),
                        "freshness": freshness(d),
                    })
                if sub == "status":
                    return self._json(200, {
                        "project_id": pid, "name": d.get("name", ""),
                        "revision": d.get("revision", 0),
                        "overall": d.get("overall", 0),
                        "current_stage": d.get("current_stage", 0),
                        "next_action": d.get("next_action", ""),
                        "blockers": d.get("blockers", []),
                        "pending_decisions": d.get("pending_decisions", []),
                        "evidence_summary": d.get("evidence_summary", {}),
                        "tasks_total": d.get("tasks_total", 0),
                        "tasks_pending_confirm": d.get("tasks_pending_confirm", 0),
                        "task_status_dist": d.get("task_status_dist", {}),
                        "last_verified_at": d.get("last_verified_at", ""),
                        "freshness": freshness(d),
                    })
                if sub == "history":
                    rows = []
                    hp = p_hist(pid)
                    if os.path.exists(hp):
                        with open(hp, "r", encoding="utf-8") as f:
                            for line in f.readlines()[-HISTORY_MAX:]:
                                line = line.strip()
                                if line:
                                    try:
                                        rows.append(json.loads(line))
                                    except json.JSONDecodeError:
                                        pass
                    return self._json(200, {"project_id": pid, "count": len(rows),
                                            "history": rows})
                if sub == "brief":
                    # P0-B（2026-10-31）：给外部 AI 的一次性活快照。
                    # 只读、无鉴权、无写入面；取不到的值一律 null（build_brief 已保证）。
                    return self._json(200, build_brief(pid, d))
                if sub == "digest":
                    return self._send(200, render_digest(d).encode("utf-8"),
                                      "text/plain; charset=utf-8")

            return self._json(404, {"ok": False, "error": "not found", "path": p})
        except Exception as e:  # noqa: BLE001
            log(f"ERR-GET {p} {e!r}")
            return self._json(500, {"ok": False, "error": "internal error"})

    # ---- POST ----
    def do_POST(self):
        ip = self._ip()
        u = urlparse(self.path)
        p = u.path
        # 统一一次读完请求体（见 _read_body 注释：提前 return 不读 body 会污染 keep-alive）
        body_raw, body_len = self._read_body(MAX_DOC_BODY)

        # ── 上货台业务入口的写操作（建任务 / 暂停 / 继续 / 停止）──
        if p == self.SHT_PREFIX + "/" or p.startswith(self.SHT_PREFIX + "/"):
            sub = "" if p == self.SHT_PREFIX + "/" else p[len(self.SHT_PREFIX) + 1:]
            return self._proxy_shanghuotai(sub, u.query, body_raw or b"")

        # ── 抖音业务入口的写操作（反代到本机 9123）─────────────────
        # 放行/拒绝完全由上游闸门判定（只有本机来源才允许写），本层只透传：
        # 多设一道规则只会与上游分叉，不会更安全。
        if p.startswith("/douyin/") or p.startswith("/api/douyin/"):
            return self._proxy_douyin(p, u.query, body_raw or b"")

        # 本机导航写接口（会话绑定等）：同样只认回环、不走边缘
        if p.startswith("/api/nav/"):
            if self._via_edge():
                log(f"NAV-EDGE-DENY {ip} {p}")
                return self._json(403, {"ok": False, "error": "导航接口不接受经隧道/代理的访问"})
            if ip not in ("127.0.0.1", "::1"):
                return self._json(403, {"ok": False, "error": "回环地址专用"})
            raw = body_raw or b"{}"
            try:
                body = json.loads(raw.decode("utf-8") or "{}")
            except (UnicodeDecodeError, json.JSONDecodeError):
                return self._json(400, {"ok": False, "error": "不是合法 JSON"})
            code, obj, _ctype = NAVAPI.handle("POST", p, {}, body)
            return self._json(code, obj)

        # ── 资料上传（内部写接口，认证同 sync） ──────────────────────
        if p == "/api/internal/docs":
            # 与 /api/internal/sync 同构的三道闸门：拒边缘来源 → 限流 → Bearer token
            if self._via_edge():
                log(f"DOCS-EDGE-DENY {ip}")
                return self._json(403, {"ok": False,
                                        "error": "内部上传接口不接受经隧道/代理的访问"})
            if not RATE.allow(ip, "int", RATE_MAX_INTERNAL):
                log(f"RATE-LIMIT-INTERNAL {ip}")
                return self._json(429, {"ok": False, "error": "请求过于频繁"})
            if not self._auth_ok():
                log(f"DOCS-AUTH-FAIL {ip}")
                return self._json(401, {"ok": False, "error": "未授权"})
            if body_len <= 0:
                return self._json(400, {"ok": False, "error": "空请求体"})
            if body_len > MAX_DOC_BODY:
                log(f"DOCS-TOO-LARGE {ip} {body_len}")
                self.close_connection = True
                return self._json(413, {"ok": False,
                                        "error": f"请求体超过 {MAX_DOC_BODY} 字节"})
            raw = body_raw
            try:
                data = json.loads(raw.decode("utf-8") or "{}")
            except (UnicodeDecodeError, json.JSONDecodeError):
                return self._json(400, {"ok": False, "error": "不是合法 JSON"})
            pid = str(data.get("project_id") or data.get("id") or "")
            if not ID_RE.match(pid):
                return self._json(400, {"ok": False, "error": "project_id 不合法"})
            rel_path = str(data.get("path") or data.get("name") or "")
            if not rel_path:
                return self._json(400, {"ok": False, "error": "缺少 path"})
            if data.get("content_b64"):
                try:
                    blob = base64.b64decode(str(data["content_b64"]), validate=True)
                except (ValueError, TypeError):
                    return self._json(400, {"ok": False, "error": "content_b64 解码失败"})
            elif isinstance(data.get("text"), str):
                blob = str(data["text"]).encode("utf-8")
            else:
                return self._json(400, {"ok": False, "error": "需要 content_b64 或 text"})
            try:
                stage_no = int(data.get("stage_no", -1))
            except (TypeError, ValueError):
                stage_no = -1
            try:
                res = DOCLIB.put(
                    pid, rel_path, blob,
                    name=str(data.get("name") or ""),
                    category=str(data.get("category") or ""),
                    stage_no=stage_no,
                    task_id=str(data.get("task_id") or ""),
                    note=str(data.get("note") or ""),
                    active=bool(data.get("active", True)),
                    actor=str(data.get("actor") or "agent"),
                )
            except ValueError as e:
                return self._json(400, {"ok": False, "error": str(e)})
            log(f"DOCS-OK {pid} {res.get('document_id')} v{res.get('version')} "
                f"{res.get('size')}B unchanged={res.get('unchanged')} from {ip}")
            return self._json(200, {**res, "project_id": pid, "path": rel_path})

        if p != "/api/internal/sync":
            return self._json(404, {"ok": False, "error": "not found"})

        # 同步接口只服务本机同步程序：经隧道/代理进来的一律拒绝（纵深防御，
        # 即便 token 泄漏也不给外网直接写入面）
        if self._via_edge():
            log(f"SYNC-EDGE-DENY {ip}")
            return self._json(403, {"ok": False, "error": "内部同步接口不接受经隧道/代理的访问"})

        if not RATE.allow(ip, "int", RATE_MAX_INTERNAL):
            log(f"RATE-LIMIT-INTERNAL {ip}")
            return self._json(429, {"ok": False, "error": "请求过于频繁"})

        if not self._auth_ok():
            log(f"AUTH-FAIL {ip}")
            return self._json(401, {"ok": False, "error": "未授权"})

        if body_len <= 0:
            return self._json(400, {"ok": False, "error": "空请求体"})
        if body_len > MAX_BODY:
            log(f"BODY-TOO-LARGE {ip} {body_len}")
            self.close_connection = True
            return self._json(413, {"ok": False, "error": f"请求体超过 {MAX_BODY} 字节"})

        raw = body_raw
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return self._json(400, {"ok": False, "error": "不是合法 JSON"})

        pid = str(data.get("id") or data.get("project_id") or "")
        if not ID_RE.match(pid):
            return self._json(400, {"ok": False, "error": "project_id 不合法"})
        try:
            rev = int(data.get("revision") or 0)
        except (TypeError, ValueError):
            return self._json(400, {"ok": False, "error": "revision 不合法"})
        if rev <= 0:
            return self._json(400, {"ok": False, "error": "revision 必须 > 0"})

        clean = sanitize(data)
        if "id" not in clean:
            clean["id"] = pid
        slug = str(data.get("public_slug") or "").strip()
        clean["public_slug"] = slug if SLUG_RE.match(slug) else pid

        old = load_project(pid)
        if old:
            old_rev = int(old.get("revision") or 0)
            if rev < old_rev:
                log(f"CONFLICT-OLD {pid} incoming=r{rev} server=r{old_rev}")
                return self._json(409, {
                    "ok": False, "error": "拒绝旧版本覆盖新版本",
                    "incoming_revision": rev, "server_revision": old_rev,
                })
            if rev == old_rev:
                # 幂等判定必须覆盖"任务变化"：只看 goal/roadmap/next_action 会把
                # 「任务全变了但三项没变」误判成无变化（2026-10-25 实测踩到 —— 公开页
                # 一直显示 tasks_total=0）。tasks_brief 参与比较后，任务变动会明确 409。
                keys = ("goal", "roadmap_version", "next_action", "tasks_total",
                        "tasks_pending_confirm", "task_status_dist", "tasks_brief")
                a = {k: old.get(k) for k in keys}
                b = {k: clean.get(k) for k in keys}
                if a == b:
                    return self._json(200, {"ok": True, "unchanged": True,
                                            "revision": rev, "server_revision": old_rev})
                return self._json(409, {
                    "ok": False, "error": "同一修订号但内容不同，拒绝（需提升 revision）",
                    "incoming_revision": rev, "server_revision": old_rev,
                })

        os.makedirs(PUB, exist_ok=True)
        target = p_path(pid)
        # 备份旧快照（最多 20 份）
        if os.path.exists(target):
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            shutil.copy2(target, f"{target}.bak-{stamp}")
            baks = sorted([f for f in os.listdir(PUB) if f.startswith(pid + ".json.bak-")])
            for b in baks[:-BAK_MAX]:
                try:
                    os.remove(os.path.join(PUB, b))
                except OSError:
                    pass

        clean["synced_at"] = now_iso()
        tmp = target + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(clean, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        _replace_with_retry(tmp, target)

        # 公开历史（只留可判偏航的最小信息）
        with open(p_hist(pid), "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "revision": rev,
                "goal_version": clean.get("goal_version", ""),
                "roadmap_version": clean.get("roadmap_version", ""),
                "overall": clean.get("overall", 0),
                "current_stage": clean.get("current_stage", 0),
                "next_action": clean.get("next_action", ""),
                "at": clean["synced_at"],
            }, ensure_ascii=False) + "\n")

        rebuild_index()
        log(f"SYNC-OK {pid} r{rev} {len(raw)}B from {ip}")
        return self._json(200, {"ok": True, "project_id": pid, "revision": rev,
                                "public_slug": clean["public_slug"],
                                "bytes": len(raw), "at": clean["synced_at"]})


def _already_serving(host: str, port: int) -> bool:
    """端口上是否已有本服务在应答。

    ⚠️ 为什么不能只靠 bind 判断：**Windows 的 SO_REUSEADDR 语义与 Linux 不同** ——
    `ThreadingHTTPServer.allow_reuse_address=1` 在 Windows 上允许**多个进程同时
    bind 同一端口**，所以「bind 成功」不能证明自己是唯一实例。
    实测后果（2026-10-26）：9180 上同时挂了 6 个实例（含改动前加载旧代码的进程），
    请求被随机分发，表现为「代码明明改了、接口还是旧结构」，极难定位。
    所以必须**实际发一次请求问一句**。
    """
    probe_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(1.2)
    try:
        if s.connect_ex((probe_host, port)) != 0:
            return False
        s.sendall(f"GET /health HTTP/1.0\r\nHost: {probe_host}\r\n\r\n".encode())
        # ⚠️ 必须循环读到 body：只 recv(1024) 一次拿到的通常全是响应头，
        # body 里才有 "service":"project-nav" —— 第一版就栽在这里，
        # 表现为「端口明显被占，函数却返回 False」，防重形同虚设。
        chunks: list[bytes] = []
        total = 0
        timed_out = False
        while total < 8192:
            try:
                b = s.recv(4096)
            except socket.timeout:
                timed_out = True
                break
            if not b:
                break
            chunks.append(b)
            total += len(b)
        data = b"".join(chunks).decode("utf8", "replace")
        # ⚠️ 2026-11-03 修：端口连得上但一个字节都没回（僵死实例占着端口）时，
        # 原逻辑返回 False → 判定"没人服务" → 再起一个 → 越堆越多（实测 19 个）。
        # 正确语义：连得上 = 有人在占，一律保守当成"已有实例"。
        if not data and timed_out:
            return True
        return ("project-nav" in data) or ('"service"' in data and '"ok"' in data)
    except Exception:
        return True   # 端口被占但没应答 → 保守认为有人在用
    finally:
        s.close()


class _NavServer(ThreadingHTTPServer):
    """9180 专用 HTTP 服务（关掉 allow_reuse_address）。

    ⚠️ 2026-11-03 踩坑（重要）：Python 的 `ThreadingHTTPServer.allow_reuse_address`
    在 **Windows 上是 SO_REUSEADDR 语义** —— 它允许**多个进程同时 bind 同一端口**，
    与 Linux 上「快速复用 TIME_WAIT」的语义完全不同。
    叠上 `_already_serving()` 的 1.2s 超时被误判成「没人服务」，自愈每 3 分钟
    新起一个实例又从不杀旧的，实测把 9180 堆到 **19 个进程同时 LISTEN**：
    新连接被随机分给僵死实例，表现为「直连 /health 8 秒超时、公网时通时不通、
    插件拿到的公网地址打不开」。
    关掉之后第二个实例 bind 会直接失败退出，从根上堵死堆积。
    """

    allow_reuse_address = False
    daemon_threads = True


def main() -> int:
    cfg = load_cfg()
    os.makedirs(PUB, exist_ok=True)
    host = os.environ.get("NAV_HOST") or cfg.get("server", {}).get("host", "127.0.0.1")
    port = int(os.environ.get("NAV_PORT") or cfg.get("server", {}).get("port", 9180))
    if _already_serving(host, port):
        print(f"[项目导航] {host}:{port} 上已有实例在应答，本进程（pid={os.getpid()}）退出，"
              f"不重复启动")
        log(f"SKIP already-serving {host}:{port} pid={os.getpid()}")
        return 0
    srv = _NavServer((host, port), H)
    srv.cfg = cfg  # type: ignore[attr-defined]
    log(f"START {host}:{port} pid={os.getpid()} data={PUB}")
    print(f"[项目导航] 公共状态服务器已启动 http://{host}:{port}")
    print(f"  数据目录: {PUB}")
    print(f"  同步密钥已配置: {'是 (' + cfg['sync_token'][:4] + '…)' if cfg.get('sync_token') else '否'}")
    print(f"  公开地址: {cfg.get('public_base_url') or '(未设置)'}")
    print(f"  健康检查: http://127.0.0.1:{port}/health")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n[停止]")
    finally:
        srv.server_close()
        log("STOP")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
