# -*- coding: utf-8 -*-
"""探查：能从机器上拿到多少真实证据来把「资产」和「服务」对上。只读，不写任何文件。"""
import json, os, re, subprocess, sys

ROOT = os.path.dirname(os.path.abspath(__file__))
import psutil

def load(p):
    with open(p, "r", encoding="utf-8") as f:
        return json.load(f)

assets = load(os.path.join(ROOT, "data", "assets", "assets.json"))["assets"]
svcs = load(os.path.join(ROOT, "data", "services.json"))

print("start_exe 非空:", sum(1 for s in svcs if (s.get("start_exe") or "").strip()), "/", len(svcs))
print("task_name 非空:", sum(1 for s in svcs if (s.get("task_name") or "").strip()))
print("kind 分布:", {k: sum(1 for s in svcs if s.get("kind") == k) for k in sorted({s.get("kind") for s in svcs})})
print("web_url 非空:", sum(1 for s in svcs if (s.get("web_url") or "").strip()))
print("notes 非空:", sum(1 for s in svcs if (s.get("notes") or "").strip()))

# 监听表：port -> (pid, exe, cwd)
listen = {}
for c in psutil.net_connections(kind="inet"):
    if c.status != psutil.CONN_LISTEN or not c.laddr:
        continue
    port = c.laddr.port
    if c.pid:
        listen.setdefault(port, c.pid)

print("\n监听端口数:", len(listen))

NO_WINDOW = 0x08000000
def proc_info(pid):
    try:
        p = psutil.Process(pid)
        exe = p.exe()
        try:
            cwd = p.cwd()
        except Exception:
            cwd = ""
        try:
            cmd = " ".join(p.cmdline())
        except Exception:
            cmd = ""
        return exe, cwd, cmd
    except Exception:
        return "", "", ""

def task_xml(name):
    try:
        r = subprocess.run(["schtasks", "/query", "/tn", name, "/xml"],
                           capture_output=True, timeout=8,
                           creationflags=NO_WINDOW)
        return r.stdout.decode("utf-8", "ignore") if r.returncode == 0 else ""
    except Exception:
        return ""

def xml_exec(xml):
    ex = re.search(r"<Command>(.*?)</Command>", xml, re.S)
    wd = re.search(r"<WorkingDirectory>(.*?)</WorkingDirectory>", xml, re.S)
    return (ex.group(1).strip() if ex else ""), (wd.group(1).strip() if wd else "")

APATH = [a for a in assets if (a.get("path") or "").strip()]

def match_asset(p):
    p = (p or "").strip()
    if not p:
        return None
    best = None
    for a in APATH:
        ap = a["path"].rstrip("\\/")
        if ap and (p == ap or p.lower().startswith(ap.lower() + os.sep) or p.lower().startswith(ap.lower() + "/")):
            if best is None or len(ap) > len(best["path"]):
                best = a
    return best

rows = []
for s in svcs:
    port = s.get("port")
    ev = []
    pids = []
    if port in listen:
        pids = [listen[port]]
    for pid in pids:
        exe, cwd, cmd = proc_info(pid)
        if exe:
            a = match_asset(exe) or match_asset(cwd)
            ev.append(("运行进程", exe, cwd, a))
    if (s.get("start_exe") or "").strip():
        a = match_asset(s["start_exe"])
        ev.append(("登记启动路径", s["start_exe"], s.get("start_cwd") or "", a))
    tn = (s.get("task_name") or "").strip()
    if tn:
        xml = task_xml(tn)
        ex, wd = xml_exec(xml)
        if ex or wd:
            a = match_asset(ex) or match_asset(wd)
            ev.append(("计划任务", ex, wd, a))
    rows.append((port, s.get("name"), ev))

hits = 0
for port, name, ev in rows:
    for kind, exe, cwd, a in ev:
        if a:
            hits += 1
            print(f"  HIT port={port} {str(name)[:26]:26} <- {kind}: {str(a.get('id'))} {a.get('name')}  ({exe[:70]})")

print("\n命中（服务->资产）条数:", hits, "/ 有证据的服务", sum(1 for _, _, ev in rows if ev))

# 反向：资产里有多少条能被某个服务证据命中
hit_ids = set()
for port, name, ev in rows:
    for kind, exe, cwd, a in ev:
        if a:
            hit_ids.add(a["id"])
print("涉及的资产条数:", len(hit_ids), "/", len(assets))

print("\n== 证据覆盖率 ==")
print("有任一证据的服务:", sum(1 for _, _, ev in rows if ev), "/", len(rows))
print("无证据的服务（需人工）:", sum(1 for _, _, ev in rows if not ev))
