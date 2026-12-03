"""扫描层：本机 TCP 监听 → 真实进程 → 服务身份 → 健康检查。

只扫描本机监听端口（不碰局域网、不做外联探测）。
"""
from __future__ import annotations

import re
import socket
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

import psutil

from . import store

# 这些进程属于操作系统，端口归入「系统端口」折叠区
SYSTEM_PROCESS_NAMES = {
    "system", "system idle process", "registry", "smss.exe", "csrss.exe",
    "wininit.exe", "services.exe", "lsass.exe", "winlogon.exe", "svchost.exe",
    "dwm.exe", "fontdrvhost.exe", "spoolsv.exe", "lsm.exe", "sihost.exe",
    "mpssvc.exe", "securityhealthservice.exe",
}

STATUS_LABELS: dict[str, tuple[str, str]] = {
    "healthy": ("正常运行", "#07c160"),
    "listening": ("监听中（未配健康检查）", "#0a84ff"),
    "unhealthy": ("端口在监听但健康检查失败", "#e5484d"),
    "stopped": ("已停止（端口未监听）", "#8a8f99"),
    "exited": ("进程已退出", "#f5a524"),
    "unknown": ("无法确定状态", "#8a8f99"),
    "monitor_only": ("仅监控（未配启停）", "#7c5cff"),
    "discovered": ("自动发现（未登记）", "#7c5cff"),
}

# 列表里的短标签（长文本只用在详情页）
STATUS_SHORT: dict[str, str] = {
    "healthy": "正常",
    "listening": "监听中",
    "unhealthy": "异常",
    "stopped": "已停止",
    "exited": "已退出",
    "unknown": "未知",
    "monitor_only": "仅监控",
    "discovered": "未登记",
}

_HTTP_TITLE_RE = re.compile(rb"<title[^>]*>(.*?)</title>", re.I | re.S)


@dataclass
class Listener:
    pid: int | None
    ip: str
    port: int
    name: str = ""
    exe: str = ""
    cmdline: str = ""
    cwd: str = ""
    user: str = ""
    create_time: float = 0.0
    svc_name: str = ""
    svc_display: str = ""
    read_error: str = ""

    @property
    def addr(self) -> str:
        return f"{self.ip}:{self.port}"

    @property
    def is_system(self) -> bool:
        if self.pid is not None and self.pid <= 4:
            return True
        return (self.name or "").lower() in SYSTEM_PROCESS_NAMES

    @property
    def display_name(self) -> str:
        return self.svc_display or self.svc_name or self.name or "未知进程"


@dataclass
class ServiceState:
    rec: dict
    status: str
    listening: bool = False
    managed: bool = False
    owner: Listener | None = None
    health: dict | None = None
    detail: str = ""
    last_check: float = 0.0

    @property
    def status_text(self) -> str:
        return STATUS_LABELS.get(self.status, ("未知", "#8a8f99"))[0]

    @property
    def status_short(self) -> str:
        return STATUS_SHORT.get(self.status, "未知")

    @property
    def status_color(self) -> str:
        return STATUS_LABELS.get(self.status, ("未知", "#8a8f99"))[1]


@dataclass
class Snapshot:
    ts: float = 0.0
    listeners: list[Listener] = field(default_factory=list)
    services: list[ServiceState] = field(default_factory=list)
    discovered: list[Listener] = field(default_factory=list)
    system_ports: list[Listener] = field(default_factory=list)
    summary: dict[str, int] = field(default_factory=dict)
    elapsed: float = 0.0
    error: str = ""

    def by_id(self) -> dict[str, ServiceState]:
        return {s.rec["id"]: s for s in self.services}

    def listener_for(self, rec: dict) -> Listener | None:
        for s in self.services:
            if s.rec["id"] == rec.get("id"):
                return s.owner
        return None

    def all_rows(self) -> list[dict]:
        """列表页用的合并视图：已登记服务 + 自动发现端口。"""
        rows: list[dict] = []
        for s in self.services:
            rows.append({
                "kind_row": "service",
                "id": s.rec["id"],
                "title": s.rec["name"] or f"端口 {s.rec['port']}",
                "addr": f"{s.rec['ip']}:{s.rec['port']}" if s.rec.get("port") else "未绑定端口",
                "status": s.status,
                "status_text": s.status_text,
                "status_short": s.status_short,
                "color": s.status_color,
                "pid": (s.owner.pid if s.owner else None),
                "managed": s.managed,
                "rec": s.rec,
                "state": s,
            })
        for lst in self.discovered:
            rows.append({
                "kind_row": "discovered",
                "id": f"port-{lst.port}-{lst.pid}",
                "title": lst.display_name,
                "addr": lst.addr,
                "status": "discovered",
                "status_text": "自动发现（未登记）",
                "status_short": "未登记",
                "color": "#7c5cff",
                "pid": lst.pid,
                "managed": False,
                "rec": None,
                "state": lst,
            })
        return rows


# ---------------------------------------------------------------- 采集
def _svc_pid_map() -> dict[int, tuple[str, str, str]]:
    out: dict[int, tuple[str, str, str]] = {}
    try:
        for s in psutil.win_service_iter():
            try:
                d = s.as_dict()
            except Exception:
                continue
            pid = d.get("pid") or 0
            if pid:
                out[int(pid)] = (d.get("name", "") or "", d.get("display_name", "") or "",
                                 d.get("status", "") or "")
    except Exception:
        pass
    return out


def _fill_process(listener: Listener) -> None:
    if not listener.pid:
        return
    try:
        p = psutil.Process(listener.pid)
        listener.name = p.name()
    except psutil.NoSuchProcess:
        listener.read_error = "进程已不存在（端口可能被回收）"
        return
    except psutil.AccessDenied:
        listener.read_error = "权限不足，无法读取该进程"
        return
    except Exception as e:
        listener.read_error = f"读取进程失败：{e}"
        return

    denied = 0
    for attr in ("exe", "cmdline"):
        try:
            val = getattr(p, attr)()
            if attr == "cmdline":
                listener.cmdline = " ".join(val)
            else:
                listener.exe = val or ""
        except psutil.AccessDenied:
            denied += 1
        except Exception:
            pass
    # 工作目录/用户名读不到属正常情况（很多进程就是不给读），不当作错误
    for attr in ("cwd", "username"):
        try:
            val = getattr(p, attr)()
            if attr == "cwd":
                listener.cwd = val or ""
            else:
                listener.user = val or ""
        except Exception:
            pass
    if denied >= 2:
        listener.read_error = "程序路径与启动命令读取被系统拒绝（该进程通常由计划任务在另一会话启动）"
    try:
        listener.create_time = p.create_time()
    except Exception:
        pass


def collect_listeners() -> list[Listener]:
    """取所有 TCP LISTEN 记录，按 (pid, port) 去重，优先保留 IPv4 绑定。"""
    try:
        conns = psutil.net_connections(kind="tcp")
    except Exception as e:
        raise RuntimeError(f"读取本机端口失败：{e}")
    svc = _svc_pid_map()
    best: dict[tuple[int | None, int], Listener] = {}
    for c in conns:
        if c.status != psutil.CONN_LISTEN or not c.laddr:
            continue
        ip, port = c.laddr.ip, c.laddr.port
        if ip and "%" in ip:
            ip = ip.split("%")[0]
        key = (c.pid, port)
        cand = Listener(pid=c.pid, ip=ip, port=port)
        if c.pid and c.pid in svc:
            cand.svc_name, cand.svc_display, _ = svc[c.pid]
        old = best.get(key)
        if old is None or (old.ip == "::" and ip != "::"):
            best[key] = cand
    listeners = list(best.values())
    # 同一 pid 只查一次进程信息
    cache: dict[int, None] = {}
    for l in listeners:
        if l.pid and l.pid not in cache:
            _fill_process(l)
            cache[l.pid] = None
        elif l.pid:
            same = next((x for x in listeners if x.pid == l.pid), None)
            if same and same is not l:
                for a in ("name", "exe", "cmdline", "cwd", "user", "create_time", "read_error"):
                    setattr(l, a, getattr(same, a))
        else:
            l.name = "（无法确定进程）"
            l.read_error = "系统未返回该端口的属主进程"
    listeners.sort(key=lambda x: x.port)
    return listeners


# ---------------------------------------------------------------- 空闲端口（原 18801 端口管理器迁入）
def free_port_ranges(start: int = 9100, end: int = 9399,
                     reserved: set[int] | None = None,
                     min_len: int = 1) -> list[tuple[int, int]]:
    """找出区间内没人监听、也没被登记占用的连续端口段。

    旧端口管理器有 /api/alloc-next（分配下一个可用端口），但它是"分配即占用"，
    这里只告诉你哪些口空着，不占位 —— 要用哪个仍然由你决定。
    """
    busy: set[int] = set(reserved or ())
    try:
        for c in psutil.net_connections(kind="tcp"):
            if c.laddr:
                busy.add(c.laddr.port)
    except Exception:
        return []
    out: list[tuple[int, int]] = []
    run_start: int | None = None
    for p in range(start, end + 1):
        if p in busy:
            if run_start is not None and p - run_start >= min_len:
                out.append((run_start, p - 1))
            run_start = None
        elif run_start is None:
            run_start = p
    if run_start is not None and end - run_start + 1 >= min_len:
        out.append((run_start, end))
    return out


# ---------------------------------------------------------------- 健康检查
def tcp_check(ip: str, port: int, timeout: float = 1.2) -> bool:
    host = ip if ip not in ("0.0.0.0", "::", "") else "127.0.0.1"
    if host.startswith("169.254"):
        host = "127.0.0.1"
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except Exception:
        return False


def _decode_title(raw: bytes) -> str:
    m = _HTTP_TITLE_RE.search(raw)
    if not m:
        return ""
    body = m.group(1)
    for enc in ("utf-8", "gbk", "latin-1"):
        try:
            return body.decode(enc, errors="ignore").strip()[:80]
        except Exception:
            continue
    return ""


def http_probe(url: str, timeout: float = 2.0) -> dict:
    """HTTP 健康检查：2xx/3xx 视为正常，同时尽量取出页面标题。"""
    t0 = time.time()
    out = {"ok": False, "status": None, "title": "", "error": "", "elapsed": 0.0, "url": url}
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "LocalServiceCenter/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            out["status"] = getattr(r, "status", None) or r.getcode()
            raw = r.read(32768)
            out["ok"] = 200 <= int(out["status"]) < 400
            out["title"] = _decode_title(raw)
    except urllib.error.HTTPError as e:
        out["status"] = e.code
        out["ok"] = 200 <= int(e.code) < 400
        out["error"] = f"HTTP {e.code} {e.reason}"
    except urllib.error.URLError as e:
        out["error"] = f"连接失败：{getattr(e, 'reason', e)}"
    except Exception as e:
        out["error"] = f"{type(e).__name__}: {e}"
    out["elapsed"] = round(time.time() - t0, 3)
    return out


def guess_title(port: int, ip: str, timeout: float = 1.0) -> dict:
    """对未登记的端口做一次轻量 HTTP 探测，拿到标题用于识别身份。"""
    host = "127.0.0.1" if ip in ("0.0.0.0", "::", "") else ip
    res = http_probe(f"http://{host}:{port}/", timeout=timeout)
    return res


def _pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        return psutil.Process(int(pid)).is_running()
    except Exception:
        return False


# ---------------------------------------------------------------- 主扫描
def scan(registry: list[dict], settings: dict, manual: bool = False) -> Snapshot:
    t0 = time.time()
    snap = Snapshot(ts=time.time())
    try:
        listeners = collect_listeners()
    except Exception as e:
        snap.error = str(e)
        snap.elapsed = round(time.time() - t0, 2)
        return snap

    snap.listeners = listeners
    registered_ports = {int(r["port"]) for r in registry if r.get("port")}
    port_owner: dict[int, Listener] = {}
    for l in listeners:
        if l.port not in port_owner or port_owner[l.port].ip == "::":
            port_owner[l.port] = l

    meta = store.load_meta()
    meta_dirty = False
    runtime = store.load_runtime()
    timeout = float(settings.get("http_timeout") or 2.0)

    # ---- 已登记服务：并行健康检查
    health_jobs: dict[str, tuple[str, float]] = {}
    for rec in registry:
        url = (rec.get("health_url") or "").strip()
        if url and int(rec["port"] or 0) == 0:
            health_jobs[rec["id"]] = (url, timeout)
        elif url and int(rec["port"] or 0) in port_owner:
            health_jobs[rec["id"]] = (url, timeout)
    health_res: dict[str, dict] = {}
    if health_jobs:
        with ThreadPoolExecutor(max_workers=min(10, len(health_jobs))) as ex:
            futures = {sid: ex.submit(http_probe, u, t) for sid, (u, t) in health_jobs.items()}
            for sid, fut in futures.items():
                try:
                    health_res[sid] = fut.result(timeout=timeout + 3)
                except Exception as e:
                    health_res[sid] = {"ok": False, "error": str(e), "status": None, "title": ""}

    for rec in registry:
        sid = rec["id"]
        port = int(rec.get("port") or 0)
        owner = port_owner.get(port)
        health = health_res.get(sid)
        rt = runtime.get(sid) or {}
        managed = rec.get("start_mode") != "none" or rec.get("stop_mode") != "none"

        if owner is not None:
            status = "healthy" if (health and health.get("ok")) else ("unhealthy" if health else "listening")
        else:
            last_pid = rt.get("pid")
            if last_pid and not _pid_alive(last_pid):
                status = "exited"
            elif not managed:
                status = "monitor_only"
            else:
                status = "stopped"

        detail = []
        if owner is not None:
            detail.append(f"端口 {port} 正在监听，属主进程 {owner.name}({owner.pid})")
            if health:
                detail.append(f"健康检查 {'通过' if health.get('ok') else '失败'}：{health.get('error') or ('HTTP ' + str(health.get('status')))}")
            else:
                detail.append("未配置健康检查地址，仅按端口监听判断")
        else:
            detail.append(f"端口 {port} 当前没有监听")
            if rt.get("pid"):
                detail.append(f"上次记录的进程 {rt.get('pid')} 已不存在")
            if not managed:
                detail.append("该服务未配置启动方式，只能监控")
        rec_state = ServiceState(
            rec=rec, status=status, listening=owner is not None, managed=managed,
            owner=owner, health=health, detail="；".join(detail), last_check=time.time(),
        )
        snap.services.append(rec_state)

        if owner is not None:
            runtime[sid] = {"pid": owner.pid, "last_seen": time.time(), "last_status": status}
        elif rt:
            rt["last_status"] = status
            rt["last_seen"] = rt.get("last_seen") or time.time()
            runtime[sid] = rt

    # ---- 未登记端口：区分「系统端口」与「自动发现」
    probe_targets = []
    for l in listeners:
        if l.port in registered_ports:
            continue
        if l.is_system:
            snap.system_ports.append(l)
            continue
        snap.discovered.append(l)
        key = f"{l.port}"
        cached = meta.get(key) or {}
        stale = (not cached) or manual or cached.get("exe") != (l.exe or l.name)
        if stale:
            probe_targets.append(l)
        else:
            l.svc_display = cached.get("title") or l.svc_display

    if probe_targets:
        with ThreadPoolExecutor(max_workers=min(12, len(probe_targets))) as ex:
            futs = {l.port: ex.submit(guess_title, l.port, l.ip, 0.8) for l in probe_targets}
            for l in probe_targets:
                try:
                    res = futs[l.port].result(timeout=3)
                except Exception:
                    res = {"title": ""}
                title = (res or {}).get("title") or ""
                meta[str(l.port)] = {"title": title, "exe": l.exe or l.name, "ts": time.time()}
                meta_dirty = True
                if title and not l.svc_display:
                    l.svc_display = title
    if meta_dirty:
        store.save_meta(meta)
    store.save_runtime(runtime)

    # ---- 汇总
    running = sum(1 for s in snap.services if s.listening)
    unhealthy = sum(1 for s in snap.services if s.status == "unhealthy")
    healthy = sum(1 for s in snap.services if s.status in ("healthy", "listening"))
    stopped = sum(1 for s in snap.services if s.status in ("stopped", "exited"))
    unknown = sum(1 for s in snap.services if s.status == "unknown")
    unmanaged = sum(1 for s in snap.services if not s.managed)
    snap.summary = {
        "registered": len(snap.services),
        "running": running,
        "healthy": healthy,
        "unhealthy": unhealthy,
        "stopped": stopped,
        "unknown": unknown,
        "unmanaged": unmanaged,
        "listeners": len(listeners),
        "port_count": len({l.port for l in listeners}),
        "discovered": len(snap.discovered),
        "system_ports": len(snap.system_ports),
    }
    snap.elapsed = round(time.time() - t0, 2)
    return snap
