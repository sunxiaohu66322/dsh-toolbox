"""端口说明（门牌）读取层：让每个端口都能说清「我是干什么的」。

四级来源，按可信度从高到低：
  ① 门牌库 JSON（<workspace>\\项目门牌\\门牌库\\<port>.json）
     —— 人工整理（confidence=curated）或扫描器自动立的草稿（confidence=auto）
  ② 端口自带 /llms.txt —— 服务自己挂的自我说明（plate.mount()）
  ③ 内置词典 —— 按进程名 / 命令行特征识别常见软件端口（浏览器调试口、代理、模型服务等）
  ④ 现场探测兜底 —— 只有进程名 + 命令行 + 页面标题

不联网、不外联，只读本机文件与本机端口。
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import paths

CACHE_TTL = 300.0
_cache: dict[int, tuple[float, dict]] = {}

# ---------------------------------------------------------------- 路径定位
def _workspace_roots() -> list[Path]:
    """可能的 workspace 根目录（打包后 exe 在 dist\\<app>\\ 下，要往上找）。"""
    cands: list[Path] = []

    # 1) 显式配置
    try:
        st = json.loads((paths.SETTINGS_FILE).read_text(encoding="utf-8"))
        p = (st or {}).get("doorplate_dir")
        if p:
            cands.append(Path(p))
    except Exception:
        pass

    # 2) 环境变量
    for k in ("DSH_WORKSPACE", "DSH_WORKSPACE_ROOT"):
        v = os.environ.get(k)
        if v:
            cands.append(Path(v))

    # 3) 从 APP_DIR 往上逐层找「项目门牌\门牌库」
    base = paths.APP_DIR
    for up in range(0, 6):
        root = base
        for _ in range(up):
            root = root.parent
        cands.append(root)

    out: list[Path] = []
    for c in cands:
        # 已经是「门牌库」本身
        if c.name == "门牌库" and c.is_dir():
            out.append(c)
        for sub in (c / "项目门牌" / "门牌库", c / "门牌库"):
            if sub.is_dir():
                out.append(sub)
    # 去重保序
    seen, uniq = set(), []
    for p in out:
        rp = str(p.resolve()) if p.exists() else str(p)
        if rp not in seen:
            seen.add(rp)
            uniq.append(p)
    return uniq


def doorplate_dir() -> Path | None:
    dirs = _workspace_roots()
    return dirs[0] if dirs else None


# ---------------------------------------------------------------- ① 门牌库
def _load_plate_json(port: int) -> dict | None:
    for d in _workspace_roots():
        f = d / f"{port}.json"
        if f.is_file():
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            if isinstance(data, dict):
                data["_file"] = str(f)
                return data
    return None


# ---------------------------------------------------------------- ② llms.txt
_LLMS_PATH = "/llms.txt"

# 这些内容说明 /llms.txt 拿回来的其实是错误页，不能当说明
_BAD_LLMS_MARKERS = (
    "404 not found", "not found", "403 forbidden", "502 bad gateway",
    "500 internal", "400 bad request", "<!doctype html", "<html",
)


def _probe_llms(port: int, timeout: float = 1.0) -> str:
    """探测 <port>/llms.txt。

    有些自制 HTTP 服务对任意路径都回 200，body 却是「404 Not Found」或一张 HTML 错误页。
    那种不能当说明用 —— 必须过滤掉，否则详情页会显示「说明：404 Not Found」。
    """
    for host in ("127.0.0.1",):
        url = f"http://{host}:{port}{_LLMS_PATH}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "LocalServiceCenter/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read(20000)
            txt = raw.decode("utf-8", errors="ignore").strip()
            if not txt or len(txt) < 20:
                return ""
            low = txt[:500].lower()
            if any(b in low for b in _BAD_LLMS_MARKERS):
                return ""
            return txt
        except Exception:
            continue
    return ""



# ---------------------------------------------------------------- ③ 内置词典
# 按进程名识别（优先于按端口），因为软件端口会变，进程不会。
_PROC_RULES: list[tuple[re.Pattern, dict]] = [
    # 浏览器 / CDP
    (re.compile(r"^(tabbit|chrome|chromium|msedge|brave|vivaldi|opera)\.exe$", re.I), {
        "name": "浏览器的远程调试口（CDP）",
        "purpose": "Chromium 内核浏览器的 DevTools 调试端口。程序或 AI 通过它直接控制浏览器："
                   "打开页面、读取网页内容、点击填表、抓网络接口。它不提供网页，"
                   "用浏览器打开只会看到一行调试列表。",
        "tech": "CDP over HTTP / WebSocket",
        "gotchas": ["调试口等于浏览器的最高控制权，别把它暴露到局域网",
                    "要连它需先关掉浏览器或带 --remote-debugging-port 启动",
                    "登录态属于浏览器 profile，采集时直接复用、不用重新登录"],
    }),
    # 代理内核
    (re.compile(r"(clash|mihomo|sing-box|v2ray|xray|verge)", re.I), {
        "name": "代理内核（Clash / Mihomo 一类）",
        "purpose": "本机科学上网代理的本地入口。浏览器的系统代理和别的程序都指向这里；"
                   "它按规则决定哪些流量走代理、哪些直连。",
        "tech": "HTTP / SOCKS5 代理",
        "gotchas": ["关掉它之后所有走代理的软件都会断外网",
                    "端口的混合口（HTTP+SOCKS）常见于 7890/7891"],
    }),
    # 模型服务
    (re.compile(r"^ollama(\.exe)?$|ollama", re.I), {
        "name": "Ollama 本地模型服务",
        "purpose": "本机跑大模型（文本/视觉/嵌入）的服务。别的程序通过 HTTP 接口让它推理。",
        "tech": "HTTP /api/generate /api/chat /api/embed",
        "gotchas": ["模型权重不在这里，在 %USERPROFILE%\\\\.ollama\\\\models",
                    "首次调用要加载权重，会明显变慢"],
    }),
    (re.compile(r"(llama-server|llama\.cpp|llamafile|main\.exe)", re.I), {
        "name": "llama.cpp 模型服务",
        "purpose": "本机用 llama.cpp 直接跑 GGUF 模型的服务，兼容 OpenAI 接口。",
        "tech": "HTTP（OpenAI 兼容）",
        "gotchas": ["和 Ollama 抢同一张显卡，两个同时开容易爆显存"],
    }),
    # Node / Python 通用
    (re.compile(r"^node(\.exe)?$", re.I), {
        "name": "Node.js 服务",
        "purpose": "以 Node.js 运行的服务（网页、API、构建工具或桌面应用的运行时代理）。",
        "tech": "HTTP / WebSocket",
        "gotchas": ["同一台机器上常有多个 node 进程，按端口和启动目录区分"],
    }),
    (re.compile(r"^python(w)?(\.exe)?$", re.I), {
        "name": "Python 服务",
        "purpose": "以 Python 运行的本机服务。具体用途看启动命令里的 .py 文件名。",
        "tech": "HTTP / TCP",
        "gotchas": ["pythonw.exe 是无窗口版，出错时窗口不弹，只能看日志"],
    }),
    (re.compile(r"^java(w)?(\.exe)?$", re.I), {
        "name": "Java 服务",
        "purpose": "以 Java 运行的服务（常见于中间件、后台管理系统）。",
        "tech": "HTTP / TCP",
        "gotchas": ["启动慢，停止时可能卡住需要等待"],
    }),
    # 聊天 / 办公
    (re.compile(r"^(weixin|wechat)", re.I), {
        "name": "微信",
        "purpose": "微信客户端的本地通信端口，用于接收消息、文件传输等。",
        "tech": "私有 TCP / HTTP",
        "gotchas": ["不是网页服务，浏览器打不开"],
    }),
    (re.compile(r"^dingtalk|^wework", re.I), {
        "name": "钉钉 / 企业微信",
        "purpose": "办公软件的本地通信端口。",
        "tech": "私有 TCP",
        "gotchas": ["不是网页服务"],
    }),
    # 远程控制 / 工具
    (re.compile(r"sunlogin|向日葵", re.I), {
        "name": "向日葵远程控制",
        "purpose": "远程桌面软件的本机端口，用于被远程连接或中转。",
        "tech": "私有 TCP / UDP",
        "gotchas": ["不需要远程时建议关掉，减少暴露面"],
    }),
    (re.compile(r"^everything", re.I), {
        "name": "Everything 文件索引",
        "purpose": "Everything 的本地 HTTP 接口，可按文件名毫秒级搜索全盘。",
        "tech": "HTTP（ETP / HTTP Server）",
        "gotchas": ["只按文件名匹配，不搜文件内容"],
    }),
    (re.compile(r"^ditto", re.I), {
        "name": "Ditto 剪贴板",
        "purpose": "剪贴板历史工具的本地接口。",
        "tech": "私有 TCP",
        "gotchas": ["不是网页服务"],
    }),
    (re.compile(r"^filezilla", re.I), {
        "name": "FileZilla FTP 服务",
        "purpose": "FTP 服务器（文件传输），被动模式会额外占用一段端口。",
        "tech": "FTP",
        "gotchas": ["被动模式端口范围要一起放行"],
    }),
    (re.compile(r"^adb(\.exe)?$", re.I), {
        "name": "ADB 安卓调试桥",
        "purpose": "连接安卓手机/模拟器的调试通道，用于自动点击、截图、装应用。",
        "tech": "ADB 协议（TCP）",
        "gotchas": ["多台设备时要用 -s 指定序列号"],
    }),
    (re.compile(r"^sshd(\.exe)?$", re.I), {
        "name": "SSH 远程登录服务",
        "purpose": "Windows 自带的 OpenSSH 服务端，允许别的机器用 SSH 登录这台电脑（含 sftp/scp 传文件）。",
        "tech": "SSH（TCP 22）",
        "gotchas": ["这是登录通道，拿到它就等于拿到本机账户权限",
                    "往外网暴露前先改成密钥登录并关掉口令登录"],
    }),
    (re.compile(r"edrservice|edragent|edrservice\.exe", re.I), {
        "name": "EDR 终端安全软件",
        "purpose": "企业终端防护（EDR）Agent 的本地通信端口，用于状态上报与策略下发。",
        "tech": "私有 TCP / HTTPS",
        "gotchas": ["不要结束，会影响终端安全合规"],
    }),
    (re.compile(r"mitmdump|mitmproxy", re.I), {
        "name": "mitmproxy 抓包代理",
        "purpose": "中间人抓包工具，让程序流量经过它以便查看请求。",
        "tech": "HTTP / HTTPS 代理",
        "gotchas": ["装过它的证书后，被代理的流量可被解密——用完要收证书"],
    }),
    # 系统
    (re.compile(r"^svchost(\.exe)?$", re.I), {
        "name": "Windows 系统服务",
        "purpose": "系统共用宿主进程承载的某项服务（打印、远程桌面、设备发现等）。",
        "tech": "系统协议",
        "gotchas": ["不要随意结束，会影响系统功能"],
    }),
    (re.compile(r"^system$|^lsass|^services\.exe$|^wininit", re.I), {
        "name": "Windows 核心系统进程",
        "purpose": "操作系统自身组件，不是应用服务。",
        "tech": "系统协议",
        "gotchas": ["绝对不要结束"],
    }),
    (re.compile(r"^nssm", re.I), {
        "name": "NSSM 服务包装器",
        "purpose": "把普通程序包装成 Windows 服务的工具，本身不是业务服务。",
        "tech": "Windows 服务宿主",
        "gotchas": ["停止这类服务常会卡在 STOP_PENDING"],
    }),
]

# 按端口兜底（进程识别不到时用；只写高确定性的）
_PORT_RULES: dict[int, dict] = {
    9222: {"name": "浏览器的远程调试口（CDP）",
           "purpose": "Chromium 内核浏览器的 DevTools 调试端口，程序或 AI 通过它控制浏览器。",
           "tech": "CDP over HTTP / WebSocket"},
    7890: {"name": "代理内核本地入口", "purpose": "HTTP 代理默认端口。", "tech": "HTTP 代理"},
    7891: {"name": "代理内核 SOCKS 入口", "purpose": "SOCKS5 代理默认端口。", "tech": "SOCKS5"},
    11434: {"name": "Ollama 本地模型服务", "purpose": "本机大模型推理服务。", "tech": "HTTP"},
    8080: {"name": "llama.cpp 模型服务", "purpose": "GGUF 模型推理服务（OpenAI 兼容）。", "tech": "HTTP"},
}

SOURCE_LABELS = {
    "plate_curated": ("门牌（人工整理）", "#07c160"),
    "plate_auto": ("门牌（自动草稿）", "#f5a524"),
    "llms": ("服务自带说明", "#0a84ff"),
    "builtin": ("内置词典（软件端口）", "#7c5cff"),
    "probe": ("现场探测", "#8a8f99"),
    "none": ("无说明", "#8a8f99"),
}


# ---------------------------------------------------------------- 主入口
def describe(port: int, listener=None, use_llms: bool = True) -> dict:
    """返回该端口的说明。

    listener: scanner.Listener（可为 None）
    返回 {name, purpose, tech, entry, gotchas, source, source_text, color,
          confidence, file, llms_url}
    """
    port = int(port or 0)
    now = time.time()
    hit = _cache.get(port)
    if hit and now - hit[0] < CACHE_TTL:
        return hit[1]

    proc = ""
    cmd = ""
    title = ""
    if listener is not None:
        proc = (getattr(listener, "name", "") or "")
        cmd = (getattr(listener, "cmdline", "") or "")
        title = (getattr(listener, "svc_display", "") or "")

    info: dict = {
        "port": port, "name": "", "purpose": "", "tech": "", "entry": "",
        "gotchas": [], "source": "none", "confidence": "", "file": "",
        "llms_url": "", "project_path": "", "related": [],
    }

    # ① 门牌库
    plate = _load_plate_json(port)
    if plate:
        conf = (plate.get("confidence") or "").lower()
        info.update({
            "name": plate.get("name") or "",
            "purpose": plate.get("purpose") or "",
            "tech": plate.get("tech") or "",
            "entry": plate.get("entry") or "",
            "gotchas": [g for g in (plate.get("gotchas") or []) if g][:5],
            "source": "plate_curated" if conf == "curated" else "plate_auto",
            "confidence": conf,
            "file": plate.get("_file", ""),
            "project_path": plate.get("project_path") or "",
            "related": plate.get("related_ports") or [],
        })

    # ② llms.txt（门牌缺失或门牌是草稿时，用服务的自述补充 purpose）
    if use_llms and (not info["purpose"] or info["source"] == "plate_auto"):
        txt = _probe_llms(port, timeout=0.9)
        if txt:
            info["llms_url"] = f"http://127.0.0.1:{port}/llms.txt"
            if not info["name"]:
                first = txt.splitlines()[0].strip("# ").strip()
                info["name"] = first[:60]
            # 取前若干行作为说明（去掉 markdown 标题符号）
            lines = [re.sub(r"^[#>*\-\s]+", "", l).strip() for l in txt.splitlines()]
            body = " ".join(x for x in lines if x)[:400]
            if body and (not info["purpose"] or info["source"] == "plate_auto"):
                info["purpose"] = body
                if info["source"] != "plate_curated":
                    info["source"] = "llms"

    # ③ 内置词典（按进程名 → 按端口）
    if not info["purpose"]:
        for pat, rule in _PROC_RULES:
            if proc and pat.search(proc):
                info.update({k: rule.get(k, info[k]) for k in ("name", "purpose", "tech")})
                info["gotchas"] = list(rule.get("gotchas") or [])
                info["source"] = "builtin"
                break
        # 命令行里带 --remote-debugging-port 的，即使进程名没匹配上也算浏览器调试口
        if not info["purpose"] and "remote-debugging-port" in cmd:
            info.update({"name": "浏览器的远程调试口（CDP）",
                         "purpose": "Chromium 内核浏览器的 DevTools 调试端口（启动参数里带 --remote-debugging-port）。",
                         "tech": "CDP over HTTP / WebSocket", "source": "builtin"})
        if not info["purpose"] and port in _PORT_RULES:
            r = _PORT_RULES[port]
            info.update({"name": r["name"], "purpose": r["purpose"], "tech": r.get("tech", "")})
            info["source"] = "builtin"

    # ④ 现场探测兜底
    if not info["purpose"]:
        bits = []
        if proc:
            bits.append(f"进程 {proc}")
        if title and title != proc:
            bits.append(f"页面标题「{title}」")
        if cmd:
            bits.append(f"启动命令 {cmd[:160]}")
        info["name"] = title or proc or f"端口 {port}"
        info["purpose"] = ("；".join(bits) + "。未找到这个端口的门牌或自述，以上为现场探测结果。") if bits \
            else "这个端口上没有可识别的说明，也读不到属主进程。"
        info["source"] = "probe"

    label, color = SOURCE_LABELS.get(info["source"], SOURCE_LABELS["none"])
    info["source_text"] = label
    info["color"] = color
    _cache[port] = (now, info)
    return info


def clear_cache() -> None:
    _cache.clear()


def ai_snippet(port: int, listener=None) -> str:
    """生成一段可以直接丢给别的 AI 的纯文本说明。"""
    d = describe(port, listener)
    lines = [f"端口 {port}：{d['name']}",
             f"用途：{d['purpose']}"]
    if d.get("tech"):
        lines.append(f"技术/协议：{d['tech']}")
    if d.get("entry"):
        lines.append(f"入口：{d['entry']}")
    if d.get("project_path"):
        lines.append(f"项目目录：{d['project_path']}")
    for g in d.get("gotchas", []):
        lines.append(f"注意：{g}")
    lines.append(f"说明来源：{d['source_text']}")
    return "\n".join(lines)
