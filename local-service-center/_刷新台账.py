# -*- coding: utf-8 -*-
"""台账刷新：用「当场实测到的事实」重建 services.json 每条登记 + 生成端口占用台账。

为什么要它（主人提的那件事）：
  9136 的登记还写着「小猪鉴图 · 本地检测台」，而此刻真在听 9136 的进程是
  scene-scheduler\\服务\\服务.py（门牌库里叫「场景推理器」）。
  登记不动、界面永远显示旧的 —— 端口管理器就成了摆设。

三层硬证据，优先级 A > B > C，不靠名字猜：
  A 门牌库/<port>.json（人工精修）        → 名称 / 用途 / 项目目录 / 分类
  B 正在监听的进程（exe+命令行+工作目录）  → 到底是谁在跑、能不能学出启动命令
  C 计划任务（穿透 wscript→vbs→cmd→bat）  → 能不能被启停

同时产出 data/端口占用台账.json —— 「用过就不再给别人」的那张真源表：
  只要历史上登记过、或现在有监听，这个口就记为已占用；
  状态 retired/停用 也要保留记录并显式标 status，别人要复用必须人明确改 status。

用法：
    python _刷新台账.py                干跑，只打印将改什么 + 冲突清单
    python _刷新台账.py --apply        写入 services.json（先自动备份）
    python _刷新台账.py --apply --json 另外落 _刷新结果.json，给定时任务读
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

import psutil  # noqa: E402

from app import scanner, store  # noqa: E402

APPLY = "--apply" in sys.argv
AS_JSON = "--json" in sys.argv

PLATE_DIR = BASE.parent / "项目门牌" / "门牌库"
LEDGER = BASE / "data" / "端口占用台账.json"
CREATE_NO_WINDOW = 0x08000000

CATS = ("拆书写书", "知识库·记忆", "生意·合规", "人物资产·换脸", "视频·抖音",
        "模型后端", "AI 前端", "系统工具", "未分类")

CATEGORY_BY_HINT = [
    (("inkos", "写作车间", "场景推理", "scene-scheduler", "harnessnovel", "plotpilot",
      "novel", "拆书", "chai_shu", "小说", "fleshout"), "拆书写书"),
    (("知识库", "记忆", "memory", "graph", "hermes", "门牌", "任务图谱", "看板",
      "评测台", "wiki"), "知识库·记忆"),
    (("合规", "报税", "税", "dashboard.py", "moni.py", "电商", "淘宝", "选品", "pdd",
      "huluwa", "微上微", "上货", "朱雀", "抖店", "网店"), "生意·合规"),
    (("人物资产", "换脸", "huanlian", "comfyui", "鉴图", "小猪", "face"), "人物资产·换脸"),
    (("抖音", "douyin", "视频", "重建车间", "工位", "采集"), "视频·抖音"),
    (("ollama", "llama", "vllm", "模型", "router", "laya", "magpie", "网关",
      "embed", "stt"), "模型后端"),
    (("dsh", "deepseek-harness", "electron", "codepilot", "claude", "codex",
      "tabbit", "trae"), "AI 前端"),
]

VENDOR_EXES = {
    "filezilla server.exe", "sshd.exe", "mihomo.exe", "clash party.exe", "ditto.exe",
    "weixin.exe", "vivoesservice_x64.exe", "vivosyncservice.exe", "awesun.exe",
    "edrservice.exe", "stt-server.exe", "everything.exe", "ollama.exe",
    "llama-server.exe", "chrome.exe", "quark.exe", "filebrowser.exe",
    "syncthing.exe", "cloudflared.exe", "shandianshuo.exe", "wsl.exe",
    "svchost.exe", "system", "lsass.exe", "spoolsv.exe", "services.exe",
    "wininit.exe", "magpie-win32-x64.exe", "hipsdemon.exe", "nvcontainer.exe",
    "ego.exe", "updater.exe", "spoolsv", "rundll32.exe", "conhost.exe",
}

# 明确禁止从这里启停的端口（DSH 自身 / 浏览器调试口 / 代理内核 / 安全软件）
NEVER_TOUCH_PORTS = {
    19387: "DSH Web GUI —— 停止 = 当前会话当场断开",
    8326: "DSH 桌面端辅助口 —— DSH 自身",
    9229: "DSH Electron 调试口 —— DSH 自身",
    9230: "DSH Node Inspector —— DSH 自身",
    19222: "DSH 远程调试口 —— DSH 自身",
    42461: "DSH 桌面端内部口 —— DSH 自身",
    9222: "浏览器远程调试口（CDP）—— 停止 = 浏览器关掉，登录态页签一起没",
    7890: "代理内核 mihomo —— 停了全机断网",
    7891: "代理内核 mihomo —— 停了全机断网",
    7892: "代理内核 mihomo —— 停了全机断网",
    61000: "EDR 终端安全服务 —— 安全软件",
    11434: "Ollama 模型后端 —— 由 Ollama 自己的服务管理",
    22: "Windows OpenSSH —— 停了会失去远程登录能力",
}

RUNTIME_EXES = ("python.exe", "pythonw.exe", "node.exe", "deno.exe", "bun.exe",
                "java.exe", "javaw.exe", "dotnet.exe", "go.exe")

SCRIPT_RE = re.compile(r'([A-Za-z]:\\[^"|&<>\s]*?\.(?:py|js|ps1|cmd|bat|exe))', re.I)
RUN_RE = re.compile(r"\.Run\s+(.*)$", re.I)
# 只认「明确写了端口」的形态。曾用过 (?:\s)(\d{4,5}) 这种宽松式子，结果任何
# 四五位数字（PID、超时秒数、budget）都被当成端口，把不相干的任务认领过来。
PORT_RE = re.compile(r"(?:--port\s*[= ]?|-p\s+|--http\s+--port\s*[= ]?|port\s*[:=]\s*|[:/]\s*)(\d{4,5})\b",
                     re.I)


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def read_text(p: Path) -> str:
    for enc in ("utf-8", "gbk", "utf-16", "latin-1"):
        try:
            return p.read_text(encoding=enc)
        except Exception:
            continue
    return ""


def run(cmd: list[str], timeout: int = 60) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, timeout=timeout, creationflags=CREATE_NO_WINDOW,
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT)
        return r.returncode, (r.stdout or b"").decode("gbk", errors="replace")
    except Exception as e:
        return 1, f"{type(e).__name__}: {e}"


def categorize(*texts: str) -> str:
    low = " ".join(t for t in texts if t).lower()
    for keys, cat in CATEGORY_BY_HINT:
        if any(k in low for k in keys):
            return cat
    return "系统工具"


# ---------------------------------------------------------------- A 门牌库
def load_plates() -> dict[int, dict]:
    out: dict[int, dict] = {}
    if not PLATE_DIR.is_dir():
        return out
    for f in PLATE_DIR.glob("*.json"):
        try:
            d = json.loads(read_text(f))
        except Exception:
            continue
        if not isinstance(d, dict):
            continue
        try:
            port = int(d.get("port") or f.stem)
        except Exception:
            continue
        d["_file"] = f.name
        out[port] = d
    return out


# ---------------------------------------------------------------- C 计划任务
def vbs_run_targets(txt: str) -> list[str]:
    out = []
    for line in txt.splitlines():
        m = RUN_RE.search(line)
        if not m:
            continue
        raw = re.sub(r",\s*[01]\s*,\s*(?:True|False)\s*$", "", m.group(1).strip())
        parts, i = [], 0
        while i < len(raw):
            if raw[i] == '"':
                j, buf = i + 1, ""
                while j < len(raw):
                    if raw[j] == '"':
                        if j + 1 < len(raw) and raw[j + 1] == '"':
                            buf += '"'
                            j += 2
                            continue
                        break
                    buf += raw[j]
                    j += 1
                parts.append(buf)
                i = j + 1
            else:
                i += 1
        cmd = " ".join(p for p in parts if p.strip())
        if cmd.strip():
            out.append(cmd.strip())
    return out


def expand(cmd: str, depth: int = 0, seen=None) -> list[str]:
    seen = seen if seen is not None else set()
    out = [cmd.strip()]
    if depth > 4:
        return out
    for m in re.finditer(r'([A-Za-z]:\\[^"|&<>]*?\.(?:vbs|bat|cmd|ps1|py))', cmd, re.I):
        f = Path(m.group(1).strip().rstrip('"'))
        key = str(f).lower()
        if not f.exists() or key in seen:
            continue
        seen.add(key)
        txt = read_text(f)
        if f.suffix.lower() == ".vbs":
            for inner in vbs_run_targets(txt):
                out += expand(inner, depth + 1, seen)
        elif f.suffix.lower() in (".bat", ".cmd"):
            for line in txt.splitlines():
                s = line.strip().lstrip("@")
                if not s or s.lower().startswith(("rem ", ":", "echo", "@echo")):
                    continue
                if re.search(r"\b(python|pythonw|node|pwsh|powershell|java|dotnet|start)\b", s, re.I) \
                   or ".py" in s.lower() or ".js" in s.lower() or "port" in s.lower():
                    out += expand(s, depth + 1, seen)
        elif f.suffix.lower() == ".ps1":
            for line in txt.splitlines():
                s = line.strip()
                if re.search(r"\b(python|pythonw|node|Start-Process|PORT)\b", s, re.I):
                    out.append(s[:240])
    return out


def load_tasks() -> list[dict]:
    rc, names = run(["schtasks", "/Query", "/FO", "CSV", "/NH"], timeout=90)
    if rc != 0:
        return []
    seen, tasks = set(), []
    for line in names.splitlines():
        line = line.strip()
        if not line.startswith('"'):
            continue
        raw = line.split('","')[0].strip().strip('"')
        nm = raw[1:] if raw.startswith("\\") else raw
        if not nm or nm.lower() in seen or nm.lower().startswith("microsoft"):
            continue
        seen.add(nm.lower())
        tasks.append({"name": nm, "state": "", "keys": [], "chain": [], "act": ""})
    for t in tasks:
        rc2, detail = run(["schtasks", "/Query", "/TN", t["name"], "/FO", "LIST", "/V"], timeout=45)
        if rc2 != 0:
            continue
        act = ""
        for line in detail.splitlines():
            k, sep, v = line.partition(":")
            if not sep:
                continue
            kk = k.strip().lower()
            v = v.strip()
            if kk in ("status", "state") or "状态" in kk:
                t["state"] = v
            elif kk in ("to be run", "task to run", "要运行的任务", "要运行") and v and not act:
                act = v
        t["act"] = act
        if not act:
            continue
        chain = expand(act)
        t["chain"] = chain
        keys: set[str] = set()
        own: set[int] = set()
        for c in chain:
            for m in SCRIPT_RE.finditer(c):
                keys.add(m.group(1).lower().rstrip('"'))
            # 「这个任务起的服就在这个口」的严格写法：--port N / PORT=N / port=N
            for m in re.finditer(r"(?:--port\s*[= ]|-p\s+|port\s*[:=]\s*)(\d{4,5})\b", c, re.I):
                own.add(int(m.group(1)))
        t["keys"] = sorted(keys)
        t["ownports"] = sorted(own)
    return [t for t in tasks if t["chain"]]


def task_targets(cmdl: str) -> tuple[set[str], set[str]]:
    """从命令行取「脚本 basename 集合」与「路径分段集合」，用于和计划任务硬碰。"""
    bases, segs = set(), set()
    for m in SCRIPT_RE.finditer(cmdl):
        p = m.group(1).lower()
        bases.add(Path(p).name)
        segs.add(p)
        for part in p.split("\\"):
            if len(part) > 3:
                segs.add(part)
    return bases, segs


def match_task(lv: dict | None, port: int, tasks: list[dict]) -> dict | None:
    """计划任务匹配只认硬证据，且必须先证明「这个任务管的正是本端口」。
      ① 任务最终命令里显式写了本端口（--port 9134 / set PORT=9134）→ 最可信
      ② 任务真实脚本 basename 出现在监听进程命令行里，且该任务没有声称管别的端口
         （旧版把 pwsh 命令里的任意四五位数字当端口，于是「DSH异常监控」这种
          通用任务乱认领 8765 —— 宁可退回 command 方式，也不能指错任务，
          因为指错任务 = 主人点启动会起别的东西）
    """
    if not lv:
        return None
    blob = norm((lv.get("cmd") or "") + " " + (lv.get("cwd") or ""))
    bases, _ = task_targets(blob)
    exact = [t for t in tasks if port in (t.get("ownports") or [])]
    if exact:
        return exact[0]
    if not bases:
        return None
    cands = []
    for t in tasks:
        hits = [k for k in t["keys"] if Path(k).name in bases]
        if not hits:
            continue
        own = set(t.get("ownports") or [])
        if own and port not in own:
            continue          # 任务明说是给别的端口起的
        cands.append((len(hits), not own, t["name"], t))
    if not cands:
        return None
    cands.sort(key=lambda x: (-x[0], not x[1], x[2]))
    return cands[0][3]


# ---------------------------------------------------------------- B 监听进程
def live_listeners() -> dict[int, list[dict]]:
    """每个端口的全部监听进程（按 PID 去重）。

    一个端口可以有多个监听进程（不同绑定地址），一个进程也可以听多个端口。
    只取第一个会把「谁才是这个口的主人」判错 —— 8765 上同时躺着
    Laya 路由（pythonw --port 8765）和 codex_lite（python.exe），必须先收齐再挑。
    """
    by_port: dict[int, dict[int, dict]] = {}
    try:
        conns = psutil.net_connections(kind="tcp")
    except Exception as e:
        print(f"读取本机端口失败：{e}", file=sys.stderr)
        return {}
    for c in conns:
        if c.status != psutil.CONN_LISTEN or not c.laddr:
            continue
        port = int(c.laddr.port)
        pid = c.pid or 0
        if pid in by_port.setdefault(port, {}):
            continue
        d = {"port": port, "pid": pid, "name": "", "cmd": "", "paths": [],
             "exe": "", "cwd": "", "user": ""}
        try:
            p = psutil.Process(pid) if pid else None
            if p:
                d["name"] = p.name()
                try:
                    d["cmd"] = " ".join(p.cmdline())
                except Exception:
                    d["cmd"] = ""
                try:
                    d["exe"] = p.exe()
                except Exception:
                    d["exe"] = ""
                try:
                    d["cwd"] = p.cwd()
                except Exception:
                    d["cwd"] = ""
                try:
                    d["user"] = p.username()
                except Exception:
                    d["user"] = ""
                seen = set()
                for m in SCRIPT_RE.finditer(d["cmd"]):
                    q = m.group(1).lower()
                    if q not in seen:
                        seen.add(q)
                        d["paths"].append(q)
        except Exception:
            pass
        by_port[port][pid] = d
    return {p: list(v.values()) for p, v in by_port.items()}


def pick_listener(cands: list[dict], port: int, pl: dict | None,
                  old: dict, plates: dict[int, dict]) -> tuple[dict | None, list[dict]]:
    """同口多进程时挑「这个口的主人」：门牌入口脚本命中 > 命令行写了本端口 >
    旧登记名命中 > 能被计划任务解释 > 其余。返回 (主人, 其它共占进程)。"""
    if not cands:
        return None, []
    if len(cands) == 1:
        return cands[0], []
    ps = plate_scripts(pl or {}) if pl else set()
    oldname = (old.get("name") or "").strip().lower()
    oldtok = [t for t in re.split(r"[ ·\-_/（()]", oldname) if len(t) > 3]

    def score(d: dict) -> int:
        s = 0
        cs = {k.split("\\")[-1] for k in d.get("paths", [])}
        if ps and cs & ps:
            s += 100
        if re.search(r"(--port[= ]|%s\b)" % port, d.get("cmd", ""), re.I):
            s += 40
        if oldtok and any(t in (d.get("cmd", "") + " " + d.get("cwd", "")).lower()
                          for t in oldtok):
            s += 30
        if norm(str((pl or {}).get("project_path") or "")) in norm(d.get("cmd", "") + d.get("cwd", "")):
            s += 25
        return s

    ranked = sorted(cands, key=lambda d: -score(d))
    return ranked[0], ranked[1:]


def probe(port: int) -> dict:
    try:
        return scanner.http_probe(f"http://127.0.0.1:{port}/", timeout=1.6)
    except Exception as e:
        return {"ok": False, "status": None, "title": "", "error": str(e)[:60]}


def short(s: str, n: int = 170) -> str:
    s = re.sub(r"\s+", " ", (s or "")).strip()
    return s if len(s) <= n else s[:n] + "…"


def split_cmd(cmd: str) -> list[str]:
    try:
        from app.control import split_args
        return split_args(cmd)
    except Exception:
        return cmd.split()


# ---------------------------------------------------------------- 说明文本
def build_notes(pl, lv, tr, old, stale, conflict, pr, others=None) -> str:
    bits: list[str] = []
    old_notes = (old or {}).get("notes") or ""
    keep = []
    for seg in re.split(r"\s*\|\s*", old_notes):
        seg = seg.strip()
        if not seg:
            continue
        if seg.startswith(("【门牌】", "实测进程", "由计划任务", "同口另有", "启动者", "⚠",
                           "页面标题", "项目目录", "门牌状态", "坑：", "核对于", "禁停")):
            continue
        # 剥掉上一次留下的「人工备注：」前缀（可能叠了好几层），避免一轮一轮越叠越长
        seg = re.sub(r"^(?:人工备注|原备注)[:：]\s*", "", seg)
        while re.match(r"^(?:人工备注|原备注)[:：]\s*", seg):
            seg = re.sub(r"^(?:人工备注|原备注)[:：]\s*", "", seg)
        if seg:
            keep.append(seg)
    if keep:
        bits.append("人工备注：" + "；".join(keep)[:200])
    if pl:
        purp = str(pl.get("purpose") or "").strip()
        if purp:
            bits.append("【门牌】" + short(purp, 150))
        pp = str(pl.get("project_path") or "").strip()
        if pp:
            bits.append(f"项目目录：{pp}")
        st = str(pl.get("status") or "").strip()
        if st:
            bits.append(f"门牌状态：{st}")
        g = pl.get("gotchas") or []
        if isinstance(g, list) and g:
            bits.append("坑：" + short("；".join(str(x) for x in g[:2]), 180))
    if lv and lv.get("cmd"):
        bits.append(f"实测进程：{lv['name']} PID{lv['pid']} " + short(lv["cmd"], 140))
        if lv.get("cwd"):
            bits.append(f"工作目录：{short(lv['cwd'], 90)}")
    for o in (others or [])[:3]:
        bits.append(f"同口另有进程：{o['name']} PID{o['pid']} " + short(o.get("cmd", ""), 110))
    if tr:
        bits.append(f"由计划任务「{tr['name']}」拉起（{tr.get('state') or '状态未知'}）")
    if conflict:
        bits.append("⚠ 冲突：" + short(conflict, 220))
    if stale:
        bits.append("⚠ 本次刷新时该端口无监听进程（按需启动或已停用）；登记保留 = 这个口已经用过，"
                    "新项目别再占，要复用请在界面把「占用」标记清掉。")
    if pr.get("title"):
        bits.append(f"页面标题：{short(pr['title'], 60)}")
    bits.append("核对于 " + now())
    return " | ".join(b for b in bits if b)[:1900]


def norm(p: str) -> str:
    return re.sub(r"[\\/]+", "/", (p or "").strip().lower()).rstrip("/")


def owner_of(lv: dict, plates: dict[int, dict]) -> tuple[int, str] | None:
    """实测进程的命令行/工作目录里出现哪块门牌的项目目录 → 它真正属于哪个端口的项目。"""
    blob = norm((lv.get("cmd") or "") + " " + (lv.get("cwd") or "") + " " + (lv.get("exe") or ""))
    if len(blob) < 8:
        return None
    best = None
    for pt, d in plates.items():
        pp = norm(str(d.get("project_path") or ""))
        if len(pp) >= 8 and pp in blob:
            best = (pt, str(d.get("name") or ""))
    return best


GENERIC_BASENAMES = {
    "index.js", "server.js", "main.js", "app.js", "api.js", "server.py", "main.py",
    "app.py", "serve.py", "web_server.py", "service.py", "dashboard.py", "run.py",
    "start.js", "start.py", "gui.py", "ui.py", "test.py", "run.js",
}


def plate_scripts(pl: dict) -> set[str]:
    """门牌里声明的入口脚本文件名（entry / start / key_files），小写 basename。
    通用名（index.js / server.py 这种满盘都是的）不算证据 —— 否则同一种运行时
    起的任何程序都会互相指认成「贴错门」。"""
    out: set[str] = set()
    bits = [str(pl.get("entry") or ""), str(pl.get("start") or "")]
    for k in (pl.get("key_files") or []):
        if isinstance(k, (list, tuple)) and k:
            bits.append(str(k[0]))
        elif isinstance(k, str):
            bits.append(k)
    for b in bits:
        for m in re.finditer(r'([\\\w\-\.]+\.(?:py|js))', b, re.I):
            out.add(m.group(1).lower())
    return {x for x in out if x and Path(x).name not in GENERIC_BASENAMES}


def cmdline_scripts(lv: dict) -> set[str]:
    return {m.group(1).lower() for m in
            re.finditer(r'([\\\w\-\.]+\.(?:py|js|exe))', (lv.get("cmd") or ""), re.I)}


INTERP_RE = re.compile(r"^(python|pythonw|node|deno|bun|java|dotnet|pwsh|powershell|cmd|cscript|wscript|git)\d*(\.exe)?$", re.I)


def project_evidence(lv: dict) -> tuple[set[str], set[str], bool]:
    """从监听进程取「项目身份证据」：脚本/资源绝对路径集合、脚本 basename 集合、
    是否存在任何绝对路径证据。

    ⚠ 解释器自身的路径（C:\\Python311\\python.exe）不算证据：`python -m 包名` 这种
    写法既没目录也没脚本文件，硬拿去和门牌目录比，只会产出「门牌与实测不符」的
    假警报 —— 那是读不到，不是冲突。
    """
    cmd = lv.get("cmd") or ""
    cwd = lv.get("cwd") or ""
    parts = [x.strip('"') for x in re.split(r'["\s]+', cmd) if x.strip()]
    files, bases, has = set(), set(), False
    for i, tok in enumerate(parts):
        if i == 0 or not re.match(r"^[A-Za-z]:[\\/]", tok):
            continue                     # 第 0 段是解释器，非绝对路径的是参数
        if INTERP_RE.match(Path(tok).name):
            continue                     # 显式列出的另一个解释器也不算项目证据
        files.add(norm(tok))
        bases.add(Path(tok).name.lower())
        has = True
    if cwd:
        files.add(norm(cwd))
        has = True
    return files, bases, has


def best_plate_owner(lv: dict, plates: dict[int, dict], exclude: set[int],
                     this_path: str = "") -> tuple[int, str] | None:
    """实测进程属于哪块门牌 —— 只认「目录」这一种硬证据。

    为什么不用脚本文件名：本机满盘都叫 服务.py / server.py / 看板.py，
    拿文件名认主人会把 9136 的场景推理器判成「知识库总控台」（实测踩过两次）。
    路径包含关系才算数；同一仓库下的兄弟目录（项目门牌 与 项目门牌\大堂）
    不算冲突 —— 那是一个项目的两个服务，不是贴错门。
    """
    files, _bases, has = project_evidence(lv)
    if not has:
        return None
    blob = norm((lv.get("cmd") or "") + " " + (lv.get("cwd") or ""))
    tp = norm(this_path)
    best = None
    for pt, d in plates.items():
        if pt in exclude:
            continue
        pp = norm(str(d.get("project_path") or ""))
        if len(pp) < 8:
            continue
        if tp and (pp.startswith(tp) or tp.startswith(pp)):
            continue                     # 同仓库的父子目录：不互相指认
        if pp in blob or any(pp in f for f in files):
            if best is None or len(pp) > best[2]:
                best = (pt, str(d.get("name") or ""), len(pp))
    return (best[0], best[1]) if best else None


def classify_port(old: dict, pl: dict | None, lv: dict | None, plates: dict[int, dict],
                  siblings: set[int] | None = None) -> str:
    """返回冲突说明（空串=没冲突）。只认硬证据；命令行是相对路径、读不到目录的，
    一律不算冲突（本机进程 cwd 常因权限读不到，硬比目录只会造出一堆假警报）。
    siblings = 同一个 PID 占的其它端口：一个程序听多个口是常态（代理内核听 3 个口、
    DSH 听 5 个口），互相指认成「贴错门」纯属假警报，必须排除。"""
    if not lv:
        return ""
    if lv["name"].lower() in scanner.SYSTEM_PROCESS_NAMES:
        return ""          # svchost / System 之类，登记名对不对都不归本项目管
    if lv["name"].lower() in VENDOR_EXES:
        return ""          # 厂商软件（代理内核 / DSH / 微信 / 浏览器）：不存在贴错门
    if any(p in NEVER_TOUCH_PORTS for p in (siblings or set())):
        return ""          # 同一个 PID 已占着 DSH/代理自身的口 → 它本来就是那套东西
    sib = siblings or set()
    _files, _bases, has_ev = project_evidence(lv)
    this_path = str((pl or {}).get("project_path") or "")
    own = best_plate_owner(lv, plates, sib, this_path)
    cs = cmdline_scripts(lv)
    # ① 牌上的口号 ≠ 实测进程真正属于的那块牌 → 牌贴错门（9136 就是这种）
    if pl and own and own[0] != port_of_plate(pl) and not (cs & plate_scripts(pl)):
        return (f"门牌 {port_of_plate(pl)}「{pl.get('name')}」与实际不符："
                f"此刻监听的进程跑的是「{own[1]}」（门牌 {own[0]}）的东西")
    # ② 有牌、也确实读到了项目路径证据，但牌上的目录一点都碰不到、也归不到别的牌
    pp = norm(str((pl or {}).get("project_path") or ""))
    if pl and len(pp) >= 8 and has_ev and not own and not (cs & plate_scripts(pl)):
        if pp not in norm((lv.get("cmd") or "") + " " + (lv.get("cwd") or "")):
            return (f"门牌项目目录 {pl.get('project_path')} 与实测不符："
                    f"{lv['name']} {(lv.get('cwd') or short(lv.get('cmd'), 90))}")
    # ③ 没牌、旧登记名有实义词，实测命令行里一个都对不上（名字是过时留下的）
    if not pl and old and lv.get("cmd") and has_ev:
        nm = (old.get("name") or "").strip()
        tokens = [t for t in re.split(r"[ ·\-_/（()，,]", nm.lower()) if len(t) > 3]
        blob = norm((lv.get("cmd") or "") + " " + (lv.get("cwd") or ""))
        if tokens and not any(t in blob for t in tokens):
            return (f"登记名「{nm}」的关键词在实测命令行里找不到（实测："
                    f"{short(lv['cmd'], 90)}）"
                    + (f"；像是「{own[1]}」（门牌 {own[0]}）" if own else ""))
    return ""


def port_of_plate(pl: dict) -> int:
    try:
        return int(pl.get("port") or 0)
    except Exception:
        return 0


# ---------------------------------------------------------------- 主流程
# 人工核对过的名字（优先级高于「进程名（端口 x）」这种机器名，也高于草稿牌里
# 被网页标题污染的 name —— 门牌钩子会把 /llms.txt 的 title 当成服务名自动登记）
NAME_HINTS: dict[int, str] = {
    4567: "InkOS Studio · 配模型",
    8090: "File Browser 免登录反代",
    8091: "File Browser 本体",
    8399: "FleshOut 摘要修复网关",
    8766: "AI-RPA 录制器控制面板",
    8767: "光盾桌面录制器",
    8800: "写作工作台 · 副口",
    8890: "AI 服务管理面板（workbuddy）",
    8921: "拆文库 Web",
    9181: "InkOS 写作车间",
    9185: "个人上下文记忆库 · 静态服务",
    9200: "EvoShell 电商控制台",
    9333: "本机无头浏览器调试口（CDP）",
    11769: "Magpie · 免费模型网关",
    14282: "Ollama · llama-server 子进程",
    16618: "闪电说（语音输入）",
    16619: "闪电说（语音输入）· 副口",
    16772: "闪电说 · 内置运行时",
    19181: "墨枢 PlotPilot 网关（V4 工作组 C 组）",
    19182: "墨枢 PlotPilot 网关（另一实例）",
    19185: "V4 工作组 · 静态文件服务",
    19190: "V4 工作组 · 配套服务",
    42461: "DSH 桌面端内部口",
    42462: "Magpie 副口",
    54322: "Everything 桥（everything-bridge）",
}


def looks_like_html_title(s: str) -> bool:
    """门牌自动登记常把网页 <title> 当服务名（"Directory listing for /"）。"""
    low = (s or "").lower()
    return any(k in low for k in ("directory listing", "index of", "error", "localhost",
                                  "301 moved", "404", "not found", "<"))


# 人工核实过的端口 → 计划任务映射（依据：逐个展开任务动作 wscript→vbs→cmd→bat
# 后看到的真实脚本与端口注释，见 _任务解析.txt）。
# 为什么要手工补：这些任务的动作是 .bat / pwsh 脚本，脚本里的端口写法五花八门，
# 机器解析不出来就只能退成「仅监控」—— 而主人的要求是「所有项目都能让我控制」。
TASK_OVERRIDES: dict[int, str] = {
    9100: "拆书看板服务",
    9121: "门牌登记处9121",
    9122: "大堂指路牌",
    9123: "抖音工位服务 (9123)",
    9134: "Task Graph 服务 (9134)",
    9136: "InkOS 守护 (2分钟自愈)",
    9150: "知识库总控台",
    9160: "企业合规看板服务",
    9170: "企业合规看板服务",
    9180: "DSH项目导航 (开机)",
    9188: "人物资产面板 (9188-9189)",
    9189: "人物资产面板 (9188-9189)",
    8189: "换脸服务 (8189)",
    8188: "ComfyUI 服务 (8188)",
    8791: "Ollama Manager Monitor",
    8799: "WritingWorkbench",
    8800: "WritingWorkbench",
    8090: "FilebrowserAutoStart",
    8091: "FilebrowserAutoStart",
    9977: "服务看守 (9123+9977)",
    18866: "朱雀本地授权服务",
    9210: "成人评测台看板 (9210)",
    9310: "客服自动应答服务",
    8899: "DSH通知中继",
    9120: "ToolchainStatusServer",
    9125: "OnDemand_TaskPipeline",
    9126: "OnDemand_TaskTreeViewer",
    9211: "OnDemand_WebModelMonitor",
    9212: "OnDemand_CookieVault",
    8006: "OnDemand_harnessNovel",
    8766: "AIRPARRecorderAutoStart",
    8767: "GuangDunAutoStart",
    8005: "OnDemand_PlotPilot",
    5556: "DownloadMover5556",
    # 9119 / 9213 是「101 反代 → 本机」的唤醒桥（按需口，本机侧任务被故意禁用），
    # 不映本地任务：映上只会在台账里造出「任务禁用，点启动会失败」的假故障。
}

# 从台账里清掉的噪音：Windows 保留段（svchost 在听的口）与无信息量的历史占位。
# 判据是「既不是项目、又说不出是什么」，不是「我没认出来」—— 认不出的留着标待核实。
JUNK_NAME_RE = re.compile(
    r"^(端口 \d+（未监听 · 登记保留）|未知服务 \d+|service-\d+|"
    r"(python|pythonw|node|electron|chrome|svchost)[\w.]* · 端口 \d+|"
    r"Directory listing for /|Index of .*)$")


def main() -> int:
    plates = load_plates()
    live = live_listeners()
    tasks = load_tasks()
    registry = store.load_registry()
    by_port = {int(r["port"]): r for r in registry if r.get("port")}

    changes, conflicts, unlocked = [], [], []
    added = updated = renamed = 0

    all_ports = sorted(set(by_port) | set(live) | set(plates))
    ledger_rows: dict[str, dict] = {}
    try:
        old_ledger = json.loads(read_text(LEDGER)) if LEDGER.exists() else {}
        if isinstance(old_ledger, dict):
            ledger_rows = {str(k): v for k, v in old_ledger.items() if isinstance(v, dict)}
    except Exception:
        ledger_rows = {}

    for port in all_ports:
        old = by_port.get(port) or {}
        pl = plates.get(port)
        cands = live.get(port) or []
        lv, others = pick_listener(cands, port, pl, old, plates)

        # 系统进程占的端口（svchost / lsass / System / spoolsv…）不进台账：
        # 它们归界面的「系统端口」折叠区，写成登记只会把真项目淹掉。
        if lv and not others and lv["name"].lower() in scanner.SYSTEM_PROCESS_NAMES \
                and port not in by_port and port not in plates:
            continue

        tr = match_task(lv, port, tasks)
        stale = lv is None
        # 计划任务自己写了「--port N」的，是硬证据：即使这个口现在没在听，也能起得来。
        claimed_by_task = None
        for t in tasks:
            if port in (t.get("ownports") or []) and "禁用" not in (t.get("state") or ""):
                claimed_by_task = t
                break
        pr = {"ok": False, "status": None, "title": ""} if stale else probe(port)

        # ---- 冲突：门牌/旧登记 vs 此刻真在跑的进程（只认硬证据）
        # 同一 PID 占的其它端口先算出来：一个程序听多个口是常态（代理内核 / DSH /
        # 微信 / 写作工作台），互相指认成「贴错门」全是假警报。
        sib = set()
        if lv:
            sib = {p for p, lst in live.items()
                   if any(o.get("pid") == lv.get("pid") and o.get("pid") for o in lst)}
        conflict = classify_port(old, pl, lv, plates, sib)

        # ---- 名称：门牌（精牌优先）> 手工提示 > 现有有意义的名 > 进程名
        name = ""
        if pl and (str(pl.get("confidence") or "") != "auto" or not lv):
            name = str(pl.get("name") or "").strip()
        if name and looks_like_html_title(name):
            name = ""
        if not name:
            name = NAME_HINTS.get(port, "")
        if not name and pl:
            name = str(pl.get("name") or "").strip()
        if not name and (lv and lv["name"].lower() in scanner.SYSTEM_PROCESS_NAMES) and old:
            name = (old.get("name") or "").strip()
        if not name:
            o = (old.get("name") or "").strip()
            junk = re.match(r"^(python|pythonw|node|electron|chrome|svchost|stt-server)[\w.]* · 端口 \d+$",
                            o, re.I)
            generic = (not o or junk or "未知服务" in o or "已停用端口" in o
                       or o.startswith("service-") or re.match(r"^端口 \d+$", o))
            name = "" if generic else o
        if not name and lv and lv.get("name"):
            name = NAME_HINTS.get(port) or f"{re.sub(r'\\.exe$', '', lv['name'], flags=re.I)}（端口 {port}）"
        if not name:
            name = f"端口 {port}（未监听 · 登记保留）"

        # ---- 启停能力：目标是「主人能对每个项目点启/停」，不是只给能学命令口的
        exe_low = (lv["name"].lower() if lv else "")
        locked = port in NEVER_TOUCH_PORTS or exe_low in VENDOR_EXES
        task_names = {t["name"] for t in tasks}
        ov = TASK_OVERRIDES.get(port, "")
        # 人工映射的任务必须真的存在才敢用（任务被删了就退回自动判定，不写死名字）
        ov = ov if ov and ov in task_names else ""
        if ov:
            disabled = any(t["name"] == ov and "禁用" in (t.get("state") or "") for t in tasks)
            if disabled:
                conflict = conflict or (f"启动方式指向计划任务「{ov}」，但该任务当前是禁用的 —— "
                                        "点启动会失败，需先到任务计划里启用它")
        if locked:
            kind, smode, stopmode, taskname = "monitor_only", "none", "none", ""
            expect = False
        elif ov:
            kind, smode, stopmode, taskname = "scheduled_task", "scheduled_task", "scheduled_task", ov
            expect = not stale
        elif tr:
            kind, smode, stopmode, taskname = "scheduled_task", "scheduled_task", "scheduled_task", tr["name"]
            expect = not stale
        elif claimed_by_task:
            # 这个口现在没在听，但有计划任务明写「我起的就是 --port N」——
            # 那是硬证据，主人点启动起得来。不能因为「没在听」就退成仅监控。
            kind, smode, stopmode, taskname = "scheduled_task", "scheduled_task", "scheduled_task", claimed_by_task["name"]
            expect = True
        elif lv and exe_low in RUNTIME_EXES and lv.get("cmd"):
            kind, smode, stopmode, taskname = "dev_server", "command", "pid", ""
            expect = not stale
        elif (old.get("start_mode") == "scheduled_task" and old.get("task_name")
              and old["task_name"] in task_names
              and not any(t["name"] == old["task_name"] and "禁用" in (t.get("state") or "")
                          for t in tasks)
              and (not lv or not lv.get("cmd"))):
            # 只在「读不到命令行」且那个任务确实还开着时，保住原有任务登记
            # （进程由计划任务在别的会话里起，权限不足取不到 cmd）。
            # 读得到命令行还保留旧任务名 = 把上次判错的值永久焊死（8765 踩过）；
            # 任务已禁用还留着 = 造出「点启动会失败」的假故障（9213 踩过）。
            kind, smode, stopmode, taskname = "scheduled_task", "scheduled_task", "scheduled_task", old["task_name"]
            expect = bool(old.get("expect_running", not stale))
        elif lv and exe_low in RUNTIME_EXES:
            kind = "dev_server"
            # 停止一律可以按端口属主清退（python/node 这类运行时允许）
            stopmode = "pid"
            if lv.get("cmd"):
                smode, taskname = "command", ""
            else:
                smode, taskname = "none", ""
            expect = not stale
        elif not lv and (old.get("start_mode") == "command" or old.get("start_exe")):
            # 现在没在听，但原来配好了启动命令：保留，主人随时能点启动
            kind, smode, stopmode, taskname = "dev_server", "command", "pid", ""
            expect = False
        else:
            kind, smode, stopmode, taskname = "monitor_only", "none", "none", ""
            expect = False

        rec = dict(old)
        if not rec.get("id"):
            rec["id"] = "svc-" + hashlib.md5(f"port:{port}".encode()).hexdigest()[:8]
        rec.update({
            "name": name[:80], "ip": "127.0.0.1", "port": port, "kind": kind,
            "start_mode": smode, "task_name": taskname, "stop_mode": stopmode,
            "enabled": True, "expect_running": bool(expect),
            "interval": int(old.get("interval") or 30),
            "auto_recover": bool(old.get("auto_recover")) if old else False,
            "pinned": bool(old.get("pinned")) if old else False,
        })
        if lv and smode == "command":
            parts = split_cmd(lv["cmd"])
            if parts:
                rec["start_exe"] = parts[0]
                rec["start_args"] = " ".join(parts[1:])
                rec["start_cwd"] = lv.get("cwd") or ""
                rec["stop_exe"] = rec["start_exe"]
                rec["stop_args"] = rec["start_args"]
                rec["stop_cwd"] = rec["start_cwd"]
        if pr.get("ok") or pr.get("status"):
            rec["health_url"] = f"http://127.0.0.1:{port}/"
        else:
            rec["health_url"] = ""
        rec["web_url"] = (f"http://127.0.0.1:{port}/" if pr.get("ok")
                          else (old.get("web_url") or (f"http://127.0.0.1:{port}/" if pr.get("status") else "")))

        cat = str((pl or {}).get("category") or "").strip() or categorize(
            name, str((pl or {}).get("purpose") or ""),
            str((pl or {}).get("project_path") or ""), (lv or {}).get("cmd", ""))
        # 标签：分类 + 状态标记，全量重建。旧标签里英文碎片（task-tree / viewer 之类）
        # 是历史遗留，留着只会让筛选越来越乱。
        tags = [t for t in (old.get("tags") or [])
                if t and not re.match(r"^[A-Za-z0-9_.\-]+$", t)
                and t not in CATS and t not in ("待核实", "当前未监听", "占用")]
        tags.append(cat)
        if conflict:
            tags.append("待核实")
        if stale:
            tags.append("当前未监听")
        tags.append("占用")
        rec["tags"] = tags[:6]
        if locked and port in NEVER_TOUCH_PORTS:
            rec["notes"] = NEVER_TOUCH_PORTS[port]
        else:
            rec["notes"] = build_notes(pl, lv, tr, old, stale, conflict, pr, others)

        if conflict:
            conflicts.append(f"{port:>6}  {name:<22} {short(conflict, 160)}")

        # ---- 端口占用台账（真源：用过就不再给别人）
        key = str(port)
        prev = ledger_rows.get(key) or {}
        owner = str((pl or {}).get("project_path") or (lv or {}).get("cwd") or "").strip()
        pstat = str((pl or {}).get("status") or ("listening" if lv else "idle"))
        row = {
            "port": port,
            "project": name,
            "category": cat,
            "owner_path": owner,
            "entry": str((pl or {}).get("entry") or "").strip(),
            "status": pstat,
            "listening": bool(lv),
            "process": (lv or {}).get("name") or "",
            "launcher": (tr or {}).get("name") or "",
            "managed": kind in ("scheduled_task", "dev_server"),
            "locked": bool(port in NEVER_TOUCH_PORTS),
            "first_seen": prev.get("first_seen") or now(),
            "seen_by_runs": int(prev.get("seen_by_runs") or 0) + 1,
            "note": ("这个口当前没在监听，但登记保留 —— 新项目别再占；"
                     "要复用请人工把 status 改成 retired/free" if stale else ""),
            "updated": now(),
        }
        ledger_rows[key] = row

        if not old:
            added += 1
            changes.append(f"+ {port:<6} {name:<24} [{kind}/{smode}]")
        else:
            diff = []
            for k in ("name", "kind", "start_mode", "task_name", "expect_running"):
                if str(old.get(k, "")) != str(rec.get(k, "")):
                    diff.append(f"{k}:{old.get(k, '')}→{rec.get(k, '')}")
            if diff:
                updated += 1
                changes.append(f"~ {port:<6} {name:<24} " + "; ".join(diff))
        by_port[port] = rec

    records = sorted(by_port.values(), key=lambda r: int(r["port"]))

    # ---- 清噪音：系统进程占的口 + 说不出是什么的历史占位，从「可控制清单」里摘掉。
    #      它们不会消失 —— 端口占用台账.json 里一条不少，新项目照样不能复用（free_ports
    #      读台账，不只探活）。这里摘的只是控制中心列表里的垃圾行。
    def is_junk(r: dict) -> bool:
        p = int(r["port"])
        if p in plates:
            return False
        lst = live.get(p) or []
        owners = [o for o in lst if o["name"].lower() not in scanner.SYSTEM_PROCESS_NAMES
                  and o["name"].lower() != "system"]
        if owners:
            return False                 # 有非系统进程在听：留着
        return bool(JUNK_NAME_RE.match((r.get("name") or "").strip()))

    junk = [int(r["port"]) for r in records if is_junk(r)]
    records = [r for r in records if not is_junk(r)]

    summary = (f"端口 {len(records)} 条（清掉噪音 {len(junk)}｜新增 {added}｜刷新 {updated}｜"
               f"门牌 {len(plates)}｜实测监听 {len(live)}｜可解析计划任务 {len(tasks)}｜"
               f"冲突 {len(conflicts)}）")
    print(summary)
    for c in changes[:300]:
        print(c)
    if conflicts:
        print("\n⚠ 冲突（登记/门牌 与实测进程不一致）：")
        for c in conflicts:
            print("  " + c)
    unmanaged = [int(k) for k, v in ledger_rows.items() if not v.get("managed") and v.get("listening")]
    print(f"\n仅监控（看得见不能启停）的在听端口 {len(unmanaged)} 个："
          + " ".join(str(p) for p in sorted(unmanaged)[:60]))

    # ---- 落盘
    if APPLY:
        store.save_registry(records)
        LEDGER.parent.mkdir(parents=True, exist_ok=True)
        tmp = LEDGER.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(ledger_rows, ensure_ascii=False, indent=1), encoding="utf-8")
        import os
        os.replace(tmp, LEDGER)
        print(f"\n已写入 {store.paths.REGISTRY_FILE}")
        print(f"已写入 {LEDGER}（{len(ledger_rows)} 条占用记录）")
    else:
        print("\n[干跑] 未写入，加 --apply 落盘。")

    if AS_JSON:
        (BASE / "_刷新结果.json").write_text(json.dumps({
            "ts": now(), "summary": summary, "total": len(records),
            "added": added, "updated": updated, "conflicts": conflicts,
            "changes": changes[:200],
            "monitor_only_listening": sorted(unmanaged),
            "applied": bool(APPLY),
        }, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
