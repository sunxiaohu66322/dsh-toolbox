# -*- coding: utf-8 -*-
"""公网前缀发布器 —— 把本机任意端口挂到 nav.* 的公网前缀下。

为什么存在：cloudflared 是 token 模式，路由表在云端，本地改不了；而 nav.* 是唯一
可编程入口（9180）。9180 现在按 公网前缀.json 热读路由，所以「发布」= 写一行 JSON，
不重启、不碰 DNS、不碰隧道。

用法（在任意目录执行均可）：
  python 公网发布.py 9134          # ★ 极速：名字和标题自动推，冲突自动让路
  python 公网发布.py 项目 <目录>   # ★ 项目级：是网页就直接挂，是系统就先生成说明书
  python 公网发布.py 9134 -q       # 只打印一行地址
  python 公网发布.py 9134 -n map -t "任务地图" -d "说明"   # 想指定时才给
  python 公网发布.py 9134 -n proj/v2/map    # 多级前缀（1–3 级）
  python 公网发布.py -x 9134       # 按端口撤；也可以 撤销 map
  python 公网发布.py               # 列出「在监听但尚未发布」的端口
  python 公网发布.py 列表
  python 公网发布.py 体检 [前缀]

设计边界：
  · 上游只允许回环地址（127.0.0.1 / ::1 / localhost），不做任意 URL 转发。
  · 只读（GET/HEAD）。写接口/登录态不通过这条路走。
  · 前缀被别的端口占了不报错，自动 -2/-3 让路，保证一条命令一定成功。
  · 自动写一份 llms.txt 说明（给第三方 AI 的读法），省掉每次解释。
  · 顺手登记进「本地服务控制中心」的域名台账（domains.json），失败只告警不中断。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
PP = os.path.join(HERE, "公网前缀.json")
STATIC_STATE = os.path.join(HERE, "_静态服务.json")
DOC_ROOT = os.path.join(os.path.dirname(HERE), "公网说明书")
GENERATOR = os.path.join(HERE, "生成项目说明书.py")
NAV = "127.0.0.1"
NAV_PORT = 9180
DOMAINS_SRC = r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\本地服务控制中心"

# 前缀支持 1–3 级，用 / 分隔：map、proj/map、proj/v2/map
# 段内仍只允许小写字母/数字/下划线/连字符；总长 ≤ 64
PREFIX_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,30}(/[a-z0-9][a-z0-9_-]{0,30}){0,2}$")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,30}$")
# 与 服务器.py 的 PP_RESERVED 保持一致：这些前缀由 9180 自己的业务占用
RESERVED = {
    "api", "ui", "p", "ping", "health", "docs", "static", "assets",
    "douyin", "shanghuotai", "_pub", "favicon.ico",
}


# ── 基础 ────────────────────────────────────────────────────────────
def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def load() -> dict:
    with open(PP, "r", encoding="utf-8") as f:
        d = json.load(f)
    d.setdefault("prefixes", {})
    return d


def save(d: dict) -> None:
    d["updated_at"] = now_iso()
    tmp = PP + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    os.replace(tmp, PP)


def base_domain(d: dict | None = None) -> str:
    if d and d.get("base_domain"):
        return d["base_domain"]
    # 从 cloudflared 运行态反查哪条 hostname 指到 9180 —— 唯一权威来源
    try:
        raw = urllib.request.urlopen("http://127.0.0.1:20241/config", timeout=3).read()
        for r in json.loads(raw)["config"]["ingress"]:
            if (r.get("service") or "").endswith(":%d" % NAV_PORT) and r.get("hostname"):
                return r["hostname"]
    except Exception:  # noqa: BLE001
        pass
    return "nav.1319766413.lifestyle"


def port_alive(port: int, host: str = "127.0.0.1", timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def listening_ports() -> list[int]:
    """本机所有 TCP 监听端口（只用 netstat，不引依赖）。"""
    import subprocess
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    r = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True,
                       text=True, creationflags=flags)
    out = set()
    for line in (r.stdout or "").splitlines():
        p = line.split()
        if len(p) >= 4 and p[3] == "LISTENING":
            try:
                out.add(int(p[1].rsplit(":", 1)[1]))
            except (ValueError, IndexError):
                pass
    return sorted(out)


def http_get(url: str, timeout: float = 12.0) -> tuple[int, bytes]:
    req = urllib.request.Request(url, headers={"User-Agent": "gongwang-fabu/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as e:  # noqa: BLE001
        return 0, ("%s: %s" % (type(e).__name__, e)).encode("utf-8", "ignore")


# ── 台账对接（用户要的「接到端口管理器上」）─────────────────────────
def register_domain(host: str, url_path: str, port: int, purpose: str,
                    description: str) -> dict:
    try:
        if DOMAINS_SRC not in sys.path:
            sys.path.insert(0, DOMAINS_SRC)
        from app import domains as D  # noqa: N813
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "台账模块加载失败: %s: %s" % (type(e).__name__, e)}
    try:
        for r in D.all_domains():
            if ((r.get("host") or "").lower() == host.lower()
                    and (r.get("url_path") or "/") == url_path):
                D.update(r["id"], {"port": port,
                                   "purpose": purpose or "",
                                   "description": description or ""},
                         action="edit", actor="system")
                return {"ok": True, "action": "updated", "id": r["id"]}
        res = D.add(host=host, url_path=url_path, port=port,
                    purpose=purpose or "", description=description or "",
                    source="公网发布",
                    evidence="9180 按 公网前缀.json 反代到 127.0.0.1:%d" % port)
        return dict(res, action="added")
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}


def unregister_domain(host: str, url_path: str) -> dict:
    try:
        if DOMAINS_SRC not in sys.path:
            sys.path.insert(0, DOMAINS_SRC)
        from app import domains as D  # noqa: N813
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)}
    try:
        for r in D.all_domains():
            if ((r.get("host") or "").lower() == host.lower()
                    and (r.get("url_path") or "/") == url_path):
                return D.remove(r["id"])
        return {"ok": False, "error": "台账里没有这条"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)}


# ── 命令 ────────────────────────────────────────────────────────────
def cmd_list() -> int:
    d = load()
    base = base_domain(d)
    rows = sorted(d["prefixes"].items())
    if not rows:
        print("注册表为空。先跑： python 公网发布.py 发布 <端口> -n <前缀>")
        return 0
    print("公网基址: https://%s" % base)
    print("%-14s %-6s %-8s %-9s %s" % ("前缀", "端口", "上游", "本机", "标题"))
    print("-" * 78)
    for name, r in rows:
        port = int(r.get("port") or 0)
        alive = "在跑" if port_alive(port) else "未监听"
        print("%-14s %-6d %-8s %-9s %s"
              % ("/" + name, port, r.get("upstream_host") or "-", alive,
                 r.get("title") or ""))
    print("\n共 %d 条。公网地址 = https://%s/<前缀>/" % (len(rows), base))
    return 0


def port_pid(port: int):
    """取监听该端口的 PID。"""
    import subprocess
    try:
        out = subprocess.run(["netstat", "-ano", "-p", "TCP"],
                             capture_output=True, text=True, timeout=8,
                             encoding="utf-8", errors="ignore").stdout
    except Exception:
        return None
    hit = None
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[0].upper() == "TCP" and parts[3].upper() == "LISTENING":
            if parts[1].rsplit(":", 1)[-1] == str(port):
                try:
                    hit = int(parts[4])
                except ValueError:
                    pass
    return hit


def auto_title(port: int) -> str:
    """自动取标题：上游 <title> → 进程名 → 端口。不需要人填。"""
    try:
        _s, body = http_get("http://127.0.0.1:%d/" % port, timeout=4.0)
        m = re.search(rb"<title[^>]*>(.*?)</title>", body, re.I | re.S)
        if m:
            t = re.sub(r"\s+", " ", m.group(1).decode("utf-8", "ignore")).strip()
            if t:
                return t[:80]
    except Exception:
        pass
    pid = port_pid(port)
    if pid:
        import subprocess
        try:
            out = subprocess.run(
                ["tasklist", "/FI", "PID eq %d" % pid, "/FO", "CSV", "/NH"],
                capture_output=True, text=True, timeout=8,
                encoding="utf-8", errors="ignore").stdout
            name = out.strip().split('","')[0].strip('"').strip()
            if name and "." in name:
                return "%s（本机 %d）" % (name, port)
        except Exception:
            pass
    return "本机 %d 端口" % port


def auto_slug(port: int, title: str) -> str:
    """自动起前缀：标题里的拉丁词 → 没有就 p<端口>。"""
    words = re.findall(r"[a-z0-9]+", (title or "").lower())
    drop = {"localhost", "index", "home", "http", "https", "127", "0", "1",
            "app", "web", "page", "html", "www"}
    words = [w for w in words if w not in drop and len(w) >= 2][:3]
    if words:
        s = "-".join(words)[:28].strip("-_")
        if s and SLUG_RE.match(s):
            return s
    return "p%d" % port


def free_slug(d: dict, want: str, port: int) -> str:
    """前缀被别的端口占了 → 自动让路 -2 / -3 …，不报错不打断。"""
    def taken(n: str) -> bool:
        if n in RESERVED:
            return True
        rec = d["prefixes"].get(n)
        return bool(rec) and int(rec.get("port") or 0) != port

    if not taken(want):
        return want
    for i in range(2, 11):
        cand = "%s-%d" % (want, i)
        if len(cand) <= 31 and SLUG_RE.match(cand) and not taken(cand):
            return cand
    for i in range(1, 100):
        cand = "p%d-%d" % (port, i)
        if not taken(cand):
            return cand
    return "p%d" % port


def build_llms(name: str, port: int, title: str, desc: str, base: str,
               alive: bool) -> str:
    """给第三方 AI 的基础说明。上游没自带 llms.txt 时，它看到的就是这份。"""
    url = "https://%s/%s/" % (base, name)
    lines = [
        "# %s" % (title or ("本机 %d 端口" % port)),
        "",
        "这是本机 127.0.0.1:%d 上的服务，经「项目导航」反代在公网前缀 /%s 下。" % (port, name),
        "用途：让人或第三方 AI 直接看真实页面与只读数据，不必靠截图。",
        "",
        "## 入口",
        "",
        "- 页面   %s" % url,
        "- 本说明 %sllms.txt" % url,
        "",
        "## 边界",
        "",
        "- 只接受 GET / HEAD；写操作返回 405。",
        "- 反代层不缓存，改本机文件即刻生效。",
        "",
    ]
    if desc:
        lines[4:4] = ["", "## 说明", "", desc.strip()]
    if not alive:
        lines += ["## 注意", "", "发布时本机 %d 未监听，上游起来之前这里会 502。" % port, ""]
    return "\n".join(lines)


def cmd_publish(port: int, name: str = "", title: str = "",
                desc: str = "", quiet: bool = False) -> int:
    """一条命令发布。名字/标题能自动推就自动推，前缀冲突自动让路。"""
    d = load()
    base = base_domain(d)
    if not (1 <= port <= 65535):
        print("端口非法: %s" % port)
        return 2

    alive = port_alive(port)
    if not title:
        title = auto_title(port) if alive else ("本机 %d 端口" % port)
    if not name:
        name = auto_slug(port, title)
    name = name.strip().strip("/").lower()
    if not PREFIX_RE.match(name) or len(name) > 64:
        print("前缀不合规: %r（1–3 级，如 map 或 proj/map；段内用小写字母/数字/_/-）" % name)
        return 2
    final = free_slug(d, name, port)
    if final != name and not quiet:
        print("  （/%s 被占用，自动改用 /%s）" % (name, final))
    name = final

    cur = d["prefixes"].get(name) or {}
    d["prefixes"][name] = {
        "port": port,
        "upstream_host": "127.0.0.1",
        "title": title,
        "notes": desc,
        "allow_post": False,
        "created_at": cur.get("created_at") or now_iso(),
        "enabled": True,
        "llms": build_llms(name, port, title, desc, base, alive),
    }
    save(d)

    pub_url = "https://%s/%s/" % (base, name)
    s1 = s3 = -1
    if alive:
        s1, _b1 = http_get("http://%s:%d/%s/" % (NAV, NAV_PORT, name), timeout=8.0)
        s3, _b3 = http_get(pub_url, timeout=15.0)
    reg = register_domain(base, "/%s/" % name, port, title, desc or "")
    if not reg.get("ok") and not quiet:
        print("  （台账未登记，不影响入口：%s）" % reg.get("error"))

    if quiet:
        print(pub_url)
        return 0 if (not alive or s3 == 200) else 1

    print("")
    print("  %s" % pub_url)
    if alive:
        print("  本机 %s · 公网 %s" % (s1, s3))
        if s1 != 200:
            print("  ⚠ 本机这一段不通，先看上游服务本身")
        elif s3 != 200:
            print("  ⚠ 本机通、公网不通 —— 边缘层，稍等重试一次即可")
    else:
        print("  ⚠ 上游 %d 没监听；服务起来就自动通，不用重新发布" % port)
    print("")
    print("  给第三方 AI 一句：请读 %sllms.txt 了解这个系统，再读 %s" % (pub_url, pub_url))
    return 0 if (not alive or s3 == 200) else 1


# ── 项目级发布：自动判断「挂页面」还是「写说明书」 ──────────────────
BACKEND_ENTRIES = ("main.py", "app.py", "run.py", "run.pyw", "server.py",
                   "manage.py", "index.js", "main.js", "server.js", "main.ts", "go.mod")


def _slug_from_path(proj: str) -> str:
    """目录名里的英文词优先；纯中文目录名用稳定短哈希，保证同名同前缀。"""
    base = os.path.basename(proj.rstrip("\\/")) or "proj"
    words = [w for w in re.findall(r"[a-z][a-z0-9]*", base.lower())
             if w not in {"test", "src", "www", "app", "dist", "build", "new"}][:3]
    if words:
        s = "-".join(words)[:28].strip("-_")
        if s and SLUG_RE.match(s):
            return s
    return "sys-%s" % hashlib.md5(proj.encode("utf-8")).hexdigest()[:4]


def _title_of_page(path: str, fallback: str) -> str:
    try:
        head = open(path, encoding="utf-8", errors="replace").read(4000)
        m = re.search(r"<title[^>]*>(.*?)</title>", head, re.I | re.S)
        if m:
            t = re.sub(r"\s+", " ", m.group(1)).strip()
            if t:
                return t[:48]
    except OSError:
        pass
    return fallback


def _free_port(lo: int = 19190, hi: int = 19399) -> int:
    for p in range(lo, hi):
        if not port_alive(p, timeout=0.2):
            return p
    return 0


def _serve_dir(directory: str, port: int) -> bool:
    subprocess.Popen(
        [sys.executable, "-m", "http.server", str(port),
         "--bind", "127.0.0.1", "--directory", directory],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    for _ in range(60):
        if port_alive(port, timeout=0.3):
            return True
        time.sleep(0.15)
    return False


def _run_generator(proj: str, out: str, name: str, generic: bool) -> int:
    cmd = [sys.executable, GENERATOR, "--proj", proj, "--out", out, "--name", name]
    if generic:
        cmd.append("--generic")
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=180,
                           encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        print("  ⚠ 说明书生成超时（180 秒）")
        return 3
    if p.returncode != 0:
        print("  ⚠ 说明书生成失败：")
        print((p.stdout or "")[-800:] + (p.stderr or "")[-800:])
    return p.returncode


def cmd_project(raw: str, name: str = "", title: str = "", desc: str = "",
                quiet: bool = False, mode: str = "auto") -> int:
    """一个项目挂出去：能当网页看就直接挂，是套系统就先写说明书再挂。

    mode: auto（自动判断）| site（强制当静态站）| doc（强制写说明书）
    """
    proj = os.path.abspath(os.path.expanduser(raw))
    if not os.path.isdir(proj):
        print("目录不存在: %s" % proj)
        return 2

    base_name = os.path.basename(proj.rstrip("\\/")) or "项目"
    idx = ""
    for cand in ("index.html", "dist/index.html", "build/index.html", "public/index.html"):
        p = os.path.join(proj, *cand.split("/"))
        if os.path.isfile(p):
            idx = p
            break
    backends = [f for f in BACKEND_ENTRIES if os.path.isfile(os.path.join(proj, f))]
    has_inkos = os.path.isfile(os.path.join(proj, "inkos.json"))

    if mode == "auto":
        kind = "站点" if (idx and not backends and not has_inkos) else "说明书"
    else:
        kind = "站点" if mode == "site" else "说明书"

    if not quiet:
        print("  项目：%s" % proj)
        print("  自动识别：%s" % (
            "静态页面 —— 直接挂" if kind == "站点"
            else "系统/后端 —— 先生成说明书（架构 + 目录 + 端口 + 扩展点）再挂"))
        print("  依据：index.html=%s · 后端入口=%s · inkos.json=%s"
              % ("有" if idx else "无",
                 ("、".join(backends[:3]) if backends else "无"),
                 "有" if has_inkos else "无"))

    # ---- 决定要服务的目录
    if kind == "站点":
        root = os.path.dirname(idx)
    else:
        slug = re.sub(r"[^a-z0-9_-]", "", name or "") or _slug_from_path(proj)
        out = os.path.join(DOC_ROOT, slug)
        os.makedirs(DOC_ROOT, exist_ok=True)
        if not quiet:
            print("  正在生成说明书（约 5–20 秒）…")
        rc = _run_generator(proj, out, base_name, generic=not has_inkos)
        if rc != 0 or not os.path.isfile(os.path.join(out, "llms.txt")):
            print("  ⚠ 说明书没生成成功，改用原始目录直接挂（不含架构文档）")
            root = proj
        else:
            root = out
            if not quiet:
                n = sum(1 for _f in os.scandir(out))
                print("  说明书已生成：%s（%d 项）" % (out, n))

    # ---- 起静态服务（同目录复用上次的端口，别堆一堆）
    st = {}
    try:
        st = json.load(open(STATIC_STATE, encoding="utf-8"))
    except Exception:
        st = {}
    port = int(st.get(root) or 0)
    if not port or not port_alive(port, timeout=0.3):
        port = _free_port()
        if not port:
            print("找不到空闲端口（19190–19398 全占）")
            return 2
        ok = _serve_dir(root, port)
        if not ok:
            print("静态服务没起来：%s → %d" % (root, port))
            return 2
        st[root] = port
        try:
            json.dump(st, open(STATIC_STATE, "w", encoding="utf-8"),
                      ensure_ascii=False, indent=1)
        except OSError:
            pass
        if not quiet:
            print("  静态服务：127.0.0.1:%d → %s" % (port, root))
    elif not quiet:
        print("  静态服务已在跑：127.0.0.1:%d → %s" % (port, root))

    if not title:
        title = (_title_of_page(idx, base_name) if kind == "站点" else base_name)
    if not desc:
        desc = ("本项目说明书（架构/目录/端口/扩展点），供外部 AI 读结构。"
                if kind == "说明书" else "本项目的静态页面。")
    if not name:
        name = _slug_from_path(proj)
    return cmd_publish(port, name, title, desc, quiet)


def _project_args(rest: list[str]) -> int:
    if not rest:
        print("用法: python 公网发布.py 项目 <目录> [ -n 前缀 ] [ -t 标题 ] [ -d 说明 ] [ -q ] [ --前端 | --说明书 ]")
        return 2
    path = rest[0]
    name = title = desc = ""
    quiet = False
    mode = "auto"
    i = 1
    while i < len(rest):
        a = rest[i]
        if a in ("-n", "--name", "--名") and i + 1 < len(rest):
            name = rest[i + 1]; i += 2
        elif a in ("-t", "--title", "--标题") and i + 1 < len(rest):
            title = rest[i + 1]; i += 2
        elif a in ("-d", "--desc", "--说明") and i + 1 < len(rest):
            desc = rest[i + 1]; i += 2
        elif a in ("-q", "--quiet", "--静"):
            quiet = True; i += 1
        elif a in ("--前端", "--site", "--front"):
            mode = "site"; i += 1
        elif a in ("--说明书", "--doc"):
            mode = "doc"; i += 1
        else:
            i += 1
    return cmd_project(path, name, title, desc, quiet, mode)


def cmd_remove(target: str) -> int:
    """target 可以是前缀，也可以是端口号（按端口撤）。"""
    d = load()
    t = str(target).strip().strip("/").lower()
    if t.isdigit():
        p = int(t)
        names = [k for k, v in d["prefixes"].items() if int(v.get("port") or 0) == p]
        if not names:
            print("没有端口 %d 对应的公网前缀" % p)
            return 2
    else:
        if t not in d["prefixes"]:
            print("注册表里没有前缀 %r" % t)
            return 2
        names = [t]
    base = base_domain(d)
    for n in names:
        d["prefixes"].pop(n, None)
    save(d)
    for n in names:
        unregister_domain(base, "/%s/" % n)
        print("已撤 https://%s/%s/" % (base, n))
    return 0


def cmd_check(only: str = "") -> int:
    d = load()
    base = base_domain(d)
    rows = sorted(d["prefixes"].items())
    if only:
        rows = [(k, v) for k, v in rows if k == only.strip("/").lower()]
    if not rows:
        print("没有可体检的条目")
        return 2
    bad = 0
    print("公网基址: https://%s\n" % base)
    print("%-12s %-6s %-8s %-6s %-8s %s" % ("前缀", "端口", "上游", "本机", "公网", "说明"))
    print("-" * 84)
    for name, r in rows:
        port = int(r.get("port") or 0)
        up = "在跑" if port_alive(port) else "未监听"
        s_loc, _ = http_get("http://%s:%d/%s/" % (NAV, NAV_PORT, name))
        s_pub, b_pub = http_get("https://%s/%s/" % (base, name))
        note = ""
        if s_pub != 200:
            bad += 1
            if s_pub == 502:
                try:
                    note = json.loads(b_pub.decode("utf-8", "ignore")).get("detail", "")[:40]
                except Exception:  # noqa: BLE001
                    note = "502"
                if not port_alive(port):
                    note = "上游没起"
            else:
                note = (b_pub[:40].decode("utf-8", "ignore") or "").replace("\n", " ")
        print("%-12s %-6d %-8s %-6s %-8s %s"
              % ("/" + name, port, up, s_loc, s_pub, note))
    print("\n%d 条，%d 条公网不通。" % (len(rows), bad))
    return 0 if bad == 0 else 1


def cmd_idle() -> int:
    """列出「在监听但还没发布」的端口 —— 发布前先看这个。"""
    d = load()
    published = {int(r.get("port") or 0) for r in d["prefixes"].values()}
    # 只留业务端口：低端系统口(≤8000)与 Windows RPC 动态段没有发布价值，
    # 混在里面只会让列表没法看。
    def business(p: int) -> bool:
        if p <= 8000:
            return False
        if 10496 <= p <= 10600 or 13500 <= p <= 13520:
            return False
        return True
    ports = [p for p in listening_ports() if p not in published and business(p)]
    print("已在公网发布: %s" % (", ".join("/" + k for k in sorted(d["prefixes"])) or "（无）"))
    print("\n在监听、尚未发布、值得发布的端口（%d 个）：" % len(ports))
    for p in ports:
        print("  %-6d  → python 公网发布.py %d" % (p, p))
    print("\n直接跑上面那条就行：名字和标题会自动推，前缀撞了会自动让路。")
    return 0


def _publish_args(rest: list[str]) -> int:
    if not rest:
        print("用法: python 公网发布.py <端口> [-n 前缀] [-t 标题] [-d 说明] [-q]")
        return 2
    try:
        port = int(rest[0])
    except ValueError:
        print("端口必须是数字: %r" % rest[0])
        return 2
    name = title = desc = ""
    quiet = False
    i = 1
    while i < len(rest):
        a = rest[i]
        if a in ("-n", "--name", "--名") and i + 1 < len(rest):
            name = rest[i + 1]; i += 2
        elif a in ("-t", "--title", "--标题") and i + 1 < len(rest):
            title = rest[i + 1]; i += 2
        elif a in ("-d", "--desc", "--说明") and i + 1 < len(rest):
            desc = rest[i + 1]; i += 2
        elif a in ("-q", "--quiet", "--静"):
            quiet = True; i += 1
        else:
            i += 1
    return cmd_publish(port, name, title, desc, quiet)


def main(argv: list[str]) -> int:
    args = argv[1:]
    if not args:
        return cmd_idle()
    cmd = args[0].lower()
    # 极速入口：python 公网发布.py 9134  ← 名字和标题都自动推
    if cmd.isdigit():
        return _publish_args(args)
    if cmd in ("列表", "ls", "list"):
        return cmd_list()
    if cmd in ("体检", "check"):
        return cmd_check(args[1] if len(args) > 1 else "")
    if cmd in ("撤销", "rm", "remove", "delete", "-x", "--rm"):
        if len(args) < 2:
            print("用法: python 公网发布.py 撤销 <前缀|端口>")
            return 2
        return cmd_remove(args[1])
    if cmd in ("发布", "pub", "publish", "add"):
        return _publish_args(args[1:])
    if cmd in ("项目", "挂", "proj", "project", "应用"):
        return _project_args(args[1:])
    print("未知命令: %r\n可用: <端口>（直接发布）/ 项目 <目录>（自动挂页面或写说明书）"
          "/ 撤销 <前缀|端口> / 列表 / 体检" % cmd)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
