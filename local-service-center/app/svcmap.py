"""资产 ↔ 服务 对照表（把「目录/文件」和「端口/进程」对起来）。

为什么要单独一张表：两页的数据来源完全不同 ——
  · 资产台账来自 101 资产管理器的历史快照（265 条，多数是 D:\\SimonApp 时代的目录）
  · 本机服务来自端口扫描 + 手工登记（153 条，都是当前在听的端口）
两条记录常常指的是同一个项目，但**它们的字段里没有共同的主键**（服务的启动目录 153 条里只有 1 条填了）。
所以在中间放一张对照表，每条候选都带「依据」，人可以确认或否决；确认过的进 manual 文件，
重新生成不会覆盖人的判断。

四类依据（只认硬证据，名称相似单独标低分，不冒充结论）：
  ① path  服务真实的 exe / 工作目录（运行进程 → 计划任务 → 登记字段，按可信度取第一个）
           与资产路径有包含关系 → 高
  ② port  资产文字里写着某个服务的端口号 → 高
  ③ name  名称去掉通用词后仍有实义词重合 → 中（两个及以上实义词）/ 低（只有一个）
  ④ host  101 的资产（/home/simon、/opt …）与标了 (103) 的服务对不上 → 直接剔除并注明，
           这一条是为了「区分」：把 101 上的东西和本机的端口硬凑成一对，比不显示更糟。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time

from .paths import DATA_DIR

MAP_PATH = DATA_DIR / "assets" / "svc_map.json"
MANUAL_PATH = DATA_DIR / "assets" / "svc_map_manual.json"

# 名称里的通用词：这些词重合不算「同一个东西」
STOP = {
    "服务", "系统", "端口", "工具", "管理", "管理器", "知识库", "项目", "配置", "数据",
    "文档", "技能", "备份", "监控", "主", "口", "版", "新", "旧", "未知", "自建",
    "service", "services", "server", "system", "tool", "tools", "manager", "manage",
    "web", "webui", "api", "app", "node", "python", "pythonw", "exe", "js", "json",
    "test", "tests", "demo", "tmp", "temp", "new", "old", "main", "core", "local",
    "bridge", "gateway", "dashboard", "monitor", "proxy", "port", "ports", "registry",
    # 下面这批是实测撞出来的噪音词：两条记录都含这些词，但根本不是同一个东西
    "health", "watch", "watchdog", "code", "claude", "agent", "agents", "mcp",
    "http", "https", "ftp", "ssh", "rpa", "github", "windows", "linux", "check",
    "备用", "辅口", "未知服务", "技能", "插件", "浏览器", "采集", "数据采集",
}


# ---------------------------------------------------------------- 读写真源
def load_map() -> dict:
    try:
        with open(MAP_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def save_map(d: dict) -> None:
    MAP_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = str(MAP_PATH) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, MAP_PATH)


def load_manual() -> dict:
    """{asset_id: {service_id: True/False}} —— True=人确认是同一个，False=人否决过。"""
    try:
        with open(MANUAL_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def save_manual(d: dict) -> None:
    MANUAL_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = str(MANUAL_PATH) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, MANUAL_PATH)


def set_manual(asset_id: str, service_id: str, ok: bool) -> None:
    m = load_manual()
    slot = m.setdefault(str(asset_id), {})
    slot[str(service_id)] = bool(ok)
    save_manual(m)


# ---------------------------------------------------------------- 规范化与相似度
def _norm(s: str) -> str:
    s = (s or "").lower()
    s = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", " ", s)
    return " ".join(s.split())


def _keys(s: str) -> set[str]:
    """实义词集合：ascii 词长 ≥ 3、汉字串长 ≥ 2，去掉通用词。"""
    out: set[str] = set()
    for tok in _norm(s).split():
        if tok in STOP or len(tok) < 2:
            continue
        if re.fullmatch(r"[0-9]+", tok):
            continue
        if re.fullmatch(r"[a-z]+", tok) and len(tok) < 3:
            continue
        if re.fullmatch(r"[\u4e00-\u9fff]+", tok) and len(tok) < 2:
            continue
        out.add(tok)
    return out


def _soft_keys(s: str) -> set[str]:
    """补一遍「连着写的名字」：把空格去掉，让 'Hermes Gateway 日志增强' 与 'Hermes Gateway' 能对上。"""
    flat = _norm(s).replace(" ", "")
    return {flat} if len(flat) >= 4 else set()


def name_score(asset: dict, service: dict) -> tuple[int, list[str]]:
    """名称相似度。只认「有辨识度」的词重合，否则一片噪音。

    实测教训：按「任意实义词重合」评，`everything-claude-code` 会撞上 `claude-code-direct`、
    `系统健康检查` 会撞上 `hermes-watchdog` —— 都只是共用了 claude / code / health 这种词。
    辨识度判据：ascii 词长 ≥ 6，或汉字串长 ≥ 4（如「任务线整理」「思源笔记渲染」）。
    """
    an = " ".join(str(asset.get(k) or "") for k in ("name", "cn_name", "path"))
    sn = " ".join(str(service.get(k) or "") for k in ("name", "notes"))
    ak, sk = _keys(an), _keys(sn)
    shared = ak & sk

    def distinctive(t: str) -> bool:
        return len(t) >= 6 if re.fullmatch(r"[a-z0-9]+", t) else len(t) >= 4

    d = sorted(t for t in shared if distinctive(t))
    if len(d) >= 2:
        return 2, d[:4]
    if d:
        return 1, d[:4]
    return 0, []


# ---------------------------------------------------------------- 主机区分
def asset_host(asset: dict) -> str:
    p = (asset.get("path") or "")
    h = (asset.get("host") or "").strip().lower()
    if p.startswith("/home/") or p.startswith("/opt/") or p.startswith("/mnt/") or p.startswith("/etc/"):
        return "101"
    if re.match(r"^[a-zA-Z]:[\\/]", p):
        return "103"
    if h:
        return h
    return ""


def service_host(service: dict) -> str:
    n = str(service.get("name") or "")
    if "(103)" in n:
        return "103"
    if "(101)" in n:
        return "101"
    return "103"  # 本机服务表默认是 103


# ---------------------------------------------------------------- 服务的真实路径证据
def _norm_path(p: str) -> str:
    return (p or "").strip().replace("/", "\\").rstrip("\\").lower()


def _proc_paths(pid: int) -> list[str]:
    try:
        import psutil
        p = psutil.Process(pid)
        out = [p.exe()]
        try:
            out.append(p.cwd())
        except Exception:
            pass
        return [x for x in out if x]
    except Exception:
        return []


def _task_paths(task_name: str) -> tuple[list[str], str]:
    """读计划任务真实的 exe / 工作目录。返回 (路径列表, 原始说明)。"""
    try:
        r = subprocess.run(
            ["schtasks", "/query", "/tn", task_name, "/xml"],
            capture_output=True, timeout=8, creationflags=0x08000000,
        )
        if r.returncode != 0:
            return [], ""
        xml = r.stdout.decode("utf-8", "ignore")
    except Exception:
        return [], ""
    ex = re.search(r"<Command>(.*?)</Command>", xml, re.S)
    wd = re.search(r"<WorkingDirectory>(.*?)</WorkingDirectory>", xml, re.S)
    ps = [(ex.group(1).strip() if ex else ""), (wd.group(1).strip() if wd else "")]
    return [x for x in ps if x], "计划任务 " + task_name


def service_paths(service: dict, live: dict | None = None) -> tuple[list[str], str]:
    """按可信度取：① 正在运行的进程 → ② 计划任务定义 → ③ 登记里的启动路径。"""
    live = live or {}
    try:
        port = int(service.get("port") or 0)
    except Exception:
        port = 0
    pid = live.get(port)
    if pid:
        ps = _proc_paths(pid)
        if ps:
            return ps, f"运行进程 pid={pid}"
    tn = (service.get("task_name") or "").strip()
    if tn:
        ps, why = _task_paths(tn)
        if ps:
            return ps, why
    ps = [(service.get("start_exe") or ""), (service.get("start_cwd") or "")]
    ps = [x for x in ps if x.strip()]
    if ps:
        return ps, "登记字段"
    return [], ""


# ---------------------------------------------------------------- 证据 → 候选
def build(assets: list[dict], services: list[dict], live: dict | None = None,
          only_high_mid: bool = True) -> dict:
    live = live or {}
    svc_paths = {str(s.get("id") or s.get("port")): service_paths(s, live) for s in services}
    svc_port = {}
    for s in services:
        try:
            p = int(s.get("port") or 0)
        except Exception:
            p = 0
        if p >= 1024:
            svc_port.setdefault(p, []).append(s)

    links: list[dict] = []
    dropped: list[dict] = []
    refs: list[dict] = []
    for a in assets:
        aid = str(a.get("id") or "")
        apath = _norm_path(a.get("path") or "")
        ah = asset_host(a)
        raw = " ".join(str(a.get(k) or "") for k in ("name", "cn_name", "desc", "tags", "path"))
        # 「自己的口」只认这两种写法：`端口 8648` / `port 8090` / `127.0.0.1:18765`。
        # 裸数字（`记忆管家8791`、`9120哨兵`）是**提到别人的口**，不能当成「它就是那个服务」。
        self_ports = {int(x) for x in re.findall(r"(?:端口|port)\s*[:：]?\s*(\d{2,5})", raw, re.I)}
        self_ports |= {int(x) for x in re.findall(r"127\.0\.0\.1[:：](\d{2,5})", raw)}
        any_ports = {int(x) for x in re.findall(r"(?<!\d)(\d{4,5})(?!\d)", _norm(raw))}
        for s in services:
            sid = str(s.get("id") or s.get("port"))
            ev: list[dict] = []
            score = 0
            # ① 路径
            for p in svc_paths.get(sid, ([], ""))[0]:
                np_ = _norm_path(p)
                if apath and np_ and (np_ == apath or np_.startswith(apath + "\\") or apath.startswith(np_ + "\\")):
                    ev.append({"lens": "path", "detail": f"{svc_paths[sid][1]}：{p}"})
                    score += 3
                    break
            # ② 端口（只认「自己的口」）
            try:
                sport = int(s.get("port") or 0)
            except Exception:
                sport = 0
            if sport in self_ports:
                ev.append({"lens": "port", "detail": f"资产的说明里写着「端口 {sport}」"})
                score += 3
            elif sport in any_ports:
                refs.append({"asset_id": aid, "port": sport,
                             "detail": f"说明里提到端口 {sport}（看起来是依赖/别人的口，不当作同一个东西）"})
            # ③ 名称
            ns, shared = name_score(a, s)
            if ns:
                ev.append({"lens": "name", "detail": "名称重合：" + "、".join(shared[:4])})
                score += ns
            # ④ 主机
            sh = service_host(s)
            if ah and sh and ah != sh:
                if ev:
                    dropped.append({"asset_id": aid, "service_id": sid, "why": f"主机不同（{ah} vs {sh}）",
                                    "evidence": ev})
                continue
            if not ev:
                continue
            conf = "high" if score >= 3 else ("mid" if score >= 2 else "low")
            if only_high_mid and conf == "low":
                dropped.append({"asset_id": aid, "service_id": sid, "why": "只有弱名称重合", "evidence": ev})
                continue
            links.append({
                "asset_id": aid, "service_id": sid,
                "port": s.get("port"), "service_name": s.get("name") or "",
                "score": score, "confidence": conf, "evidence": ev,
            })
    links.sort(key=lambda x: (-x["score"], x["asset_id"]))
    stat = {"high": 0, "mid": 0, "low": 0}
    for l in links:
        stat[l["confidence"]] = stat.get(l["confidence"], 0) + 1
    assets_hit = len({l["asset_id"] for l in links})
    return {
        "generated_at": int(time.time()),
        "generated_text": time.strftime("%Y-%m-%d %H:%M", time.localtime()),
        "links": links,
        "dropped": dropped,
        "stats": {
            **stat,
            "links": len(links),
            "assets_total": len(assets),
            "assets_hit": assets_hit,
            "services_total": len(services),
            "services_with_path_proof": sum(1 for v in svc_paths.values() if v[0]),
            "dropped": len(dropped),
        },
    }


# ---------------------------------------------------------------- 给界面用
def candidates_for(asset_id: str, data: dict | None = None) -> list[dict]:
    """某条资产的候选服务：人确认过的排最前，人否决过的不返回。"""
    data = data if data is not None else load_map()
    man = load_manual().get(str(asset_id)) or {}
    out = []
    for l in (data.get("links") or []):
        if l.get("asset_id") != str(asset_id):
            continue
        if man.get(str(l.get("service_id"))) is False:
            continue
        item = dict(l)
        item["confirmed"] = man.get(str(l.get("service_id"))) is True
        out.append(item)
    out.sort(key=lambda x: (not x.get("confirmed"), -int(x.get("score") or 0)))
    return out


def summary_text(data: dict | None = None) -> str:
    data = data if data is not None else load_map()
    st = data.get("stats") or {}
    when = data.get("generated_text") or "还没生成"
    man = load_manual()
    yes = sum(1 for v in man.values() for x in v.values() if x)
    return (f"资产↔服务：高 {st.get('high', 0)} · 中 {st.get('mid', 0)} · "
            f"已人工确认 {yes} 条（{when} 生成）")
