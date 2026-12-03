"""抓闪窗：高频（60ms）采样本机新出现的进程，记录命令行与父进程链。

为什么不用现成工具：本机 nowindow_watch 的采样脚本依赖 Add-Type（.NET 编译），
在当前会话里被拒（客户端没有所需的特权）。psutil 不需要任何编译，能直接读到
刚创建进程的 cmdline —— 一闪而过的窗口也能留下证据。

用法（用 pythonw 跑，自己不弹黑框）：
    pythonw.exe _抓闪窗.py 25 D:\\DSH_Cache\\cache\\tmp\\_闪窗记录.json
"""
from __future__ import annotations

import json
import sys
import time

import psutil

WATCH = {"powershell", "pwsh", "cmd", "conhost", "wscript", "cscript", "mshta",
         "tasklist", "wmic", "schtasks", "reg", "sc", "net", "netsh", "curl",
         "python", "pythonw", "tar", "robocopy", "node", "explorer"}


def main() -> int:
    secs = float(sys.argv[1]) if len(sys.argv) > 1 else 25.0
    out_path = sys.argv[2] if len(sys.argv) > 2 else str(
        __import__("pathlib").Path(__file__).with_name("_闪窗记录.json"))

    seen = {p.pid for p in psutil.process_iter()}
    t0 = time.time()
    rows: list[dict] = []
    while time.time() - t0 < secs:
        try:
            for p in psutil.process_iter(["pid", "name", "cmdline", "ppid"]):
                if p.info["pid"] in seen:
                    continue
                seen.add(p.info["pid"])
                try:
                    cl = " ".join(p.info.get("cmdline") or [])
                except Exception:
                    cl = ""
                ppid = p.info.get("ppid") or 0
                try:
                    parent = psutil.Process(ppid).name()
                except Exception:
                    parent = "?"
                rows.append({
                    "t": round(time.time() - t0, 2),
                    "pid": p.info["pid"],
                    "name": (p.info.get("name") or "").lower().replace(".exe", ""),
                    "parent": parent,
                    "ppid": ppid,
                    "cmd": cl[:260],
                })
        except Exception:
            pass
        time.sleep(0.06)

    hits = [r for r in rows if r["name"] in WATCH]
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"window": secs, "all_new": rows, "suspects": hits}, f,
                  ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
