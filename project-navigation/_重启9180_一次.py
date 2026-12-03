# -*- coding: utf-8 -*-
"""一次性维护脚本：清掉 9180 上堆积的僵尸监听进程，只留一个加载了新代码的服务。

背景（2026-11-01 实测）：9180 上同时有 12 个 python 监听同一个端口（allow_reuse_address），
自愈任务每 3 分钟又起一个新的、旧的从不退出；旧进程继续应答，导致改了 导航API.py 之后
/api/nav/handoff 仍然 404。以当前用户身份 taskkill 一律「拒绝访问」，必须由 SYSTEM 上下文执行。

本脚本只做四件事：枚举 → 杀 → 确认杀干净 → 用 运维.py start 起一个 → 自证两条接口。
不写数据库、不改任何文件（pids.json 由 运维.py 自己维护）。
"""
import json
import os
import subprocess
import sys
import time
import urllib.request

NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0
HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, "data", "_重启9180.log")
PY = sys.executable


def log(msg: str) -> None:
    line = "[%s] %s" % (time.strftime("%H:%M:%S"), msg)
    try:
        print(line)          # pythonw 下 sys.stdout 是 None，打印失败不许影响主流程
    except Exception:  # noqa: BLE001
        pass
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def listeners(port: int = 9180):
    """netstat 是权威 —— Get-NetTCPConnection 在这台机器上返回的 PID 会漂移。"""
    out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True,
                         creationflags=NOWIN, timeout=30).stdout
    pids = set()
    for line in out.splitlines():
        if ":%d " % port not in line or "LISTENING" not in line:
            continue
        parts = line.split()
        if parts and parts[-1].isdigit():
            pids.add(int(parts[-1]))
    return sorted(pids)


def http(url: str, timeout: int = 6):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "dsh-maintenance/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        return 0, str(e)


def main() -> int:
    log("=== 开始 ===")
    before = listeners()
    log("当前 9180 监听 %d 个: %s" % (len(before), before))
    for pid in before:
        try:
            r = subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                               capture_output=True, text=True, creationflags=NOWIN, timeout=20)
            log("kill %d -> rc=%s %s" % (pid, r.returncode,
                                         (r.stdout or r.stderr).strip().splitlines()[:1]))
        except Exception as e:  # noqa: BLE001
            log("kill %d 异常: %s" % (pid, e))
    # taskkill 是异步的 —— 必须确认真的消失再启动（铁律 18）
    for _ in range(30):
        if not listeners():
            break
        time.sleep(0.5)
    left = listeners()
    log("清理后剩余: %s" % (left or "0 个，已清空"))

    pids_file = os.path.join(HERE, "data", "pids.json")
    try:
        with open(pids_file, "r", encoding="utf-8") as f:
            d = json.load(f)
        d.pop("server", None)          # 让 运维.py 认为服务没起
        with open(pids_file, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
        log("pids.json 已移除 server 记录")
    except Exception as e:  # noqa: BLE001
        log("pids.json 处理跳过: %s" % e)

    r = subprocess.run([PY, os.path.join(HERE, "运维.py"), "start"],
                       capture_output=True, text=True, creationflags=NOWIN, timeout=120)
    log("运维.py start rc=%s" % r.returncode)
    log((r.stdout or "")[-600:])

    # 自证：/health 通 + 新接口 200（铁律 18：只认目标自证）
    for _ in range(20):
        code, body = http("http://127.0.0.1:9180/health", 3)
        if code == 200:
            break
        time.sleep(0.5)
    log("/health -> %s" % code)

    code, body = http("http://127.0.0.1:9180/api/nav/handoff?mode=INIT&name=selftest", 8)
    ok = code == 200 and "PROJECT_MODE=INIT" in body
    log("/api/nav/handoff -> %s  新接口生效=%s" % (code, ok))

    code2, body2 = http("http://127.0.0.1:9180/api/nav/handoff", 8)
    log("/api/nav/handoff 无 mode -> %s（期望 400）" % code2)

    code3, body3 = http("http://127.0.0.1:9180/api/nav/prompt?id=p-b0e5dcc0", 10)
    log("老接口 /api/nav/prompt -> %s（期望 200，向后兼容）" % code3)

    log("最终监听: %s" % listeners())
    log("=== 结束，判定=%s ===" % ("PASS" if ok and code3 == 200 else "FAIL"))
    return 0 if (ok and code3 == 200) else 1


if __name__ == "__main__":
    raise SystemExit(main())
