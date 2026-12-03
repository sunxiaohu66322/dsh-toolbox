#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""发布助手 —— 浏览器插件与「本地服务控制中心」之间的桥
它在 127.0.0.1:9199 起一个极小的 HTTP 服务，只做三件事：
  · 查：这个端口是谁、挂没挂公网、挂的是哪个前缀
  · 挂：没挂就按「公网发布」那套流程挂上（复用同一份代码，不另写一套）
  · 记账：发布结果写进 本地服务控制中心\data\domains.json —— 数据只有一个家

为什么不让插件直接改文件：
  浏览器扩展没有文件系统权限，也不该有。它只跟这个本地小服务说话，
  所有写操作（公网前缀.json / domains.json）都在本进程内完成，格式由这里保证。

为什么复用 公网发布.py 而不重写：
  一份实现两处调用 = 两套行为。插件挂出来的东西必须和命令行挂出来的一模一样，
  所以这里 import 它的函数，连命名/冲突让路/台账登记都用同一个。

设计边界：
  · 只监听 127.0.0.1，不接受外部连接
  · 只做「发布 / 查询」，不做停止服务、不改端口台账的预留
  · 端口重复的判断只看数据，不猜：同一个端口已有前缀就复用，不新建
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
PUB = os.path.join(HERE, "公网发布.py")
CTRL = os.path.join(os.path.dirname(HERE), "本地服务控制中心")
PORT = 9199
VERSION = "1.0.0"

# ── 同源加载「公网发布」：文件名是中文，用 spec 直接加载 ─────────────
def _load_pub():
    spec = importlib.util.spec_from_file_location("gongwang_fabu", PUB)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


PUBMOD = _load_pub()

if CTRL not in sys.path:
    sys.path.insert(0, CTRL)
from app import domains as D          # noqa: E402
from app import ports as PORTS        # noqa: E402
from app import store                 # noqa: E402

_LOCK = threading.Lock()


# ── 全量端口 / 项目清单 ─────────────────────────────────────────────
def _published_map() -> dict[int, str]:
    d = PUBMOD.load()
    out: dict[int, str] = {}
    for name, rec in (d.get("prefixes") or {}).items():
        p = int(rec.get("port") or 0)
        if p and p not in out and rec.get("enabled", True):
            out[p] = name
    return out


def _http_title(port: int, timeout: float = 0.6) -> str:
    """短超时探一下这个端口是不是 HTTP 服务，返回页面标题。

    用途：桌面程序（pythonw run.pyw 这类）背后其实跑着一个本地网页服务，
    但它不在服务控制中心的台账里。不探一下，插件里就永远看不到它，
    用户只能来找我说「帮我把这个项目挂出去」——这一步就是多余的那一步。
    """
    import re
    try:
        req = urllib.request.Request("http://127.0.0.1:%d/" % port, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if getattr(r, "status", 200) >= 400:
                return ""
            raw = r.read(8192)
        m = re.search(rb"<title[^>]*>(.*?)</title>", raw, re.I | re.S)
        if not m:
            return ""
        t = m.group(1).decode("utf-8", "replace").strip()
        return re.sub(r"\s+", " ", t)[:80]
    except Exception:  # noqa: BLE001
        return ""


def all_ports() -> dict:
    """服务控制中心登记的每一个端口 —— 插件的「所有端口」页就是读这个。

    另外兜底列出「正在监听、但台账里没有」的 HTTP 服务（registered=false）。
    桌面壳程序背后那个网页服务属于这一类，不兜底就得人手来找我挂。
    """
    base = _base()
    pub = _published_map()
    try:
        listen = set(PUBMOD.listening_ports())
    except Exception:
        listen = set()
    try:
        reg = store.load_registry()
    except Exception:
        reg = []
    rows = []
    for r in reg:
        try:
            p = int(r.get("port") or 0)
        except (TypeError, ValueError):
            continue
        if not p:
            continue
        name = r.get("title") or r.get("name") or ""
        pre = pub.get(p, "")
        rows.append({
            "port": p,
            "name": name,
            "id": r.get("id") or "",
            "alive": p in listen,
            "prefix": pre,
            "url": ("https://%s/%s/" % (base, pre)) if pre else "",
            "path": r.get("cwd") or r.get("path") or "",
            "registered": True,
        })
    # 台账没登记、但确实在监听且能返回网页的端口 —— 让它们在插件里也能直接挂
    known = {int(r.get("port") or 0) for r in reg}
    cand = [p for p in listen if p not in known and 1024 < p < 65535]
    if cand:
        try:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=16) as ex:
                titles = dict(zip(cand, ex.map(_http_title, cand)))
        except Exception:  # noqa: BLE001
            titles = {}
        for p in sorted(cand):
            t = titles.get(p) or ""
            if not t:
                continue
            pre = pub.get(p, "")
            rows.append({
                "port": p,
                "name": t,
                "id": "",
                "alive": True,
                "prefix": pre,
                "url": ("https://%s/%s/" % (base, pre)) if pre else "",
                "path": "",
                "registered": False,
            })
    rows.sort(key=lambda x: (not x["alive"], not x.get("registered", True), x["port"]))
    return {"ok": True, "base": base, "count": len(rows), "rows": rows}


def all_projects() -> dict:
    """项目清单 = 导航库 projects 表（不是端口）。项目级的公开走这里。"""
    base = _base()
    try:
        projs = D._nav_projects()
    except Exception:
        projs = []
    pub = _published_map()
    doms = []
    try:
        doms = D.all_domains()
    except Exception:
        pass
    rows = []
    for p in projs:
        pid = p.get("id") or ""
        slug = p.get("public_slug") or ""
        mine = [d for d in doms if (d.get("project_id") or "") == pid
                and (d.get("status") or "active") != "retired"]
        ports = sorted({int(d["port"]) for d in mine if d.get("port")})
        prefix = ""
        for pfx in pub.values():
            if pfx.startswith("proj/") and slug and pfx.endswith(slug):
                prefix = pfx
                break
        rows.append({
            "id": pid,
            "name": p.get("name") or "",
            "slug": slug,
            "ports": ports,
            "domains": [{"host": d.get("host"), "url": D.url_of(d),
                         "port": d.get("port"), "purpose": d.get("purpose") or ""} for d in mine],
            "prefix": prefix,
            "url": ("https://%s/%s/" % (base, prefix)) if prefix else "",
        })
    return {"ok": True, "base": base, "count": len(rows), "rows": rows}


def _project_status_docs(proj: dict, extra: dict | None = None) -> str:
    """给一个项目生成「状态页」——讲它现在怎么样，不是讲它某个页面长什么样。"""
    import time as _t
    now = _t.strftime("%Y-%m-%d %H:%M:%S")
    name = proj.get("name") or proj.get("id") or "项目"
    slug = proj.get("slug") or ""
    pub = _published_map()
    listen = set()
    try:
        listen = set(PUBMOD.listening_ports())
    except Exception:
        pass

    lines = [
        "# %s · 项目状态" % name,
        "",
        "> 生成 %s　|　由「发布助手」按实时数据生成，不是手写。" % now,
        "> 这份文件讲的是**整个项目现在是什么状态**，不是某一个页面的截图。",
        "",
        "## 一、这是哪个项目",
        "",
        "- 名称：**%s**" % name,
        "- 项目 id：`%s`" % (proj.get("id") or "—"),
        "- 公开标识：`%s`" % (slug or "—"),
        "- 关联端口：%d 个" % len(proj.get("ports") or []),
        "",
        "## 二、它现在跑着什么（实时探测）",
        "",
    ]
    if proj.get("ports"):
        lines += ["| 端口 | 状态 | 公网入口 |", "|:--|:--|:--|"]
        for p in proj["ports"]:
            alive = p in listen
            pfx = pub.get(p, "")
            url = ("https://%s/%s/" % (_base(), pfx)) if pfx else "—（未公开）"
            lines.append("| %d | %s | %s |" % (p, "在线" if alive else "未监听", url))
    else:
        lines.append("（这个项目在域名台账里还没有绑定端口）")
    lines += ["", "## 三、公网可达的入口", ""]
    if proj.get("domains"):
        for d in proj["domains"]:
            lines.append("- %s — %s（端口 %s）" % (d.get("url") or "—",
                                                 d.get("purpose") or d.get("host") or "",
                                                 d.get("port") or "—"))
    else:
        lines.append("（暂无登记在册的公网域名）")
    lines += [
        "",
        "## 四、给 AI 的读法",
        "",
        "1. 先读本文件（项目全貌与当前状态）。",
        "2. 需要看结构就再读 `../llms.txt`（如果这个项目另外生成过说明书）。",
        "3. 想判断某个功能在不在，**不要只看端口在不在** —— 端口在线只说明进程活着。",
        "",
        "## 五、边界",
        "",
        "- 本页只包含状态摘要，**不含源码、不含密钥、不含正文数据**。",
        "- 端口「未监听」表示那一刻没开，不代表这个服务不存在。",
        "- 公网入口是只读反代（GET/HEAD），写操作会被拒绝。",
        "",
    ]
    md = "\n".join(lines)

    html = ["<!doctype html><meta charset=utf-8><title>%s · 项目状态</title>" % name,
            "<style>body{font:15px/1.7 -apple-system,'Segoe UI',sans-serif;max-width:820px;",
            "margin:40px auto;padding:0 18px;color:#1f2328;background:#fbfbfc}",
            "h1{font-size:22px}h2{font-size:15px;margin-top:28px;color:#0a6b3d}",
            "table{border-collapse:collapse;width:100%;font-size:14px}",
            "td,th{border:1px solid #e4e6eb;padding:6px 9px;text-align:left}",
            "th{background:#f2f3f5}code{background:#f2f3f5;padding:1px 5px;border-radius:3px}",
            ".muted{color:#7d848c;font-size:13px}</style>",
            "<h1>%s · 项目状态</h1>" % name,
            "<p class=muted>生成 %s　·　由发布助手按实时数据生成</p>" % now,
            "<h2>它现在跑着什么</h2>"]
    if proj.get("ports"):
        html.append("<table><tr><th>端口</th><th>状态</th><th>公网入口</th></tr>")
        for p in proj["ports"]:
            alive = p in listen
            pfx = pub.get(p, "")
            url = ("https://%s/%s/" % (_base(), pfx)) if pfx else "—"
            html.append("<tr><td>%d</td><td>%s</td><td>%s</td></tr>"
                        % (p, "在线" if alive else "未监听",
                           ("<a href='%s'>%s</a>" % (url, url)) if pfx else "未公开"))
        html.append("</table>")
    else:
        html.append("<p class=muted>这个项目在台账里还没有绑定端口。</p>")
    html += ["<h2>公网可达的入口</h2>", "<ul>"]
    for d in (proj.get("domains") or []):
        u = d.get("url") or ""
        html.append("<li><a href='%s'>%s</a> <span class=muted>%s</span></li>"
                    % (u, u, d.get("purpose") or ""))
    if not proj.get("domains"):
        html.append("<li class=muted>暂无登记在册的公网域名</li>")
    html += ["</ul>", "<p class=muted>只含状态摘要：无源码、无密钥、无正文。</p>"]
    return md, "\n".join(html)


def publish_project(pid: str) -> dict:
    """把一个项目的「状态」公开出去 —— 不是某个页面，是整个项目。"""
    with _LOCK:
        listing = all_projects()
        proj = None
        for r in listing["rows"]:
            if pid in (r["id"], r["slug"], r["name"]):
                proj = r
                break
        if not proj:
            return {"ok": False, "error": "没有这个项目：%s" % pid}
        slug = proj.get("slug") or ""
        if not slug:
            return {"ok": False, "error": "这个项目没有公开标识（public_slug），先在导航里给它设一个"}
        outdir = os.path.join(PUBMOD.DOC_ROOT, "proj-" + slug)
        os.makedirs(outdir, exist_ok=True)
        md, html = _project_status_docs(proj)
        with open(os.path.join(outdir, "status.md"), "w", encoding="utf-8") as f:
            f.write(md)
        with open(os.path.join(outdir, "index.html"), "w", encoding="utf-8") as f:
            f.write(html)
        with open(os.path.join(outdir, "llms.txt"), "w", encoding="utf-8") as f:
            f.write(md)

        port = 0
        try:
            st = json.load(open(PUBMOD.STATIC_STATE, encoding="utf-8"))
        except Exception:
            st = {}
        port = int(st.get(outdir) or 0)
        if not port or not PUBMOD.port_alive(port, timeout=0.3):
            port = PUBMOD._free_port()
            if not port:
                return {"ok": False, "error": "没有空闲端口"}
            if not PUBMOD._serve_dir(outdir, port):
                return {"ok": False, "error": "状态页服务没起来"}
            st[outdir] = port
            try:
                json.dump(st, open(PUBMOD.STATIC_STATE, "w", encoding="utf-8"),
                          ensure_ascii=False, indent=1)
            except OSError:
                pass

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            PUBMOD.cmd_publish(port, "proj/" + slug,
                               "%s · 项目状态" % (proj.get("name") or slug),
                               "整个项目的实时状态：端口、在线情况、公网入口。不含源码与正文。",
                               True)
        out = (buf.getvalue() or "").strip().splitlines()
        url = out[-1].strip() if out else ""
        return {"ok": bool(url), "url": url, "port": port, "slug": slug,
                "project": proj, "files": outdir}


# ── 查询 ────────────────────────────────────────────────────────────
def _prefix_of_port(port: int) -> tuple[str, dict] | tuple[str, None]:
    d = PUBMOD.load()
    for name, rec in (d.get("prefixes") or {}).items():
        if int(rec.get("port") or 0) == port and rec.get("enabled", True):
            return name, rec
    return "", None


def _service_of_port(port: int) -> dict:
    try:
        rec = store.find_by_port(port) or {}
    except Exception:
        rec = {}
    if not rec:
        return {}
    return {
        "id": rec.get("id") or "",
        "name": rec.get("title") or rec.get("name") or "",
        "kind": rec.get("kind") or rec.get("type") or "",
        "expect_running": bool(rec.get("expect_running", True)),
        "path": rec.get("cwd") or rec.get("path") or rec.get("command") or "",
    }


def _others_same_port(port: int) -> list[str]:
    """同一端口还有哪些前缀 —— 用来提醒「别重复申请」。"""
    d = PUBMOD.load()
    return [n for n, r in (d.get("prefixes") or {}).items()
            if int(r.get("port") or 0) == port and r.get("enabled", True)]


def _ledger_of_port(port: int) -> list[dict]:
    try:
        rows = D.for_port(port)
    except Exception:
        rows = []
    out = []
    for r in rows:
        if (r.get("status") or "active") == "retired":
            continue
        out.append({"host": r.get("host"), "path": r.get("url_path") or "/",
                    "url": D.url_of(r), "purpose": r.get("purpose") or "",
                    "checked": r.get("last_checked_at") or "",
                    "public_ok": r.get("public_ok")})
    return out


def _port_conflicts(port: int) -> list[str]:
    """端口台账里这个口有没有撞车（预留被占 / 同口两条登记）。"""
    try:
        reg = store.load_registry()
        conf = PORTS.conflicts(reg)
    except Exception:
        return []
    return conf.get(port, []) or []


def _base() -> str:
    return PUBMOD.base_domain(PUBMOD.load())


# ── 反向识别：公网 URL → 本机端口 ────────────────────────────────────
def _our_hosts() -> set[str]:
    """我们的公网域名集合 —— 全部从现成数据推断，不硬编码单一主机名。

    来源三处：① 公网前缀表的 base_domain（反代那台）
              ② 域名台账里每条的 host 与 root_domain（含别的隧道主机名，如 douyin.*）
              ③ 上面各主机名去掉一级标签后的根域（nav.x.com → x.com）
    """
    hosts: set[str] = set()
    try:
        hosts.add(_base().lower())
    except Exception:  # noqa: BLE001
        pass
    try:
        for r in D.all_domains():
            for k in ("host", "root_domain"):
                h = (r.get(k) or "").strip().lower()
                if h:
                    hosts.add(h)
    except Exception:  # noqa: BLE001
        pass
    for h in list(hosts):
        if h.count(".") >= 2:
            hosts.add(h.split(".", 1)[1])
    return {h for h in hosts if h}


def _is_our_host(host: str) -> bool:
    host = (host or "").lower()
    if not host:
        return False
    ours = _our_hosts()
    if host in ours:
        return True
    return any(host.endswith("." + o) for o in ours)


def _prefix_table() -> dict:
    try:
        d = PUBMOD.load()
    except Exception:  # noqa: BLE001
        return {}
    return {k: v for k, v in (d.get("prefixes") or {}).items() if v.get("enabled", True)}


def resolve_url(raw: str) -> dict:
    """把一条公网 URL 反查成本机端口。纯只读，查不到就 is_ours:false，不抛异常。

    判定顺序：
      ① host 必须属于我们的公网域名（前缀表 base_domain + 域名台账 host/root_domain）
      ② host 就是反代那台（base_domain）时，按前缀表做「最长前缀匹配」
         （前缀表支持 1–3 级，如 proj/douyin-kb，所以不能只取 path 第一段）
      ③ 否则按域名台账匹配 host + url_path 前缀（其它隧道主机名直连某个端口）
      ④ 都匹配不到 → is_ours:false（域名是我们的，但没挂任何端口）
    """
    out = {"ok": True, "is_ours": False, "url": raw or "", "host": "", "host_is_ours": False,
           "prefix": "", "port": 0, "local_url": "", "service_name": "", "title": "",
           "online": False, "public_url": ""}
    raw = (raw or "").strip()
    if not raw:
        return dict(out, ok=False, error="缺 url")
    try:
        u = urllib.parse.urlsplit(raw)
        host = (u.hostname or "").lower()
    except Exception as e:  # noqa: BLE001
        return dict(out, ok=False, error="URL 解析失败：%s" % e)
    if not host:
        return dict(out, ok=False, error="URL 里没有主机名")
    out["host"] = host
    out["host_is_ours"] = _is_our_host(host)
    if not out["host_is_ours"]:
        return out

    path = u.path or "/"
    if not path.startswith("/"):
        path = "/" + path
    segs = [s for s in path.split("/") if s]
    base = _base().lower()

    port, prefix, title = 0, "", ""
    rest = path

    # ② 前缀表最长匹配（只在反代那台主机上成立）
    if host == base:
        table = _prefix_table()
        best = ""
        for k in table:
            n = len(k.split("/"))
            if "/".join(segs[:n]) == k and len(k) > len(best):
                best = k
        if best:
            rec = table[best] or {}
            try:
                port = int(rec.get("port") or 0)
            except (TypeError, ValueError):
                port = 0
            prefix = best
            title = rec.get("title") or ""
            rest = path[len("/" + best):] or "/"
            if not rest.startswith("/"):
                rest = "/" + rest

    # ③ 域名台账：host + url_path 前缀（其它隧道主机名走这条）
    #
    # 反代那台主机（base_domain）特殊处理：它的路径是「前缀式路由」，
    # 只有登记过的前缀才有意义。若前缀没命中，就不能退回台账里那条 url_path=/
    # 的记录（那是导航首页本身）——否则 /not-exist-xyz/ 这种不存在的路径
    # 也会被错认成「是我们自己的系统，端口 9180」。只有真正的根路径 / 才算导航首页。
    if not port:
        only_root = (host == base and bool(segs))
        try:
            rows = D.all_domains()
        except Exception:  # noqa: BLE001
            rows = []
        best_row, best_len = None, -1
        for r in rows:
            if (r.get("host") or "").strip().lower() != host:
                continue
            rp = r.get("url_path") or "/"
            rsegs = [s for s in rp.split("/") if s]
            if only_root and not rsegs:
                continue
            if not rsegs:
                # 根路径（url_path=/）记录分两种语义，必须分开处理：
                #  · 反代主域名（base，即 nav.*）**带路径**访问时，任何未知路径都不许退回这条
                #    根记录 —— 否则 /随便写/ 都会被误判成 is_ours=true / port=9180。
                #  · 其余全部情况都应匹配：非 base 子域名（book / douyin / sys / doc …）
                #    本身就是一条完整入口，url_path=/ 正是它们的正确语义；访问 base 根 / 时
                #    也确实就是网关首页（9180）。原先一刀切 continue 会让这些全部失效，
                #    表现为插件「host_is_ours=true 但 port=0，不反馈本机端口」。
                if host == base and segs:
                    continue
            if "/".join(segs[:len(rsegs)]) != "/".join(rsegs):
                continue
            if len(rp) > best_len:
                best_row, best_len = r, len(rp)
        if best_row:
            try:
                port = int(best_row.get("port") or 0)
            except (TypeError, ValueError):
                port = 0
            prefix = "/".join([s for s in (best_row.get("url_path") or "/").split("/") if s])
            title = (best_row.get("purpose") or best_row.get("service_name") or "")
            if prefix:
                rest = path[len("/" + prefix):] or "/"
                if not rest.startswith("/"):
                    rest = "/" + rest

    if not port:
        return out                     # 域名是我们的，但没有任何端口对应

    svc = _service_of_port(port)
    local = "http://127.0.0.1:%d%s" % (port, rest or "/")
    if u.query:
        local += "?" + u.query
    if u.fragment:
        local += "#" + u.fragment

    out.update({
        "ok": True,
        "is_ours": True,
        "prefix": prefix,
        "port": port,
        "local_url": local,
        "service_name": svc.get("name") or title or "",
        "title": title or svc.get("name") or "",
        "online": PUBMOD.port_alive(port, timeout=0.35),
        "public_url": "https://%s/%s/" % (base, prefix) if prefix else raw,
    })
    return out


def info(port: int) -> dict:
    alive = PUBMOD.port_alive(port)
    name, rec = _prefix_of_port(port)
    base = _base()
    published = bool(name)
    url = "https://%s/%s/" % (base, name) if published else ""
    return {
        "ok": True,
        "port": port,
        "alive": alive,
        "published": published,
        "prefix": name,
        "title": (rec or {}).get("title") or "",
        "url": url,
        "llms": (url + "llms.txt") if published else "",
        "service": _service_of_port(port),
        "ledger": _ledger_of_port(port),
        "base": base,
        "same_port_prefixes": _others_same_port(port),
        "port_conflicts": _port_conflicts(port),
    }


def _enrich_ledger(port: int, url_path: str, svc: dict, prefix: str) -> None:
    """把「哪个服务」写回域名台账 —— 让控制中心那一页能看出归属，而不是只有端口号。"""
    if not svc.get("id"):
        return
    try:
        for r in D.all_domains():
            if ((r.get("host") or "").lower() == _base().lower()
                    and (r.get("url_path") or "/") == url_path):
                D.update(r["id"], {"service_id": svc["id"], "service_name": svc.get("name") or ""},
                         action="edit", actor="system")
                return
    except Exception:
        pass


def publish(port: int) -> dict:
    """发布一个端口。已发布就原样返回，不重复申请前缀。"""
    with _LOCK:
        name, rec = _prefix_of_port(port)
        if name:
            base = _base()
            return dict(info(port), ok=True, reused=True,
                        note="这个端口已经挂过，直接复用原地址，没有新建前缀")

        svc = _service_of_port(port)
        title = svc.get("name") or ""
        desc = ("由浏览器插件发起发布；服务：%s" % title) if title else "由浏览器插件发起发布"

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = PUBMOD.cmd_publish(port, "", title, desc, True)
        out = (buf.getvalue() or "").strip().splitlines()
        url = out[-1].strip() if out else ""

        # cmd_publish 的名字是自动推的，回头查一次拿到真实前缀
        name2, _rec2 = _prefix_of_port(port)
        base = _base()
        if not url and name2:
            url = "https://%s/%s/" % (base, name2)
        if name2:
            _enrich_ledger(port, "/%s/" % name2, svc, name2)
        res = info(port)
        res.update({"ok": rc == 0 and bool(url), "reused": False, "raw": out})
        return res


def unpublish(port: int) -> dict:
    with _LOCK:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            PUBMOD.cmd_remove(str(port))
        return dict(info(port), ok=True, removed=(buf.getvalue() or "").strip())


# ── HTTP ────────────────────────────────────────────────────────────
class H(BaseHTTPRequestHandler):
    server_version = "Fabuzhushou/" + VERSION

    def log_message(self, fmt, *args):        # 安静，不刷控制台
        pass

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "content-type")
        # Chrome 对「公网页面访问本机」会发私有网络预检；扩展虽然豁免，但加上无害
        self.send_header("Access-Control-Allow-Private-Network", "true")

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        path = u.path.rstrip("/") or "/"
        if path in ("/", "/api/ping", "/ping"):
            return self._json({"ok": True, "name": "发布助手", "version": VERSION,
                               "base": _base(), "port": PORT})
        if path in ("/api/port", "/api/info"):
            raw = (q.get("port") or [""])[0]
            try:
                p = int(raw)
            except ValueError:
                return self._json({"ok": False, "error": "port 必须是数字"}, 400)
            try:
                return self._json(info(p))
            except Exception as e:  # noqa: BLE001
                return self._json({"ok": False, "error": "%s: %s" % (type(e).__name__, e)}, 500)
        if path == "/api/resolve":
            raw = (q.get("url") or [""])[0]
            try:
                return self._json(resolve_url(raw))
            except Exception as e:  # noqa: BLE001
                # 查不到也必须是 is_ours:false，而不是 500
                return self._json({"ok": False, "is_ours": False, "url": raw,
                                   "error": "%s: %s" % (type(e).__name__, e)})
        if path == "/api/list":
            d = PUBMOD.load()
            rows = [{"prefix": k, "port": v.get("port"), "title": v.get("title"),
                     "url": "https://%s/%s/" % (_base(), k)}
                    for k, v in sorted((d.get("prefixes") or {}).items())]
            return self._json({"ok": True, "base": _base(), "rows": rows})
        if path == "/api/ports":
            try:
                return self._json(all_ports())
            except Exception as e:  # noqa: BLE001
                return self._json({"ok": False, "error": "%s: %s" % (type(e).__name__, e)}, 500)
        if path == "/api/projects":
            try:
                return self._json(all_projects())
            except Exception as e:  # noqa: BLE001
                return self._json({"ok": False, "error": "%s: %s" % (type(e).__name__, e)}, 500)
        return self._json({"ok": False, "error": "未知路径 %s" % path}, 404)

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        path = u.path.rstrip("/") or "/"
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b"{}"
        try:
            data = json.loads(body.decode("utf-8") or "{}")
        except Exception:
            data = {}
        if path == "/api/project/publish":
            pid = str(data.get("id") or data.get("slug") or "")
            if not pid:
                return self._json({"ok": False, "error": "缺 id"}, 400)
            try:
                return self._json(publish_project(pid))
            except Exception as e:  # noqa: BLE001
                return self._json({"ok": False, "error": "%s: %s" % (type(e).__name__, e)}, 500)
        try:
            port = int(data.get("port"))
        except (TypeError, ValueError):
            return self._json({"ok": False, "error": "缺 port"}, 400)
        try:
            if path == "/api/publish":
                return self._json(publish(port))
            if path == "/api/unpublish":
                return self._json(unpublish(port))
        except Exception as e:  # noqa: BLE001
            return self._json({"ok": False, "error": "%s: %s" % (type(e).__name__, e)}, 500)
        return self._json({"ok": False, "error": "未知路径 %s" % path}, 404)


class Srv(ThreadingHTTPServer):
    # Windows 上 allow_reuse_address=True 会让两个进程同时绑同一个端口，
    # 结果「看着起来了，实际没人应答」——9180 上已经踩过一次，这里直接关掉。
    allow_reuse_address = False
    daemon_threads = True


def main() -> int:
    try:
        srv = Srv(("127.0.0.1", PORT), H)
    except OSError as e:
        print("端口 %d 已被占用（可能已经有一份在跑）：%s" % (PORT, e), flush=True)
        return 3
    print("发布助手已启动：http://127.0.0.1:%d/api/ping" % PORT, flush=True)
    print("公网基址：https://%s" % _base(), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
