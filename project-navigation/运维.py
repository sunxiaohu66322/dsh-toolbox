# -*- coding: utf-8 -*-
"""运维.py —— 项目导航系统的一键启停、体检与恢复

管三样东西：
  ① 服务器.py      公共状态服务器（9180）
  ② 同步.py --watch  事件兜底同步（常驻，每 90 秒比对一次）
  ③ cloudflared    域名隧道（nav.1319766413.lifestyle）

命令：
    python 运维.py status     体检：三项都在不在、端口通不通、同步是否落后
    python 运维.py start      启动缺的（已在跑的不重启）
    python 运维.py stop       全部停掉
    python 运维.py restart    重启
    python 运维.py restore    从最近的快照备份恢复（列出来，不自动覆盖）
    python 运维.py heal       自愈：只补坏的那一项；隧道以「域名可达」为准（推荐定时跑）
    python 运维.py install    注册开机自启（BootTrigger）+ 每 3 分钟自愈
    python 运维.py uninstall  取消开机自启
    python 运维.py logs       看最近日志

设计约束（对齐 AGENTS.md 闪窗规则与铁律 18）：
  · 所有子进程 CREATE_NO_WINDOW，绝不弹黑框；
  · "起来了没有"只认目标自己的 /health，不认 Start-Process 的返回；
  · PID 落文件，stop 时先确认进程真的消失再报成功。
"""
from __future__ import annotations

import json
import msvcrt
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
DATA = os.path.join(HERE, "data")
LOGS = os.path.join(HERE, "logs")
PIDS = os.path.join(DATA, "pids.json")
CFD = os.path.join(HERE, "bin", "cloudflared.exe")
DOMAIN = "nav.1319766413.lifestyle"
TASK_NAME = "DSH项目导航 (开机)"
TASK_HEAL = "DSH项目导航 (自愈)"
HEAL_TUNNEL_COOLDOWN = 180   # 隧道重启限频：3 分钟内不重复重启，避免抖成重启风暴
                             # 2026-11-03 从 600 降到 180：当夜 02:40 隧道 QUIC 掉线，自愈
                             # 02:40:40 已检测到域名不通，但上次重启是 02:31:28（9.2 分钟前，
                             # <600s）被冷却挡住，拖到 02:43:43 才重启 —— 掉线凭空多 3 分钟。
                             # 180s 的语义 = 只挡"刚重启完 3 分钟内又掉"的真抖动；进程活了
                             # 3 分钟以上 + 域名不通 = 真死，立即重启。自愈间隔 3 分钟，冷却
                             # 180s 不会形成重启风暴（最多每 3 分钟一次）。
HEAL_EVERY_MIN = 3           # 自愈计划任务间隔（分钟）

CREATE_NO_WINDOW = 0x08000000
DETACHED = 0x00000008

# 绕开系统代理：本机 7890 代理会让 urllib 把健康检查也代理出去，
# 实测导致 /health 被代理侧回 403/501，运维 status 因此误报（2026-10-25 踩到）。
_NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def log(msg: str) -> None:
    os.makedirs(LOGS, exist_ok=True)
    print(msg)
    try:
        with open(os.path.join(LOGS, "ops.log"), "a", encoding="utf-8") as f:
            f.write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except OSError:
        pass


def pids_load() -> dict:
    if not os.path.exists(PIDS):
        return {}
    try:
        with open(PIDS, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def pids_save(d: dict) -> None:
    os.makedirs(DATA, exist_ok=True)
    with open(PIDS, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)


def alive(pid) -> bool:
    if not pid:
        return False
    try:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {int(pid)}", "/NH"],
                             capture_output=True, text=True, timeout=10,
                             creationflags=CREATE_NO_WINDOW)
        return str(int(pid)) in (out.stdout or "")
    except (subprocess.SubprocessError, ValueError, OSError):
        return False


def http_ok(url: str, timeout: float = 5) -> tuple:
    # UA 必须显式给：Cloudflare 会拦 `Python-urllib/3.13` 这个默认 UA 并回 403
    # （2026-10-25 实测：curl 默认 UA 200、空 UA 200、Python-urllib 403）。
    req = urllib.request.Request(url, headers={"user-agent": "dsh-project-nav-ops/1.0"})
    try:
        with _NO_PROXY.open(req, timeout=timeout) as r:
            return True, r.status, r.read(400).decode("utf-8", "ignore")
    except urllib.error.HTTPError as e:
        return False, e.code, ""
    except (urllib.error.URLError, OSError) as e:
        return False, 0, str(e)


def domain_ok(retries: int = 3, timeout: float = 8) -> tuple:
    """域名探测（带重试）。

    2026-10-25 实测教训：CF 边缘会偶发 Empty reply / 15s 超时，
    单次探测会把"暂时抖动"误报成"隧道断开"（status 因此报 domain_health=false，
    而同一时刻手动 curl 三次全 200）。所以这里必须重试，任意一次成功即算通。
    返回 (ok, code, 明细列表)。
    """
    tries = []
    for i in range(max(1, retries)):
        ok, code, body = http_ok(f"https://{DOMAIN}/health", timeout)
        tries.append({"try": i + 1, "ok": ok, "http": code,
                      "err": ("" if ok else (body or "")[:120])})
        if ok and code == 200:
            return True, code, tries
        if i + 1 < retries:
            time.sleep(1.5)
    return False, tries[-1]["http"], tries


def heal() -> dict:
    """自愈：只补坏掉的那一项，好的不动。

    与 start 的区别（这是 2026-10-25 公网故障的直接教训）：
      start 只认「PID 是否活着」。而当时的真实故障是
      **cloudflared 进程活着、但域名已经不通**（CF 侧 Empty reply / 超时）。
      这种状态下 start 会判 already=True 什么都不做，故障永远不恢复。
      heal 对隧道改为认「域名是否真的可达」，不可达才重启，并限频防抖。
    并发保护：计划任务与手工执行可能同时进来，用文件锁串行，
    否则两边都会判"进程不在"然后各起一个（实测造成 2 个 cloudflared 并存）。
    """
    lockf = None
    try:
        lockf = open(os.path.join(DATA, "heal.lock"), "w")
        msvcrt.locking(lockf.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        if lockf is not None:
            lockf.close()
        log("HEAL 跳过：另一个 heal 正在运行")
        return {"_summary": {"at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                             "bad": ["locked"], "healthy": True,
                             "note": "另一个 heal 正在运行，本次跳过"}}
    try:
        return _heal_locked()
    finally:
        try:
            msvcrt.locking(lockf.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        lockf.close()


def _heal_locked() -> dict:
    d = pids_load()
    res = {}
    now = int(time.time())

    # ① 服务器：以「端口上真有几个进程」为准（2026-11-03 修多实例并存）
    #    先清到零再起一个 —— 与隧道同一套做法。多实例并存时 /health 会被随机
    #    分给僵死进程，表现为"公网时通时不通"，比完全没有服务更难排查。
    srv_pids = server_port_pids()
    if len(srv_pids) > 1:
        cleaned, failed = [], []
        for p in srv_pids:
            (cleaned if _kill_pid(p) else failed).append(p)
        time.sleep(1.0)
        if failed:
            res["server"] = {"ok": False,
                             "error": f"存在 {len(srv_pids)} 个 9180 实例且清不掉（权限不足）",
                             "pids": srv_pids, "killed": cleaned, "still_alive": failed,
                             "hint": "由 SYSTEM 计划任务执行 heal 可清理"}
        else:
            res["server"] = {"ok": False,
                             "reason": f"发现 {len(srv_pids)} 个 9180 实例并存，清理后重起",
                             "pids": srv_pids, "killed": cleaned,
                             **start_server()}
    else:
        spid = d.get("server")
        if alive(spid) and http_ok("http://127.0.0.1:9180/health", 4)[0]:
            res["server"] = {"ok": True, "already": True, "pid": spid}
        else:
            res["server"] = start_server()

    # ② 同步：pid 在即可（它自己没有健康接口）
    d = pids_load()
    ypid = d.get("sync")
    if alive(ypid):
        res["sync"] = {"ok": True, "already": True, "pid": ypid}
    else:
        res["sync"] = start_sync()

    # ③ 隧道：以「真实进程数 + 域名可达」双条件判定
    pids_now = cloudflared_pids()
    if len(pids_now) == 0:
        res["tunnel"] = {"ok": False, "reason": "无 cloudflared 进程，启动", **start_tunnel()}
    elif len(pids_now) > 1:
        res["tunnel"] = {"ok": False,
                         "reason": f"发现 {len(pids_now)} 个 cloudflared 并存，清理后重起",
                         "pids": pids_now, **start_tunnel()}
    else:
        ok, code, tries = domain_ok(3, 8)
        if ok and code == 200:
            d = pids_load()
            if d.get("tunnel") != pids_now[0]:
                d["tunnel"] = pids_now[0]
                pids_save(d)
            res["tunnel"] = {"ok": True, "already": True, "pid": pids_now[0],
                             "domain_health": True}
        else:
            d = pids_load()
            last = int(d.get("last_tunnel_restart") or 0)
            cooldown = HEAL_TUNNEL_COOLDOWN
            if now - last < cooldown:
                res["tunnel"] = {"ok": False, "pid": pids_now[0], "domain_health": False,
                                 "reason": f"域名不通，但 {cooldown - (now - last)}s 内已重启过，避免抖动",
                                 "probe": tries}
            else:
                log(f"HEAL 隧道进程活着但域名不通（http={code}），重启隧道")
                _kill_pid(pids_now[0])
                d = pids_load()
                d.pop("tunnel", None)
                d["last_tunnel_restart"] = now
                pids_save(d)
                res["tunnel"] = {"ok": False, "reason": "域名不通 → 已重启隧道",
                                 "probe": tries, **start_tunnel()}

    bad = [k for k, v in res.items() if not v.get("ok")]
    res["_summary"] = {"at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                       "bad": bad, "healthy": not bad}
    if bad:
        log(f"HEAL 异常: {bad}")
        _write_alert(bad, res)
    else:
        log("HEAL 全部正常")
        _clear_alert()
    return res


def _alert_path() -> str:
    return os.path.join(LOGS, "ALERT.txt")


def _write_alert(bad: list, res: dict) -> None:
    """连续失败要留痕：不写文件的话故障会像 2026-10-25 那次一样静默。"""
    try:
        d = pids_load()
        n = int(d.get("heal_fails") or 0) + 1
        d["heal_fails"] = n
        pids_save(d)
        with open(_alert_path(), "w", encoding="utf-8") as f:
            f.write(f"时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
            f.write(f"连续异常次数: {n}\n")
            f.write(f"故障项: {bad}\n\n")
            f.write(json.dumps(res, ensure_ascii=False, indent=2))
    except OSError:
        pass


def _clear_alert() -> None:
    try:
        d = pids_load()
        if d.get("heal_fails"):
            d["heal_fails"] = 0
            pids_save(d)
        p = _alert_path()
        if os.path.exists(p):
            os.remove(p)
    except OSError:
        pass


def start_server() -> dict:
    d = pids_load()
    pid = d.get("server")
    if alive(pid) and http_ok("http://127.0.0.1:9180/health")[0]:
        return {"ok": True, "already": True, "pid": pid}
    os.makedirs(LOGS, exist_ok=True)
    out = open(os.path.join(LOGS, "server.out.log"), "ab")
    p = subprocess.Popen([PY, os.path.join(HERE, "服务器.py")],
                         cwd=HERE, stdout=out, stderr=subprocess.STDOUT,
                         creationflags=CREATE_NO_WINDOW, close_fds=True)
    d["server"] = p.pid
    pids_save(d)
    # 铁律 18：只认目标自证
    for _ in range(20):
        time.sleep(0.5)
        ok, _, _ = http_ok("http://127.0.0.1:9180/health", 2)
        if ok:
            return {"ok": True, "pid": p.pid, "verified": True}
    return {"ok": False, "pid": p.pid, "error": "启动后 /health 仍不通"}


def start_sync() -> dict:
    d = pids_load()
    pid = d.get("sync")
    if alive(pid):
        return {"ok": True, "already": True, "pid": pid}
    os.makedirs(LOGS, exist_ok=True)
    out = open(os.path.join(LOGS, "sync.out.log"), "ab")
    p = subprocess.Popen([PY, os.path.join(HERE, "同步.py"), "--watch", "--interval=90"],
                         cwd=HERE, stdout=out, stderr=subprocess.STDOUT,
                         creationflags=CREATE_NO_WINDOW, close_fds=True)
    d["sync"] = p.pid
    pids_save(d)
    time.sleep(2)
    return {"ok": alive(p.pid), "pid": p.pid}


def cloudflared_pids() -> list:
    """真实存在的 cloudflared 进程列表（唯一可信判据）。

    2026-10-25 踩坑（重要）：alive() 用 tasklist 判 PID，在
    Administrator 起的进程 / SYSTEM 计划任务 混跑时会误判成"已退出"，
    于是 start_tunnel 反复起新实例 —— 实测一次故障注入后堆到 2 个
    cloudflared 并存，而且**杀错那一个公网立刻 502**。
    所以启动前必须以「系统里真有几个 cloudflared.exe」为准，
    pids.json 只当缓存，不能当真相。
    """
    try:
        out = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq cloudflared.exe", "/NH", "/FO", "CSV"],
            capture_output=True, text=True, timeout=12, creationflags=CREATE_NO_WINDOW)
        pids = []
        for line in (out.stdout or "").splitlines():
            line = line.strip()
            if not line.lower().startswith('"cloudflared'):
                continue
            parts = [x.strip('"') for x in line.split('","')]
            if len(parts) >= 2:
                try:
                    pids.append(int(parts[1]))
                except ValueError:
                    pass
        return pids
    except (subprocess.SubprocessError, OSError):
        return []


def _kill_pid(pid: int) -> bool:
    try:
        subprocess.run(["taskkill", "/PID", str(int(pid)), "/T", "/F"],
                       capture_output=True, timeout=15, creationflags=CREATE_NO_WINDOW)
    except (subprocess.SubprocessError, OSError):
        pass
    for _ in range(20):
        if not alive(pid):
            return True
        time.sleep(0.3)
    return not alive(pid)


def server_port_pids() -> list:
    """真实监听 127.0.0.1:9180 的进程列表（唯一可信判据，不看 pids.json）。

    2026-11-03 踩坑（重要）：`ThreadingHTTPServer.allow_reuse_address` 在 Windows 上
    是 SO_REUSEADDR 语义 —— **允许多个进程同时 bind 同一端口**（Linux 上不是）。
    叠上 `_already_serving()` 的 1.2s 超时被当成「没人服务」，自愈每 3 分钟就新起
    一个实例、又从不杀旧的，实测堆到 **19 个进程同时 LISTEN 9180**。
    后果：新连接被随机分给僵死实例 → 直连 `/health` 8 秒超时、公网时通时不通、
    插件拿到的公网地址打不开。

    所以判断服务器活没活，必须以「端口上真有几个进程」为准，pids.json 只当缓存。
    """
    try:
        out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True,
                             timeout=20, creationflags=CREATE_NO_WINDOW)
    except (subprocess.SubprocessError, OSError):
        return []
    pids = set()
    for line in (out.stdout or "").splitlines():
        if ":9180" not in line:
            continue
        if "LISTENING" not in line.upper():
            continue
        parts = line.split()
        if parts and parts[-1].isdigit():
            pids.add(int(parts[-1]))
    return sorted(pids)


def start_tunnel() -> dict:
    d = pids_load()
    pids = cloudflared_pids()

    # 已有一个：复用，绝不新起（这是防堆积的关键）
    if len(pids) == 1:
        if d.get("tunnel") != pids[0]:
            d["tunnel"] = pids[0]
            pids_save(d)
        ok, code, _ = domain_ok(2, 8)
        return {"ok": True, "already": True, "pid": pids[0], "domain_health": ok}

    # 有多个：清到零再起一个（防两个并存时互相争连接）
    cleaned, failed = [], []
    if len(pids) > 1:
        for p in pids:
            (cleaned if _kill_pid(p) else failed).append(p)
        time.sleep(1.5)
        if failed:
            return {"ok": False, "error": "存在多个 cloudflared 且清不掉（权限不足）",
                    "pids": pids, "killed": cleaned, "still_alive": failed,
                    "hint": "由 SYSTEM 计划任务执行 heal 可清理"}

    if not os.path.exists(CFD):
        return {"ok": False, "error": "缺 bin/cloudflared.exe"}
    tokf = os.path.join(DATA, "tunnel_token.txt")
    if not os.path.exists(tokf):
        return {"ok": False, "error": "缺 data/tunnel_token.txt"}
    with open(tokf, "r", encoding="ascii") as f:
        tok = f.read().strip()
    os.makedirs(LOGS, exist_ok=True)
    out = open(os.path.join(LOGS, "tunnel.out.log"), "ab")
    env = dict(os.environ)
    env["HOME"] = os.path.join(DATA, "cfd")   # 绕开 F:\Users\... 的目录权限问题

    # ── 强制直连（2026-10-26 实测加固）────────────────────────────────
    # 事实：cloudflared 是 Go 程序，只读环境变量、不读 WinINET 系统代理。
    # 实测系统代理 127.0.0.1:7890 开着时，它照样直连（出口 113.194.195.22
    # 中国联通南昌）；它连到 lax01/10/11/12/13 是 Cloudflare 的 BGP anycast
    # 路由决定的（198.41.192.x / 198.41.200.x 从国内出口被路由到洛杉矶），
    # 与代理无关 —— 所以"改代理"解决不了，只能固化直连 + 改协议。
    # 这里显式清空代理变量并设 NO_PROXY=*，将来任何人设了全局 HTTP_PROXY
    # 或者换了代理软件，都不会把隧道带偏。
    for _k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
               "http_proxy", "https_proxy", "all_proxy"):
        env.pop(_k, None)
    env["NO_PROXY"] = "*"
    env["no_proxy"] = "*"

    # ── 边缘选型（2026-10-26 实测依据）─────────────────────────────
    # 【已证伪并回滚】曾试 --protocol http2 + --ha-connections 6：
    #   precheck 报 suggested_protocol=http2、6 条连接全部 http2 注册成功、
    #   启动零超时 —— 但**实际业务请求反而更差**：
    #   公网 /health 连打 10 次，5 次超时（12s），成功的也要 1365–9715ms；
    #   而 quic 时期 10 次失败 0–2 次、成功多在 1–3s。
    #   原因：TCP 7844 是非标端口，跨境 RTT≈270ms 下 HTTP/2 队头阻塞 +
    #   TCP 重传代价远高于 QUIC；QUIC 的 0-RTT/多路复用在这种链路上更优。
    #   → 结论：**保持 quic（默认），不要改协议**。日志里的 13% QUIC 拨号
    #     超时是启动期的，4 条连接有冗余，1 条超时不影响服务。
    # 只保留 --edge-ip-version 4：避免 IPv6 半通时 happy-eyeballs 反复
    # 切换拖慢握手（本机 IPv6 只有链路本地地址，无全局路由）。
    p = subprocess.Popen([CFD,
                          "--edge-ip-version", "4",
                          "tunnel", "--no-autoupdate", "run", "--token", tok],
                         cwd=HERE, stdout=out, stderr=subprocess.STDOUT,
                         creationflags=CREATE_NO_WINDOW, close_fds=True, env=env)
    d["tunnel"] = p.pid
    if cleaned:
        d["tunnel_cleaned"] = cleaned
    pids_save(d)
    for _ in range(26):
        time.sleep(1.5)
        ok, code, _ = domain_ok(1, 6)
        if ok and code == 200:
            return {"ok": True, "pid": p.pid, "verified": True,
                    "note": "域名 /health 已通", "dup_cleaned": cleaned}
    return {"ok": alive(p.pid), "pid": p.pid, "verified": False,
            "note": "进程在，但域名还没通（可能 DNS 传播或 CF 侧延迟）"}


def stop_all() -> dict:
    d = pids_load()
    res = {}
    for k in ("sync", "tunnel", "server"):
        pid = d.get(k)
        if not pid:
            res[k] = "无记录"
            continue
        if not alive(pid):
            res[k] = "已不在"
            continue
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           capture_output=True, timeout=15, creationflags=CREATE_NO_WINDOW)
        except (subprocess.SubprocessError, OSError):
            pass
        # 确认真的消失（taskkill 是异步的）
        for _ in range(20):
            if not alive(pid):
                break
            time.sleep(0.3)
        res[k] = "已停止" if not alive(pid) else "仍在运行（需手工处理）"
    pids_save({})
    return res


def status() -> dict:
    d = pids_load()
    h_ok, h_code, h_body = http_ok("http://127.0.0.1:9180/health", 4)
    try:
        with _NO_PROXY.open("http://127.0.0.1:9180/api/nav/overview", timeout=6) as r:
            ov = json.loads(r.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, json.JSONDecodeError):
        ov = {}
    d_ok, d_code, d_tries = domain_ok(3, 8)

    # 同步落后判定
    lag = []
    try:
        with _NO_PROXY.open("http://127.0.0.1:9180/api/nav/overview", timeout=6) as r:
            pass
        projs = ov.get("projects") or []
        for p in projs:
            if p.get("is_public") and int(p.get("revision") or 0) > 0:
                try:
                    with _NO_PROXY.open(
                            f"http://127.0.0.1:9180/api/public/projects/{p['id']}", timeout=6) as r2:
                        srv = json.loads(r2.read().decode("utf-8"))
                    if int(srv.get("revision") or 0) < int(p.get("revision") or 0):
                        lag.append({"id": p["id"], "local": p["revision"],
                                    "public": srv.get("revision")})
                except (urllib.error.URLError, OSError, json.JSONDecodeError):
                    lag.append({"id": p["id"], "local": p.get("revision"),
                                "public": "读不到"})
    except (urllib.error.URLError, OSError):
        pass

    return {
        "server": {"pid": d.get("server"), "alive": alive(d.get("server")),
                   "health": h_ok, "http": h_code},
        "sync": {"pid": d.get("sync"), "alive": alive(d.get("sync"))},
        "tunnel": {"pid": d.get("tunnel"), "alive": alive(d.get("tunnel")),
                   "domain_health": d_ok, "http": d_code, "url": f"https://{DOMAIN}",
                   "probe": d_tries},
        "projects": ov.get("total"), "public": ov.get("public"),
        "pending_sync": ov.get("pending_sync"),
        "sync_lag": lag,
    }


def restore_list() -> dict:
    pub = os.path.join(DATA, "public")
    out = {}
    if not os.path.isdir(pub):
        return {}
    for fn in sorted(os.listdir(pub)):
        if ".json.bak-" in fn:
            pid = fn.split(".json.bak-")[0]
            out.setdefault(pid, []).append(fn)
    return out


def install_task() -> dict:
    """注册两条计划任务（都是 SYSTEM，不依赖用户登录）。

    2026-10-25 改：原来是 /SC ONLOGON —— 名字叫"开机"但实际是"登录时"，
    开机后停在登录界面就永远不启动（当天实测重启后三服务全 dead）。
    现在：
      ① DSH项目导航 (开机)  ONSTART  —— 开机即起，不等登录
      ② DSH项目导航 (自愈)  每 3 分钟 heal —— 崩了自动恢复 + 清理重复实例
    """
    ops = os.path.join(HERE, "运维.py")
    r1 = subprocess.run(
        ["schtasks", "/Create", "/TN", TASK_NAME,
         "/TR", f'"{PY}" "{ops}" start', "/SC", "ONSTART",
         "/RU", "SYSTEM", "/RL", "HIGHEST", "/F"],
        capture_output=True, text=True, timeout=30, creationflags=CREATE_NO_WINDOW)
    r2 = subprocess.run(
        ["schtasks", "/Create", "/TN", TASK_HEAL,
         "/TR", f'"{PY}" "{ops}" heal', "/SC", "MINUTE", "/MO", str(HEAL_EVERY_MIN),
         "/RU", "SYSTEM", "/RL", "HIGHEST", "/F"],
        capture_output=True, text=True, timeout=30, creationflags=CREATE_NO_WINDOW)
    return {
        "boot": {"ok": r1.returncode == 0, "out": (r1.stdout or "").strip(),
                 "err": (r1.stderr or "").strip()},
        "heal": {"ok": r2.returncode == 0, "out": (r2.stdout or "").strip(),
                 "err": (r2.stderr or "").strip()},
    }


def uninstall_task() -> dict:
    r = subprocess.run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"],
                       capture_output=True, text=True, timeout=30,
                       creationflags=CREATE_NO_WINDOW)
    return {"ok": r.returncode == 0, "stdout": (r.stdout or "").strip(),
            "stderr": (r.stderr or "").strip()}


def tail_logs(n: int = 12) -> dict:
    out = {}
    for name in ("server.out.log", "sync.out.log", "tunnel.out.log", "ops.log"):
        p = os.path.join(LOGS, name)
        if os.path.exists(p):
            try:
                with open(p, "r", encoding="utf-8", errors="ignore") as f:
                    out[name] = f.readlines()[-n:]
            except OSError:
                out[name] = ["(读取失败)"]
    return out


def do_start() -> dict:
    r = {"server": start_server()}
    if not r["server"].get("ok"):
        return r  # 服务器起不来，后面都不用试
    r["sync"] = start_sync()
    r["tunnel"] = start_tunnel()
    return r


def main() -> int:
    cmd = (sys.argv[1] if len(sys.argv) > 1 else "status").lower()
    if cmd == "start":
        r = do_start()
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0 if all(v.get("ok") for v in r.values()) else 1
    if cmd == "stop":
        print(json.dumps(stop_all(), ensure_ascii=False, indent=2)); return 0
    if cmd == "restart":
        print(json.dumps(stop_all(), ensure_ascii=False, indent=2))
        time.sleep(1)
        r = do_start()
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0 if all(v.get("ok") for v in r.values()) else 1
    if cmd == "heal":
        r = heal()
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0 if r["_summary"]["healthy"] else 3
    if cmd == "status":
        s = status()
        print(json.dumps(s, ensure_ascii=False, indent=2))
        healthy = (s["server"]["alive"] and s["server"]["health"]
                   and s["tunnel"]["domain_health"] and not s["sync_lag"])
        return 0 if healthy else 3
    if cmd == "restore":
        print(json.dumps(restore_list(), ensure_ascii=False, indent=2))
        return 0
    if cmd == "install":
        print(json.dumps(install_task(), ensure_ascii=False, indent=2)); return 0
    if cmd == "uninstall":
        print(json.dumps(uninstall_task(), ensure_ascii=False, indent=2)); return 0
    if cmd == "logs":
        for k, v in tail_logs().items():
            print(f"\n=== {k} ===")
            print("".join(v).rstrip())
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
