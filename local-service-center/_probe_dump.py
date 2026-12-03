# -*- coding: utf-8 -*-
"""把「证据路径」和「资产路径/名称」两份清单并排打出来，判断能否真的对上。只读。"""
import json, os, re, subprocess
import psutil

ROOT = os.path.dirname(os.path.abspath(__file__))

def load(p):
    with open(p, "r", encoding="utf-8") as f:
        return json.load(f)

assets = load(os.path.join(ROOT, "data", "assets", "assets.json"))["assets"]
svcs = load(os.path.join(ROOT, "data", "services.json"))

print("=" * 30, "资产 265 条（id|分类|名称|路径）", "=" * 30)
for a in assets:
    print(f"{a['id']}|{a.get('category','')}|{a.get('name','')[:24]} |{a.get('cn_name','')[:14]} |{str(a.get('path') or '')[:64]}")

NO_WINDOW = 0x08000000
listen = {}
for c in psutil.net_connections(kind="inet"):
    if c.status == psutil.CONN_LISTEN and c.laddr and c.pid:
        listen.setdefault(c.laddr.port, c.pid)

def proc_info(pid):
    try:
        p = psutil.Process(pid)
        exe = p.exe()
        cwd = ""
        try:
            cwd = p.cwd()
        except Exception:
            pass
        return exe, cwd
    except Exception:
        return "", ""

def task_xml(name):
    try:
        r = subprocess.run(["schtasks", "/query", "/tn", name, "/xml"], capture_output=True,
                           timeout=8, creationflags=NO_WINDOW)
        return r.stdout.decode("utf-8", "ignore") if r.returncode == 0 else ""
    except Exception:
        return ""

print()
print("=" * 30, "服务的真实证据（端口|名称|exe|cwd）", "=" * 30)
for s in svcs:
    port = s.get("port")
    lines = []
    if port in listen:
        exe, cwd = proc_info(listen[port])
        if exe:
            lines.append(("运行", exe, cwd))
    if (s.get("start_exe") or "").strip():
        lines.append(("登记", s["start_exe"], s.get("start_cwd") or ""))
    tn = (s.get("task_name") or "").strip()
    if tn:
        xml = task_xml(tn)
        ex = re.search(r"<Command>(.*?)</Command>", xml, re.S)
        wd = re.search(r"<WorkingDirectory>(.*?)</WorkingDirectory>", xml, re.S)
        if ex or wd:
            lines.append(("任务", (ex.group(1).strip() if ex else ""), (wd.group(1).strip() if wd else "")))
    for kind, exe, cwd in lines:
        print(f"{port}|{str(s.get('name'))[:26]}|{kind}|exe={exe[:70]}|cwd={cwd[:70]}")
