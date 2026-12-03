"""关联域名中心 · 数据层与自动发现。

职责（只做数据与探测，不做 UI）：
  · 域名台账读写（data/domains.json），一条记录 = 一个 host + path 组合
  · 自动发现：只读已有配置与现场接口，不扫公网、不猜、不根据名字相似自动绑定
  · 状态核验：DNS / TLS / 公网可达 / 业务健康，各自独立留结果与时间
  · 变更留痕：任何字段改动都写 history

设计红线：
  1. 每条记录必须带 source + evidence；没有证据的域名不进台账。
  2. 人工编辑过的记录（manual=True）自动发现永不覆盖。
  3. 一个服务可多域名、一个项目可多服务、一个域名可多路径 —— 记录粒度为 host+path。
  4. 永久关联用 id，不用 PID / 端口号（端口会换人）。
  5. 移除关联只删登记关系，不碰 DNS、隧道、服务器配置。
"""
from __future__ import annotations

import json
import os
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from . import paths

LOCK = threading.RLock()
FILE = paths.DATA_DIR / "domains.json"

# 关联类型
LINK_TYPES = {
    "tunnel": "Cloudflare 隧道",
    "worker": "Cloudflare Worker（云端，不占本机端口）",
    "reverse_proxy": "反向代理",
    "gateway": "网关",
    "direct": "直连端口",
    "dns_only": "仅 DNS 记录",
    "unknown": "未知",
}

# 记录生命周期：retired（已下架）不等于删除 —— 保留证据与历史，只是不再出现在列表里
STATUS = {
    "active": "在用",
    "retired": "已下架（保留记录）",
}

# 访问权限
ACCESS_TYPES = {
    "public": "公网可访问",
    "private": "内网可见",
    "internal": "本机内部",
    "unknown": "未确认",
}

# 可信状态
CONFIDENCE = {
    "verified": "已核实（有权威证据 + 实测可达）",
    "inferred": "推断（有依据但非直接声明）",
    "draft": "待确认（线索，需人工核对）",
}

# 发现来源
SOURCES = {
    "cloudflared_config": "Cloudflare 隧道运行态配置（cloudflared /config）",
    "nav_config": "项目导航 配置.json",
    "nav_project": "项目导航库 projects 表",
    "service_registry": "本机服务登记 services.json",
    "doorplate": "项目门牌",
    "manual": "人工添加",
}

TEMPLATE: dict[str, Any] = {
    "id": "",
    "host": "",                  # 完整域名
    "root_domain": "",           # 根域名
    "subdomain": "",             # 子域名
    "url_path": "/",             # URL 路径
    "purpose": "",               # 业务用途（一句话）
    "description": "",           # 详细说明
    "project_id": "",            # 正式项目 ID
    "project_name": "",
    "service_id": "",            # 稳定服务 ID（不是 PID）
    "service_name": "",
    "port": 0,                   # 关联端口（可能为空）
    "link_type": "unknown",
    "upstream": "",              # 上游地址 http://127.0.0.1:9180
    "access_type": "unknown",
    "status": "active",          # active / retired（下架≠删除，保留证据与历史）
    "retire_reason": "",
    "source": "",
    "evidence": "",              # 证据原文/出处
    "confidence": "draft",
    "manual": False,             # 人工编辑过 → 不被自动发现覆盖
    # 状态（None = 未测）
    "dns_ok": None,
    "dns_ips": [],
    "tls_ok": None,
    "public_ok": None,
    "http_status": 0,
    "biz_ok": None,
    "biz_note": "",
    "last_checked_at": "",
    "created_at": "",
    "updated_at": "",
    "history": [],
}

# 项目 ↔ 端口线索：来源是门牌正文与项目目标原文，属「有依据但非配置声明」→ inferred
PROJECT_PORT_HINTS: list[tuple[int, str, str]] = [
    (9180, "p-b0e5dcc0", "门牌「项目导航·全部项目」与 项目导航/配置.json 均指向 9180"),
    (9123, "p-0a83efab", "门牌「抖音知识库·采集工位」= 9123，与项目目标一致"),
    (8189, "p-821a9073", "项目目标原文写明「统一入口 127.0.0.1:8189」"),
    (9191, "p-007c76a0", "门牌「微信小店·自营上货台」= 9191"),
]

# 导航服务器上的非 /p/ 反代前缀：(前缀, 项目 id, 说明)
# 依据：项目导航/服务器.py 里的反代路由（备份文件名 服务器.py.bak-上货台反代-20261025-170824）
NAV_PROXY_PREFIXES: list[tuple[str, str, str]] = [
    ("/shanghuotai", "p-007c76a0", "上货台（反代到本机 9191）"),
]

_CF_METRIC_PORTS = (20241, 20242, 20240)


# ── 基础读写 ────────────────────────────────────────────────────────

def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _empty() -> dict:
    return {"version": 1, "updated_at": _now(), "domains": []}


def load() -> dict:
    with LOCK:
        if not FILE.exists():
            return _empty()
        try:
            with open(FILE, encoding="utf-8") as f:
                d = json.load(f) or {}
        except Exception:
            # 坏文件不静默丢弃：改名留证，返回空台账
            try:
                bad = FILE.with_suffix(f".bad-{paths.stamp()}.json")
                os.replace(FILE, bad)
            except Exception:
                pass
            return _empty()
        d.setdefault("version", 1)
        d.setdefault("domains", [])
        return d


def save(d: dict) -> None:
    """原子写 + 备份上一版。"""
    with LOCK:
        d["updated_at"] = _now()
        FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = FILE.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
        if FILE.exists():
            try:
                bak = FILE.with_name(f"domains.json.bak-{paths.stamp()}")
                os.replace(FILE, bak)
                os.replace(tmp, FILE)
                _trim_backups()
                return
            except Exception:
                pass
        os.replace(tmp, FILE)


def _trim_backups(keep: int = 20) -> None:
    try:
        bs = sorted(FILE.parent.glob("domains.json.bak-*"))
        for b in bs[:-keep]:
            b.unlink(missing_ok=True)
    except Exception:
        pass


def all_domains(include_retired: bool = False) -> list[dict]:
    rows = load()["domains"]
    if include_retired:
        return rows
    return [r for r in rows if (r.get("status") or "active") != "retired"]


def get(dom_id: str) -> dict | None:
    for r in load()["domains"]:      # 含已下架，编辑/查看历史要用
        if r.get("id") == dom_id:
            return r
    return None


# ── 查询（给 GUI / 服务详情用）────────────────────────────────────────

def for_port(port: int) -> list[dict]:
    if not port:
        return []
    return [r for r in all_domains() if int(r.get("port") or 0) == int(port)]


def for_service(service_id: str = "", port: int = 0) -> list[dict]:
    out = []
    for r in all_domains():
        if service_id and r.get("service_id") == service_id:
            out.append(r)
        elif port and int(r.get("port") or 0) == int(port):
            out.append(r)
    return out


def for_project(project_id: str) -> list[dict]:
    if not project_id:
        return []
    return [r for r in all_domains() if r.get("project_id") == project_id]


def summary() -> dict:
    rows = all_domains()
    by_conf: dict[str, int] = {}
    for r in rows:
        k = r.get("confidence") or "draft"
        by_conf[k] = by_conf.get(k, 0) + 1
    allrows = load()["domains"]
    return {
        "total": len(rows),
        "retired": len(allrows) - len(rows),
        "by_confidence": by_conf,
        "public_ok": sum(1 for r in rows if r.get("public_ok") is True),
        "public_fail": sum(1 for r in rows if r.get("public_ok") is False),
        "unverified": sum(1 for r in rows if r.get("public_ok") is None),
        "ports": sorted({int(r["port"]) for r in rows if r.get("port")}),
    }


def retire(dom_id: str, reason: str = "") -> dict:
    """下架：保留记录与证据，只是不再出现在列表、不再参与发现与核验。

    与 remove 的区别 —— remove 是彻底删掉这条登记；retire 是「我们知道它存在过、
    为什么不再算数」。域名可能还挂在隧道里，但对本机业务无用（如 book/sys/doc）。
    """
    r = get(dom_id)
    if not r:
        return {"ok": False, "error": "记录不存在"}
    return update(dom_id, {"status": "retired", "retire_reason": reason or "人工判定无用"},
                  action="retire", actor="human")


def restore(dom_id: str) -> dict:
    r = get(dom_id)
    if not r:
        return {"ok": False, "error": "记录不存在"}
    return update(dom_id, {"status": "active", "retire_reason": ""},
                  action="restore", actor="human")


# ── 记录构造与合并 ──────────────────────────────────────────────────

def _split_host(host: str, root_hint: str = "") -> tuple[str, str]:
    """返回 (root_domain, subdomain)。"""
    h = (host or "").strip().lower().strip(".")
    if not h:
        return "", ""
    if root_hint and h.endswith("." + root_hint.strip().lower()):
        sub = h[: -(len(root_hint) + 1)]
        return root_hint.lower(), sub
    parts = h.split(".")
    if len(parts) >= 3:
        return ".".join(parts[-2:]), ".".join(parts[:-2])
    if len(parts) == 2:
        return h, ""
    return h, ""


def _new_id() -> str:
    return "dom-" + uuid.uuid4().hex[:8]


def _rec_key(r: dict) -> str:
    return f"{(r.get('host') or '').lower()}|{(r.get('url_path') or '/')}"


def make_record(**kw) -> dict:
    r = dict(TEMPLATE)
    r.update({k: v for k, v in kw.items() if k in TEMPLATE or k in ("history",)})
    root, sub = _split_host(r.get("host", ""), r.get("root_domain", ""))
    r["root_domain"] = r.get("root_domain") or root
    r["subdomain"] = r.get("subdomain") or sub
    if not r.get("url_path"):
        r["url_path"] = "/"
    r["id"] = r.get("id") or _new_id()
    ts = _now()
    r["created_at"] = r.get("created_at") or ts
    r["updated_at"] = ts
    return r


def url_of(r: dict) -> str:
    h = r.get("host") or ""
    if not h:
        return ""
    p = r.get("url_path") or "/"
    if not p.startswith("/"):
        p = "/" + p
    return f"https://{h}{p}"


def merge(candidates: list[dict], apply: bool = True) -> dict:
    """把发现结果并进台账（幂等）。

    规则：
      · host+path 已存在且 manual=True → 完全跳过（不动人工编辑）
      · 已存在且 auto → 只更新「上游/端口/服务关联」等结构性字段，保留状态与 history
      · 不存在 → 新增
    """
    d = load()
    rows = d["domains"]
    index = {_rec_key(r): r for r in rows}
    added, updated, skipped = [], [], []
    for c in candidates:
        k = _rec_key(c)
        cur = index.get(k)
        if cur is None:
            rows.append(c)
            index[k] = c
            added.append(c)
            continue
        if (cur.get("status") or "active") == "retired":
            # 人工下架过的域名，自动发现不得复活（即使它还在隧道里挂着）
            skipped.append({"key": k, "why": "已下架，不复活"})
            continue
        if cur.get("manual"):
            skipped.append({"key": k, "why": "人工编辑过，不覆盖"})
            continue
        changed = []
        for f in ("purpose", "description", "port", "service_id", "service_name",
                  "link_type", "upstream", "project_id", "project_name",
                  "access_type", "source", "evidence", "confidence"):
            new = c.get(f)
            if new not in (None, "", 0, []) and cur.get(f) != new:
                cur.setdefault("history", []).append(
                    {"ts": _now(), "action": "auto_update", "field": f,
                     "from": cur.get(f), "to": new})
                cur[f] = new
                changed.append(f)
        if changed:
            cur["updated_at"] = _now()
            updated.append({"key": k, "fields": changed})
        else:
            skipped.append({"key": k, "why": "无变化"})
    if apply:
        save(d)
    return {"added": len(added), "updated": len(updated), "skipped": len(skipped),
            "detail": {"added": [_rec_key(x) for x in added],
                       "updated": updated, "skipped": skipped[:20]}}


# ── 自动发现 ────────────────────────────────────────────────────────

def _http_json(url: str, timeout: float = 3.0) -> dict | None:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "svc-center/1.2"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:
        return None


def cloudflared_ingress() -> tuple[list[dict], str]:
    """从 cloudflared 运行态的 /config 读真实 ingress 规则。

    这是最权威的本地证据：隧道当前实际转发什么，它就给什么。
    token 模式的 tunnel 没有本地 yml，路由表只在云端 —— /config 是唯一的本机读取途径。
    返回 (ingress_list, 说明)。
    """
    for port in _CF_METRIC_PORTS:
        cfg = _http_json(f"http://127.0.0.1:{port}/config")
        if not cfg:
            continue
        ing = (cfg.get("config") or {}).get("ingress") or []
        out = []
        for it in ing:
            host = (it.get("hostname") or "").strip()
            svc = (it.get("service") or "").strip()
            if not host:
                continue          # 兜底规则（http_status:404）不算域名
            out.append({"host": host, "path": it.get("path") or "/", "service": svc})
        if out:
            return out, f"cloudflared metrics :{port} /config 返回 {len(out)} 条 ingress"
    return [], "未读到 cloudflared /config（隧道未运行或 metrics 端口不可达）"


def _load_json(p: Path) -> dict:
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _nav_root() -> tuple[Path | None, dict]:
    """项目导航目录与配置。"""
    for cand in (paths.APP_DIR.parent / "项目导航",):
        cfg_p = cand / "配置.json"
        if cfg_p.exists():
            return cand, _load_json(cfg_p)
    return None, {}


def _nav_projects() -> list[dict]:
    """项目清单：优先读导航库（graph.db），读不到则退回 9180 HTTP 接口。"""
    db = paths.APP_DIR.parent / "任务图谱" / "graph.db"
    if db.exists():
        try:
            import sqlite3
            con = sqlite3.connect(str(db), timeout=8)
            con.row_factory = sqlite3.Row
            rows = [dict(r) for r in con.execute(
                "SELECT id,name,public_slug,is_public FROM projects "
                "WHERE is_deleted=0 ORDER BY updated_at DESC")]
            con.close()
            if rows:
                return rows
        except Exception:
            pass
    for port in (9180,):
        j = _http_json(f"http://127.0.0.1:{port}/api/nav/projects")
        if j and j.get("ok"):
            return j.get("projects") or []
    return []


def _service_index() -> list[dict]:
    """本机服务登记的轻量索引（读 services.json，不 import store 以免循环）。"""
    p = paths.REGISTRY_FILE
    if not p.exists():
        return []
    try:
        with open(p, encoding="utf-8") as f:
            rows = json.load(f) or []
        return [r for r in rows if isinstance(r, dict)]
    except Exception:
        return []


def _svc_for_port(services: list[dict], port: int) -> dict | None:
    for s in services:
        try:
            if int(s.get("port") or 0) == int(port):
                return s
        except Exception:
            continue
    return None


def _project_for_port(port: int) -> tuple[str, str]:
    for p, pid, _ev in PROJECT_PORT_HINTS:
        if int(p) == int(port):
            return pid, _ev
    return "", ""


def _svc_port_from_upstream(upstream: str) -> int:
    """http://127.0.0.1:9180 → 9180"""
    try:
        tail = upstream.rsplit(":", 1)[-1]
        return int("".join(ch for ch in tail if ch.isdigit()))
    except Exception:
        return 0


def _cf_backup_root() -> list[dict]:
    """读 Cloudflare Worker 域名快照（小猪 4.0.5 本地化的 _cf_backup/workers-domains.json）。

    为什么需要这一路：**隧道 ingress 只覆盖「转发到本机端口」的域名；
    挂在 Cloudflare Worker 上的域名（图床 img、门户 portal）不在 ingress 里，
    只看 /config 会漏。** 这份快照是 2026-10-18 从 CF 拉下来的域名绑定清单。
    属「有依据但可能已过期」→ confidence=inferred。
    """
    found: list[Path] = []
    bases = [paths.APP_DIR.parent, Path(r"J:\aixitong"), Path(r"J:\SimonApp")]
    # 快照可能在 1~3 层深的 _cf_backup\ 里，按深度逐个试（不用 ** 全盘递归，太慢）
    pats = ["*/_cf_backup/workers-domains.json",
            "*/*/_cf_backup/workers-domains.json",
            "*/*/*/_cf_backup/workers-domains.json"]
    for b in bases:
        if not b.exists():
            continue
        for pat in pats:
            try:
                found.extend(b.glob(pat))
            except Exception:
                continue
    out: list[dict] = []
    seen: set[str] = set()
    for f in found:
        if f.name != "workers-domains.json" or str(f) in seen:
            continue
        seen.add(str(f))
        j = _load_json(f)
        for it in (j.get("result") or []):
            h = (it.get("hostname") or "").strip().lower()
            if not h:
                continue
            try:
                mt = datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d")
            except Exception:
                mt = "?"
            out.append({"host": h, "file": str(f), "snapshot_date": mt,
                        "zone": it.get("zone_name") or "",
                        "worker": it.get("service") or it.get("jsr_id") or ""})
    return out


def discover() -> dict:
    """跑一轮自动发现，返回候选（不落盘）+ 每个来源的结论。"""
    services = _service_index()
    proj_rows = _nav_projects()
    proj_by_id = {p.get("id"): p for p in proj_rows if p.get("id")}
    _nav_dir, nav_cfg = _nav_root()
    root_domain = (nav_cfg.get("domain") or "").strip()
    pub_base = (nav_cfg.get("public_base_url") or "").strip()

    cands: list[dict] = []
    report: dict[str, Any] = {"sources": {}, "warnings": []}

    # ① cloudflared ingress —— 最权威
    ingress, cf_note = cloudflared_ingress()
    report["sources"]["cloudflared_config"] = cf_note
    raw_ports: dict[int, list[str]] = {}
    for it in ingress:
        host = it["host"]
        port = _svc_port_from_upstream(it["service"])
        raw_ports.setdefault(port, []).append(host)
        svc = _svc_for_port(services, port)
        pid, pid_ev = _project_for_port(port)
        proj = proj_by_id.get(pid) or {}
        cands.append(make_record(
            host=host, root_domain="", url_path="/",
            purpose=(svc or {}).get("name") or f"上游 {it['service']}",
            description=f"隧道把 {host} 转发到本机 {it['service']}",
            project_id=pid, project_name=proj.get("name") or "",
            service_id=(svc or {}).get("id") or "",
            service_name=(svc or {}).get("name") or "",
            port=port, link_type="tunnel", upstream=it["service"],
            access_type="public",
            source="cloudflared_config",
            evidence=f"cloudflared /config ingress: hostname={host} → service={it['service']}"
                     + (f"；项目关联依据：{pid_ev}" if pid_ev else ""),
            confidence="verified" if (svc or pid) else "inferred",
        ))

    # ② Cloudflare Worker 域名 —— 图床/门户这类不经过本机端口的入口
    wrows = _cf_backup_root()
    report["sources"]["cf_worker"] = (
        f"Worker 域名快照 {len(wrows)} 条" + (f"（{wrows[0]['snapshot_date']} 拉取）" if wrows else "（未找到快照）"))
    known_hosts = {c["host"].lower() for c in cands}
    for w in wrows:
        h = w["host"]
        if h in known_hosts:
            continue
        known_hosts.add(h)
        is_img = h.startswith("img.")
        cands.append(make_record(
            host=h, root_domain=w.get("zone") or "", url_path="/",
            purpose=("R2 图床（图片直链，上货表格里的图片 URL 就来自这里）" if is_img
                     else "域名门户 API（健康/域名/Worker/R2 读写状态）"),
            description="由 Cloudflare Worker 在云端提供，**不转发到本机任何端口**，"
                        "因此本机关机它也照样能访问。link_type=worker、port=0。",
            project_id="", project_name="",
            service_id="", service_name="",
            port=0, link_type="worker", upstream="",
            access_type="public",
            source="cf_worker",
            evidence=f"{w['file']}（快照 {w['snapshot_date']}）hostname={h} zone={w.get('zone') or '-'}"
                     "；用途依据：小猪/4.0.5本地化/本地服务.py 把官方图床域名整段替换到此 host，"
                     "portal-backend.js 定义其 API 端点",
            confidence="inferred",
        ))

    # ② 同一主机被多个域名指向同一端口 → 记进 warnings（配置疑似冗余/占位）
    for port, hosts in raw_ports.items():
        if port and len(hosts) > 1:
            report["warnings"].append(
                f"端口 {port} 同时被 {len(hosts)} 个域名指向：{', '.join(sorted(hosts))} —— "
                f"可能是同一服务多个入口，也可能是占位配置，需人工确认")

    # ③ 导航配置的根域名（若无 ingress 也能给出根域名归属）
    if root_domain:
        report["sources"]["nav_config"] = (
            f"domain={root_domain}，public_base_url={pub_base or '(空，按 nav.<domain> 约定)'}")
        # 只有该 host 已在 ingress 里时才标注根域名，不凭空建
        for c in cands:
            if c["host"].endswith("." + root_domain) or c["host"] == root_domain:
                c["root_domain"] = root_domain
                _, sub = _split_host(c["host"], root_domain)
                c["subdomain"] = sub
    else:
        report["sources"]["nav_config"] = "未找到 项目导航/配置.json"

    # ④ 项目路径级入口（与根入口同 host、不同 path）
    #    /p/<slug> 的渲染者是「项目导航服务」自己，与项目自己的端口无关 ——
    #    所以只要项目公开且有 slug，就一定有这条路径，host 固定是 nav 那个域名。
    if root_domain:
        nav_host = next((c["host"] for c in cands
                         if int(c.get("port") or 0) == 9180), f"nav.{root_domain}")
        made = 0
        for p in proj_rows:
            slug = (p.get("public_slug") or "").strip()
            pid = p.get("id") or ""
            if not slug or not pid or not p.get("is_public"):
                continue
            hint_port = next((pt for pt, ppid, _ in PROJECT_PORT_HINTS if ppid == pid), 0)
            cands.append(make_record(
                host=nav_host, root_domain=root_domain, url_path=f"/p/{slug}",
                purpose=f"项目公开门面 · {p.get('name')}",
                description=f"项目导航按 slug 渲染的只读公开页（{slug}）；"
                            f"项目自身监听 {hint_port or '未登记'}，但这一页由导航服务直接出",
                project_id=pid, project_name=p.get("name") or "",
                service_id="", service_name="",
                port=9180, link_type="tunnel", upstream="http://127.0.0.1:9180",
                access_type="public",
                source="nav_project",
                evidence=f"graph.db projects: id={pid} public_slug={slug} is_public={p.get('is_public')}",
                confidence="inferred",
            ))
            made += 1
        # 非 /p/ 形态的反代入口：导航服务器的反向代理前缀（有源码与备份为证）
        for prefix, pid, note in NAV_PROXY_PREFIXES:
            cands.append(make_record(
                host=nav_host, root_domain=root_domain, url_path=prefix,
                purpose=f"反向代理入口 · {note}",
                description=f"项目导航服务器把 {prefix} 反代到对应业务服务；"
                            f"返 502 说明上游服务当前没在跑",
                project_id=pid, project_name=(proj_by_id.get(pid) or {}).get("name") or "",
                service_id="", service_name="",
                port=next((pt for pt, ppid, _ in PROJECT_PORT_HINTS if ppid == pid), 0),
                link_type="reverse_proxy", upstream="",
                access_type="public",
                source="nav_config",
                evidence=f"项目导航/服务器.py 反代配置（备份 服务器.py.bak-上货台反代-20261025-170824）",
                confidence="inferred",
            ))
            made += 1
        report["sources"]["nav_project"] = f"{len(proj_rows)} 个项目，生成 {made} 条路径级入口"
    report["sources"]["service_registry"] = f"服务登记 {len(services)} 条"
    report["candidates"] = len(cands)
    report["preview"] = [
        {"host": c["host"], "path": c["url_path"], "port": c["port"],
         "service": c["service_name"], "project": c["project_name"],
         "confidence": c["confidence"], "source": c["source"]}
        for c in cands
    ]
    return {"ok": True, "candidates": cands, "report": report}


def discover_and_merge() -> dict:
    d = discover()
    res = merge(d["candidates"], apply=True)
    return {"ok": True, "merge": res, "report": d["report"],
            "summary": summary()}


# ── 状态核验 ────────────────────────────────────────────────────────

def _dns(host: str) -> tuple[bool, list[str]]:
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
        ips = sorted({i[4][0] for i in infos})
        return bool(ips), ips
    except Exception:
        return False, []


def _https(url: str, timeout: float = 6.0) -> tuple[bool, bool, int, str]:
    """返回 (tls_ok, http_ok, status, note)。"""
    ctx = ssl.create_default_context()
    req = urllib.request.Request(url, headers={"User-Agent": "svc-center/1.2"})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            return True, True, int(resp.status), ""
    except urllib.error.HTTPError as e:
        # 有响应就算通（4xx/5xx 也是服务在答），TLS 已成功
        return True, (200 <= int(e.code) < 400), int(e.code), f"HTTP {e.code}"
    except ssl.SSLError as e:
        return False, False, 0, f"TLS: {e}"[:200]
    except urllib.error.URLError as e:
        msg = str(e.reason)[:200]
        if "SSL" in msg or "certificate" in msg.lower():
            return False, False, 0, f"TLS: {msg}"
        return True, False, 0, f"连接: {msg}"
    except Exception as e:
        return True, False, 0, str(e)[:200]


def verify(dom_id: str, save_result: bool = True) -> dict:
    r = get(dom_id)
    if not r:
        return {"ok": False, "error": "记录不存在"}
    url = url_of(r)
    dns_ok, ips = _dns(r["host"])
    tls_ok = http_ok = False
    status = 0
    note = ""
    if dns_ok:
        tls_ok, http_ok, status, note = _https(url)
    else:
        note = "DNS 不解析，未做 HTTP 探测"
    upd = {
        "dns_ok": dns_ok, "dns_ips": ips,
        "tls_ok": tls_ok, "public_ok": bool(dns_ok and http_ok),
        "http_status": status, "biz_note": note,
        "last_checked_at": _now(),
    }
    if save_result:
        update(dom_id, upd, action="verify", actor="auto")
    return {"ok": True, "host": r["host"], "url": url, **upd}


def verify_all(only_failed: bool = False) -> dict:
    rows = all_domains()
    if only_failed:
        rows = [r for r in rows if r.get("public_ok") is False or r.get("public_ok") is None]
    out = []
    ok = fail = 0
    for r in rows:
        res = verify(r["id"], save_result=True)
        if res.get("public_ok"):
            ok += 1
        else:
            fail += 1
        out.append(res)
    return {"ok": True, "checked": len(rows), "passed": ok, "failed": fail, "detail": out}


# ── 人工增删改 ──────────────────────────────────────────────────────

def add(**kw) -> dict:
    host = (kw.get("host") or "").strip().lower()
    if not host:
        return {"ok": False, "error": "域名不能为空"}
    rec = make_record(**{**kw, "host": host, "manual": True,
                         "source": kw.get("source") or "manual",
                         "confidence": kw.get("confidence") or "draft"})
    d = load()
    if any(_rec_key(r) == _rec_key(rec) for r in d["domains"]):
        return {"ok": False, "error": "该 host + 路径已登记"}
    rec.setdefault("history", []).append(
        {"ts": _now(), "action": "create", "field": "", "from": "", "to": url_of(rec)})
    d["domains"].append(rec)
    save(d)
    return {"ok": True, "id": rec["id"], "url": url_of(rec)}


def update(dom_id: str, patch: dict, action: str = "edit", actor: str = "human") -> dict:
    d = load()
    for r in d["domains"]:
        if r.get("id") != dom_id:
            continue
        changed = []
        for k, v in patch.items():
            if k in ("id", "created_at", "history"):
                continue
            if k not in TEMPLATE and k not in ("root_domain", "subdomain"):
                continue
            if r.get(k) == v:
                continue
            r.setdefault("history", []).append(
                {"ts": _now(), "action": action, "actor": actor,
                 "field": k, "from": r.get(k), "to": v})
            r[k] = v
            changed.append(k)
        if changed:
            r["updated_at"] = _now()
            if actor == "human" and action in ("edit", "add"):
                r["manual"] = True
        save(d)
        return {"ok": True, "changed": changed}
    return {"ok": False, "error": "记录不存在"}


def remove(dom_id: str) -> dict:
    """只删台账登记关系；不碰 DNS、隧道、服务器配置、真实业务资源。"""
    d = load()
    before = len(d["domains"])
    d["domains"] = [r for r in d["domains"] if r.get("id") != dom_id]
    if len(d["domains"]) == before:
        return {"ok": False, "error": "记录不存在"}
    save(d)
    return {"ok": True, "removed": dom_id,
            "note": "只删除控制中心的登记关系；DNS、隧道与服务器配置均未改动"}


def copy_text(dom_id: str) -> str:
    """一键复制给别的 AI / 粘到别处的纯文本说明。"""
    r = get(dom_id)
    if not r:
        return ""
    lines = [
        f"【域名】{url_of(r)}",
        f"主机：{r['host']}　根域名：{r.get('root_domain') or '-'}　子域名：{r.get('subdomain') or '-'}",
        f"路径：{r.get('url_path') or '/'}",
        f"用途：{r.get('purpose') or '-'}",
    ]
    if r.get("description"):
        lines.append(f"说明：{r['description']}")
    if r.get("project_name") or r.get("project_id"):
        lines.append(f"项目：{r.get('project_name') or '-'}（{r.get('project_id') or '-'}）")
    if r.get("service_name") or r.get("port"):
        lines.append(f"服务：{r.get('service_name') or '-'}　端口：{r.get('port') or '-'}")
    lines.append(f"映射：{LINK_TYPES.get(r.get('link_type'), r.get('link_type'))}"
                 + (f" → {r['upstream']}" if r.get("upstream") else ""))
    lines.append(f"访问：{ACCESS_TYPES.get(r.get('access_type'), r.get('access_type'))}")
    st = []
    for k, label in (("dns_ok", "DNS"), ("tls_ok", "TLS"), ("public_ok", "公网")):
        v = r.get(k)
        st.append(f"{label}={'通' if v is True else ('不通' if v is False else '未测')}")
    if r.get("http_status"):
        st.append(f"HTTP={r['http_status']}")
    lines.append("状态：" + " ".join(st) + (f"　({r.get('last_checked_at')})" if r.get("last_checked_at") else ""))
    lines.append(f"可信：{CONFIDENCE.get(r.get('confidence'), r.get('confidence'))}")
    lines.append(f"来源：{SOURCES.get(r.get('source'), r.get('source'))}")
    if r.get("evidence"):
        lines.append(f"证据：{r['evidence'][:400]}")
    return "\n".join(lines)


# ── 自检（只读）────────────────────────────────────────────────────

if __name__ == "__main__":
    print("台账文件:", FILE)
    print("现有记录:", len(all_domains()))
    d = discover()
    print("\n发现报告:")
    print(json.dumps(d["report"], ensure_ascii=False, indent=2))
