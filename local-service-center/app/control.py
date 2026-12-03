"""控制层：真实的启动 / 停止 / 重启 / 诊断。

安全约定：
  · 只操作「已登记」的服务；未登记端口一律不碰。
  · 杀进程前检查保护名单（系统关键进程一律拒绝）。
  · 每次操作都做「事后验证」：等端口真的通了 / 真的关了，才算成功。
  · 报了成功就一定是验证过的；验证不过就报失败并给原因。
"""
from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psutil

from . import scanner, store

CREATE_NO_WINDOW = 0x08000000

# 绝不允许结束的进程（名字小写）
PROTECTED_NAMES = {
    "system", "system idle process", "registry", "smss.exe", "csrss.exe",
    "wininit.exe", "services.exe", "lsass.exe", "winlogon.exe", "svchost.exe",
    "dwm.exe", "fontdrvhost.exe", "explorer.exe", "lsm.exe", "trustedinstaller.exe",
    "wininit.exe", "audiodg.exe", "sihost.exe", "taskhostw.exe", "ctfmon.exe",
}

PROTECTED_EXES = {"lsass.exe", "wininit.exe", "services.exe", "csrss.exe", "smss.exe",
                  "winlogon.exe", "svchost.exe"}

# 允许被「端口属主兜底清退」的进程类型（常见服务运行时）
# 不在名单里的进程一律不碰 —— 宁可报失败，也不误杀一个不认识的程序。
KILLABLE_RUNTIMES = {
    "python.exe", "pythonw.exe", "py.exe", "node.exe", "bun.exe", "deno.exe",
    "java.exe", "javaw.exe", "dotnet.exe", "php.exe", "ruby.exe", "perl.exe",
    "go.exe", "nginx.exe", "caddy.exe", "httpd.exe", "redis-server.exe",
}


class SafetyError(RuntimeError):
    """出于安全考虑拒绝执行（会在界面里明确显示原因）。"""


@dataclass
class OpResult:
    ok: bool
    action: str
    service: str
    message: str = ""
    steps: list[str] = field(default_factory=list)
    error: str = ""

    def add(self, text: str) -> None:
        self.steps.append(text)


# ---------------------------------------------------------------- 通用工具
def is_elevated() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def integrity_level() -> str:
    """当前进程的完整性级别：System / High / Medium / Low。

    低完整性（Low IL，常见于沙箱、AppContainer、受限启动器）下，
    即使账号在管理员组里，也无法「启动」计划任务 —— schtasks /Run 只会
    回一句「拒绝访问」。这时必须把真实原因告诉用户，不能含糊。
    """
    try:
        TOKEN_QUERY = 0x0008
        TokenIntegrityLevel = 25
        advapi32 = ctypes.windll.advapi32
        kernel32 = ctypes.windll.kernel32
        # 只声明 restype（否则 64 位下指针被截断成 int）；argtypes 不声明，
        # 让 ctypes 自行处理 byref/buffer 的转换。
        advapi32.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
        advapi32.GetSidSubAuthority.restype = ctypes.POINTER(ctypes.c_ulong)
        # 64 位下句柄必须声明成指针，否则被截断成 -1，OpenProcessToken 直接失败
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p

        token = ctypes.c_void_p()
        if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), TOKEN_QUERY,
                                         ctypes.byref(token)):
            return ""
        try:
            size = ctypes.c_ulong(0)
            advapi32.GetTokenInformation(token, TokenIntegrityLevel, None, 0, ctypes.byref(size))
            if not size.value:
                return ""
            buf = ctypes.create_string_buffer(size.value)
            need = ctypes.c_ulong(size.value)
            if not advapi32.GetTokenInformation(token, TokenIntegrityLevel, ctypes.byref(buf),
                                                need, ctypes.byref(need)):
                return ""
            # TOKEN_MANDATORY_LABEL = { SID_AND_ATTRIBUTES { PSID Sid; DWORD Attributes; } }
            sid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
            if not sid:
                return ""
            count = advapi32.GetSidSubAuthorityCount(sid)[0]
            if not count:
                return ""
            rid = advapi32.GetSidSubAuthority(sid, count - 1)[0]
            return {
                0x1000: "Low",
                0x2000: "Medium",
                0x3000: "High",
                0x4000: "System",
            }.get(rid, f"0x{rid:x}")
        finally:
            kernel32.CloseHandle(token)
    except Exception:
        return ""


def split_args(text: str) -> list[str]:
    """按 Windows 规则拆分命令行参数（不会吃掉反斜杠路径）。"""
    text = (text or "").strip()
    if not text:
        return []
    try:
        from ctypes import POINTER, byref, c_int, c_wchar_p, windll
        shell32 = windll.shell32
        shell32.CommandLineToArgvW.restype = POINTER(c_wchar_p)
        n = c_int()
        argv = shell32.CommandLineToArgvW(text, byref(n))
        if not argv:
            return text.split()
        try:
            return [argv[i] for i in range(n.value)]
        finally:
            try:
                windll.kernel32.LocalFree(ctypes.cast(argv, ctypes.c_void_p))
            except Exception:
                pass
    except Exception:
        return text.split()


def _run(cmd: list[str], timeout: float = 25.0, cwd: str | None = None) -> tuple[int, str]:
    flags = CREATE_NO_WINDOW
    try:
        p = subprocess.run(
            cmd, cwd=cwd or None, timeout=timeout, creationflags=flags,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        out = (p.stdout or b"").decode("gbk", errors="replace")
        return p.returncode, out.strip()
    except FileNotFoundError:
        return 127, f"找不到命令：{cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, f"命令超时（{timeout}s）：{' '.join(cmd)}"
    except Exception as e:
        return 1, f"{type(e).__name__}: {e}"


def port_pids(port: int) -> list[int]:
    out = []
    try:
        for c in psutil.net_connections(kind="tcp"):
            if c.status == psutil.CONN_LISTEN and c.laddr and c.laddr.port == port and c.pid:
                if c.pid not in out:
                    out.append(c.pid)
    except Exception:
        pass
    return out


def wait_port(port: int, want_open: bool, timeout: float, interval: float = 0.5) -> bool:
    deadline = time.time() + max(1.0, timeout)
    while time.time() < deadline:
        open_now = bool(port_pids(port)) or scanner.tcp_check("127.0.0.1", port, 0.4)
        if open_now == want_open:
            return True
        time.sleep(interval)
    return (bool(port_pids(port)) or scanner.tcp_check("127.0.0.1", port, 0.4)) == want_open


def learn_from_port(port: int) -> dict:
    """从当前监听该端口的真实进程，反推可用的启动命令。"""
    pids = port_pids(port)
    if not pids:
        raise SafetyError(f"端口 {port} 当前没有监听进程，学不到启动方式")
    pid = pids[0]
    try:
        p = psutil.Process(pid)
        info = {
            "pid": pid,
            "name": p.name(),
            "exe": p.exe(),
            "cmdline": " ".join(p.cmdline()),
            "cwd": p.cwd(),
            "user": p.username(),
        }
    except psutil.AccessDenied:
        raise SafetyError(
            f"进程 {pid} 的信息被系统拒绝读取（通常是因为它由计划任务在另一个会话里启动）。\n"
            "请改用「运行计划任务」方式配置启动：在下方填写对应的计划任务名称。"
        )
    except Exception as e:
        raise SafetyError(f"读取进程 {pid} 失败：{e}")
    if not info["exe"]:
        raise SafetyError(f"进程 {pid} 没有可执行文件路径，无法用于启动")
    argv = split_args(info["cmdline"])
    if argv:
        info["start_exe"] = argv[0]
        info["start_args"] = " ".join(argv[1:])
    else:
        info["start_exe"] = info["exe"]
        info["start_args"] = ""
    return info


def schedulable_tasks() -> list[str]:
    """列出本机计划任务名（去掉根路径的前导反斜杠，便于直接填进 schtasks /TN）。"""
    rc, out = _run(["schtasks", "/Query", "/FO", "CSV", "/NH"], timeout=20)
    names = []
    if rc == 0:
        for line in out.splitlines():
            line = line.strip()
            if not line.startswith('"'):
                continue
            raw = line.split('","')[0].strip().strip('"')
            # 根任务叫 "\任务名"，子目录任务叫 "\目录\任务名"
            name = raw[1:] if raw.startswith("\\") else raw
            if name:
                names.append(name)
    return sorted(set(names))


def windows_services() -> list[str]:
    rc, out = _run(["sc", "query", "type=", "service", "state=", "all"], timeout=20)
    names = []
    if rc == 0:
        for line in out.splitlines():
            line = line.strip()
            if line.upper().startswith("SERVICE_NAME:"):
                names.append(line.split(":", 1)[1].strip())
    return sorted(set(names))


# ---------------------------------------------------------------- 启动
def start_service(rec: dict, settings: dict | None = None) -> OpResult:
    settings = settings or store.load_settings()
    name = rec.get("name") or f"端口 {rec.get('port')}"
    res = OpResult(ok=False, action="启动", service=name)
    port = int(rec.get("port") or 0)
    mode = rec.get("start_mode") or "none"
    wait_s = float(settings.get("start_wait_seconds") or 45)

    if port and port_pids(port):
        res.ok = True
        res.message = f"端口 {port} 已经在监听，无需启动"
        res.add(f"检查：端口 {port} 已处于监听状态")
        return res

    if mode == "none":
        res.error = ("该服务未配置启动方式，无法启动。\n"
                     "请点「编辑服务配置」补充：程序路径 / 计划任务名 / Windows 服务名。")
        return res

    try:
        if mode == "command":
            _start_command(rec, res)
        elif mode == "scheduled_task":
            _start_task(rec, res)
        elif mode == "windows_service":
            _start_winsvc(rec, res)
        elif mode == "http_api":
            _start_http(rec, res)
        else:
            raise SafetyError(f"未知的启动方式：{mode}")
    except SafetyError as e:
        res.error = str(e)
        return res
    except Exception as e:
        res.error = f"启动时发生异常：{type(e).__name__}: {e}"
        return res

    # ---- 事后验证：端口必须真的起来
    if port:
        ok = wait_port(port, True, wait_s)
        if ok:
            res.add(f"验证：端口 {port} 已开始监听")
            health = _verify_health(rec, settings)
            if health is None:
                res.ok = True
                res.message = f"已启动，端口 {port} 监听正常"
            elif health.get("ok"):
                res.ok = True
                res.message = f"已启动，端口 {port} 监听正常，健康检查通过"
                res.add(f"健康检查：HTTP {health.get('status')}（{health.get('elapsed')}s）")
            else:
                res.ok = False
                res.message = f"进程已拉起，但健康检查失败"
                res.error = str(health.get("error") or f"HTTP {health.get('status')}")
        else:
            res.add(f"验证：等待 {wait_s:.0f} 秒后端口 {port} 仍未监听")
            tail = _log_tail(rec, 20)
            if tail:
                res.add("最近日志：\n" + tail)
            res.error = (f"启动命令已执行，但 {wait_s:.0f} 秒内端口 {port} 没有起来。\n"
                         "可能原因：程序报错退出、端口被占用、工作目录不对、缺少运行环境。\n"
                         "请查看该服务的日志，或点「诊断」。")
    else:
        res.ok = True
        res.message = "启动命令已执行（该服务未配置端口，无法做端口验证）"
        res.add("提示：未配置端口，无法验证是否真的启动成功")
    return res


def _start_command(rec: dict, res: OpResult) -> None:
    exe = (rec.get("start_exe") or "").strip()
    if not exe:
        raise SafetyError("启动方式为「执行程序 / 脚本」，但没有填写程序路径")
    args = split_args(rec.get("start_args") or "")
    cwd = (rec.get("start_cwd") or "").strip() or None
    if cwd and not Path(cwd).is_dir():
        raise SafetyError(f"工作目录不存在：{cwd}")

    if exe.lower().endswith((".bat", ".cmd")):
        cmd = [os.environ.get("COMSPEC", "cmd.exe"), "/c", exe] + args
    elif exe.lower().endswith((".ps1",)):
        cmd = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", exe] + args
    else:
        resolved = exe if Path(exe).exists() else (shutil.which(exe) or exe)
        if not Path(resolved).exists() and not shutil.which(exe):
            raise SafetyError(f"找不到可执行文件：{exe}")
        cmd = [resolved] + args

    try:
        p = subprocess.Popen(
            cmd, cwd=cwd, creationflags=CREATE_NO_WINDOW,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except OSError as e:
        raise SafetyError(f"启动失败：{e}")
    res.add("已执行：" + " ".join(cmd))
    res.add(f"新进程 PID={p.pid}")
    store.applog(f"启动 {rec.get('name')} → {' '.join(cmd)} (pid={p.pid})")


def _start_task(rec: dict, res: OpResult) -> None:
    task = (rec.get("task_name") or "").strip()
    if not task:
        raise SafetyError("启动方式为「运行计划任务」，但没有填写计划任务名称")

    # 刚结束的任务常常在几秒内仍处于「收尾中」，此时 schtasks /Run 会返回
    # 「错误: 拒绝访问」。这是瞬时状态，不是权限问题 —— 退避重试即可。
    attempts = 3
    last = ""
    for i in range(1, attempts + 1):
        rc, out = _run(["schtasks", "/Run", "/TN", task], timeout=40)
        last = out or last
        tag = f"（第 {i}/{attempts} 次）" if attempts > 1 else ""
        res.add(f"schtasks /Run /TN \"{task}\" → 退出码 {rc}{tag}")
        if out:
            res.add(out.splitlines()[0])
        if rc == 0:
            res.message = "已触发计划任务"
            return
        transient = ("拒绝访问" in out) or ("access is denied" in out.lower()) or ("0x80070005" in out)
        if not transient or i == attempts:
            lvl = integrity_level()
            if lvl == "Low":
                hint = ("\n原因已定位：本程序当前运行在「低完整性」受限环境（Low IL）。"
                        "这种环境能读取计划任务，但无法启动它 —— 与账号权限高低无关。"
                        "请改为双击桌面快捷方式运行本程序。")
            else:
                hint = ("\n排查方向：① 上一个实例尚未完全退出 —— 等 30 秒后再点一次；"
                        "② 若本程序是从沙箱/受限启动器里拉起的，改为双击桌面快捷方式运行"
                        "（受限环境无法启动计划任务）。")
            raise SafetyError(f"计划任务启动失败（退出码 {rc}）：{out}{hint}")
        res.add("该错误通常是「上一个实例尚未完全退出」造成的瞬时状态，2.5 秒后重试")
        time.sleep(2.5)
    raise SafetyError(f"计划任务启动失败：{last}")


def _start_winsvc(rec: dict, res: OpResult) -> None:
    svc = (rec.get("service_name") or "").strip()
    if not svc:
        raise SafetyError("启动方式为「启动 Windows 服务」，但没有填写服务名")
    rc, out = _run(["sc", "start", svc], timeout=40)
    res.add(f"sc start {svc} → 退出码 {rc}")
    if out:
        res.add(" | ".join(out.splitlines()[:4]))
    # 1056 = 服务已在运行，视为成功
    if rc not in (0, 1056):
        raise SafetyError(f"启动 Windows 服务失败（退出码 {rc}）。{out}")


def _start_http(rec: dict, res: OpResult) -> None:
    url = (rec.get("start_url") or "").strip()
    if not url:
        raise SafetyError("启动方式为「调用 HTTP 接口」，但没有填写接口地址")
    r = scanner.http_probe(url, timeout=8)
    res.add(f"POST {url} → {r.get('status')} {r.get('error') or ''}")
    if not r.get("ok"):
        raise SafetyError(f"接口调用失败：{r.get('error') or r.get('status')}")


# ---------------------------------------------------------------- 停止
def stop_service(rec: dict, settings: dict | None = None) -> OpResult:
    settings = settings or store.load_settings()
    name = rec.get("name") or f"端口 {rec.get('port')}"
    res = OpResult(ok=False, action="停止", service=name)
    port = int(rec.get("port") or 0)
    mode = rec.get("stop_mode") or "none"
    wait_s = float(settings.get("stop_wait_seconds") or 20)

    if port and not port_pids(port) and not scanner.tcp_check("127.0.0.1", port, 0.4):
        res.ok = True
        res.message = f"端口 {port} 本来就没有在监听，无需停止"
        return res

    if mode == "none":
        res.error = ("该服务未配置停止方式，无法停止。\n"
                     "请点「编辑服务配置」补充：结束进程 / 停止命令 / 计划任务名 / Windows 服务名。")
        return res

    try:
        if mode == "pid":
            _stop_by_pid(rec, res)
        elif mode == "command":
            _stop_command(rec, res)
        elif mode == "scheduled_task":
            _stop_task(rec, res)
        elif mode == "windows_service":
            _stop_winsvc(rec, res)
        elif mode == "http_api":
            _start_http(rec, res)
        else:
            raise SafetyError(f"未知的停止方式：{mode}")
    except SafetyError as e:
        res.error = str(e)
        return res
    except Exception as e:
        res.error = f"停止时发生异常：{type(e).__name__}: {e}"
        return res

    if port:
        released = wait_port(port, False, wait_s)
        if not released:
            # schtasks /End 对 pythonw 这类进程常常要 20~40 秒才真正退出，
            # 先给一段宽限，避免把「正在优雅退出」误判成「停止失败」。
            res.add(f"验证：等待 {wait_s:.0f} 秒后端口 {port} 仍在监听，再宽限 10 秒")
            released = wait_port(port, False, 10.0)
        if released:
            res.ok = True
            res.message = f"已停止，端口 {port} 已释放"
            res.add(f"验证：端口 {port} 已不再监听")
        else:
            pids = port_pids(port)
            res.add(f"验证：宽限结束后端口 {port} 仍在监听")
            owner = ""
            if pids:
                try:
                    p = psutil.Process(pids[0])
                    owner = f"{p.name()}（PID {pids[0]}）"
                    res.add(f"仍占用端口的进程：{owner}")
                except Exception:
                    pass

            # 停止命令执行了、端口却没释放 —— 最常见的原因是「进程与任务实例脱钩」：
            # 计划任务 Status=Ready（无运行实例），而目标进程是它早先 spawn 出来的孤儿，
            # schtasks /End 会返回成功但什么都不结束。此时只能直接清退端口属主进程。
            res.add("→ 进入兜底清理：直接结束正在监听该端口的进程（带安全校验）")
            if _kill_port_owner(rec, res, why="停止命令未释放端口"):
                if wait_port(port, False, max(6.0, min(wait_s, 12.0))):
                    res.ok = True
                    res.message = (f"已停止，端口 {port} 已释放"
                                   "（停止命令未命中目标，由兜底清理完成）")
                    res.add(f"验证：端口 {port} 已不再监听")
                    return res
                res.add(f"兜底清理后端口 {port} 仍在监听")

            res.error = (f"停止命令已执行，但端口 {port} 仍被占用"
                         + (f"（属主 {owner}）" if owner else "") + "。\n"
                         "已尝试直接清退端口属主进程，但未通过安全校验或没有权限。\n"
                         "可能原因：进程类型不在允许清退范围 / 它同时服务其它端口 / 需要管理员权限。")
    else:
        res.ok = True
        res.message = "停止命令已执行（未配置端口，无法验证）"
    return res


def _stop_by_pid(rec: dict, res: OpResult) -> None:
    port = int(rec.get("port") or 0)
    pids = port_pids(port)
    if not pids:
        res.add(f"端口 {port} 上没有找到监听进程")
        return
    pid = pids[0]
    try:
        p = psutil.Process(pid)
        pname = p.name()
    except Exception as e:
        raise SafetyError(f"无法读取进程 {pid}：{e}")

    low = pname.lower()
    if low in PROTECTED_NAMES or pid <= 4 or pid == os.getpid():
        raise SafetyError(
            f"拒绝结束进程：{pname}（PID {pid}）属于系统关键进程或本程序自身。\n"
            "如果它是 Windows 服务的一部分，请把停止方式改成「停止 Windows 服务」并填写服务名。"
        )
    if low == "pythonw.exe" or low.endswith(".exe"):
        pass  # 普通应用进程允许

    res.add(f"目标进程：{pname}（PID {pid}）")
    try:
        p.terminate()
        gone, alive = psutil.wait_procs([p], timeout=6)
        if alive:
            res.add("进程未响应正常结束，强制结束")
            for q in alive:
                try:
                    q.kill()
                except Exception:
                    pass
            psutil.wait_procs(alive, timeout=4)
    except psutil.AccessDenied:
        rc, out = _run(["taskkill", "/PID", str(pid), "/T", "/F"])
        res.add(f"taskkill → 退出码 {rc} {out.splitlines()[0] if out else ''}")
        if rc != 0:
            raise SafetyError(
                f"没有权限结束进程 {pid}（{pname}）。\n"
                "该进程可能由计划任务以更高权限启动。请改用「结束计划任务」方式，"
                "或以管理员身份运行本程序。"
            )
    except Exception as e:
        raise SafetyError(f"结束进程失败：{e}")
    store.applog(f"已结束进程 {pname}({pid})，服务={rec.get('name')}")


def _registered_ports(exclude_id: str = "") -> set[int]:
    """其它已登记服务占用的端口（用于防止兜底清退时误杀共用进程）。"""
    ports: set[int] = set()
    try:
        for s in store.load_registry():
            if exclude_id and s.get("id") == exclude_id:
                continue
            if s.get("enabled") is False:
                continue
            p = int(s.get("port") or 0)
            if p:
                ports.add(p)
    except Exception:
        pass
    return ports


def _proc_holding(p) -> set[int]:
    """该进程正在监听的端口集合。"""
    try:
        conns = p.net_connections(kind="tcp")
    except Exception:
        try:
            conns = p.connections(kind="tcp")
        except Exception:
            return set()
    held = set()
    for c in conns:
        try:
            if c.status == psutil.CONN_LISTEN and c.laddr:
                held.add(c.laddr.port)
        except Exception:
            pass
    return held


def _kill_port_owner(rec: dict, res: OpResult, why: str = "") -> bool:
    """兜底：结束「正在监听本服务已登记端口」的进程。

    只在计划任务/停止命令执行后端口仍被占用时调用 —— 典型场景是
    计划任务 Status=Ready（无运行实例），而目标进程是它早先 spawn 出来的孤儿。

    三重校验，任一不过就跳过（宁可报失败，也不误杀）：
      ① 不是系统关键进程，也不是本程序自身；
      ② 映像名在 KILLABLE_RUNTIMES 内，或与配置的程序名一致；
      ③ 它没有同时监听其它已登记服务的端口。
    """
    port = int(rec.get("port") or 0)
    if not port:
        return False
    pids = port_pids(port)
    if not pids:
        return True

    others = _registered_ports(rec.get("id") or "")
    start_exe = os.path.basename((rec.get("start_exe") or "").strip()).lower()
    acted = False

    for pid in pids:
        try:
            p = psutil.Process(pid)
            pname = p.name()
        except Exception as e:
            res.add(f"跳过 PID {pid}：读不到进程信息（{e}）")
            continue

        low = pname.lower()
        if pid <= 4 or pid == os.getpid() or low in PROTECTED_NAMES or low in PROTECTED_EXES:
            res.add(f"拒绝结束 {pname}（PID {pid}）：属于系统关键进程")
            continue

        allowed = low in KILLABLE_RUNTIMES or (start_exe and low == start_exe)
        if not allowed:
            res.add(f"拒绝结束 {pname}（PID {pid}）：进程类型不在允许清退范围"
                    "（应为 python/node/java 等服务运行时，或与配置的程序一致）")
            continue

        clash = (_proc_holding(p) & others) - {port}
        if clash:
            res.add(f"拒绝结束 {pname}（PID {pid}）：它同时监听其它已登记服务的端口 {sorted(clash)}")
            continue

        killed_ok = False
        try:
            p.terminate()
            _, alive = psutil.wait_procs([p], timeout=8)
            if alive:
                res.add(f"{pname}（PID {pid}）未响应正常结束，改为强制结束")
                for q in alive:
                    try:
                        q.kill()
                    except Exception:
                        pass
                psutil.wait_procs(alive, timeout=5)
            killed_ok = not psutil.pid_exists(pid)
        except psutil.AccessDenied:
            rc, _out = _run(["taskkill", "/PID", str(pid), "/T", "/F"])
            res.add(f"taskkill /PID {pid} /T /F → 退出码 {rc}")
            killed_ok = not psutil.pid_exists(pid)
            if not killed_ok:
                res.add(f"没有权限结束 {pname}（PID {pid}）：该进程可能由更高权限启动，"
                        "请以管理员身份运行本程序")
                continue
        except Exception as e:
            res.add(f"结束 {pname}（PID {pid}）失败：{e}")
            continue

        if not killed_ok:
            res.add(f"{pname}（PID {pid}）仍存在，清理未完成")
            continue

        acted = True
        res.add(f"已结束 {pname}（PID {pid}）" + (f"：{why}" if why else ""))
        store.applog(f"兜底结束进程 {pname}({pid})，服务={rec.get('name')}，原因={why or '端口仍占用'}")

    if not port_pids(port):
        if not acted:
            res.add(f"端口 {port} 已释放 —— 停止命令生效较慢，无需强行结束进程")
        return True
    return False


def _stop_command(rec: dict, res: OpResult) -> None:
    exe = (rec.get("stop_exe") or "").strip()
    if not exe:
        raise SafetyError("停止方式为「执行停止命令」，但没有填写程序路径")
    args = split_args(rec.get("stop_args") or "")
    cwd = (rec.get("stop_cwd") or "").strip() or None
    if exe.lower().endswith((".bat", ".cmd")):
        cmd = [os.environ.get("COMSPEC", "cmd.exe"), "/c", exe] + args
    else:
        cmd = [exe] + args
    rc, out = _run(cmd, timeout=45, cwd=cwd)
    res.add(f"执行：{' '.join(cmd)} → 退出码 {rc}")
    if out:
        res.add(out.splitlines()[0][:200])
    if rc != 0:
        raise SafetyError(f"停止命令返回失败（退出码 {rc}）")


def _task_state(task: str) -> tuple[str, str]:
    """读计划任务的真实状态：返回 (Status, LastResult)。

    Status 为「就绪/正在运行/已禁用」或 Ready/Running/Disabled。
    注意：Ready（就绪）时 schtasks /End 会「返回成功但什么都不结束」，
    因为任务根本没有运行实例 —— 它的子进程早已脱钩成孤儿。

    字段名必须中英文兼容：同一个 schtasks 在 python 子进程里输出中文
    （「模式: 就绪」），在 PowerShell 里可能是英文（Status: Ready）。
    用精确字段名匹配，不能用「包含状态二字」——否则会撞上「计划任务状态: 已启用」。
    """
    rc, out = _run(["schtasks", "/Query", "/TN", task, "/FO", "LIST", "/V"], timeout=25)
    if rc != 0:
        return "", ""
    re_status = re.compile(r"^\s*(?:模式|Status)\s*[:：]\s*(.+)$", re.I)
    re_last = re.compile(r"^\s*(?:上次结果|Last Result)\s*[:：]\s*(.+)$", re.I)
    status = last = ""
    for line in out.splitlines():
        m = re_status.match(line)
        if m and not status:
            status = m.group(1).strip()
            continue
        m = re_last.match(line)
        if m and not last:
            last = m.group(1).strip()
    return status, last


def _stop_task(rec: dict, res: OpResult) -> None:
    task = (rec.get("task_name") or "").strip()
    if not task:
        raise SafetyError("停止方式为「结束计划任务」，但没有填写计划任务名称")

    status, last = _task_state(task)
    if status:
        extra = f"（上次结果 {last}）" if last else ""
        res.add(f"任务当前状态：{status}{extra}")

    rc, out = _run(["schtasks", "/End", "/TN", task], timeout=40)
    res.add(f"schtasks /End /TN \"{task}\" → 退出码 {rc}")
    if out:
        res.add(out.splitlines()[0])
    if rc != 0:
        raise SafetyError(f"结束计划任务失败（退出码 {rc}）：{out}")

    idle_words = ("ready", "就绪", "disabled", "已禁用", "never", "从未运行")
    if status and any(w in status.strip().lower() for w in idle_words):
        res.add("说明：该任务当前没有运行实例，schtasks /End 不会结束任何进程")
        res.add("（目标进程多半是任务早先拉起后遗留的孤儿进程，将由端口属主兜底清理）")


def _stop_winsvc(rec: dict, res: OpResult) -> None:
    svc = (rec.get("service_name") or "").strip()
    if not svc:
        raise SafetyError("停止方式为「停止 Windows 服务」，但没有填写服务名")
    rc, out = _run(["sc", "stop", svc], timeout=40)
    res.add(f"sc stop {svc} → 退出码 {rc}")
    if out:
        res.add(" | ".join(out.splitlines()[:4]))
    if rc != 0:
        raise SafetyError(f"停止 Windows 服务失败（退出码 {rc}）。{out}")


# ---------------------------------------------------------------- 重启
def restart_service(rec: dict, settings: dict | None = None) -> OpResult:
    settings = settings or store.load_settings()
    name = rec.get("name") or f"端口 {rec.get('port')}"
    res = OpResult(ok=False, action="重启", service=name)
    port = int(rec.get("port") or 0)

    was_running = bool(port and (port_pids(port) or scanner.tcp_check("127.0.0.1", port, 0.4)))
    res.add(f"第 1 步：确认目标 —— {name}，端口 {port}，当前{'在运行' if was_running else '未运行'}")

    if was_running:
        if (rec.get("stop_mode") or "none") == "none":
            res.error = ("该服务正在运行，但没有配置停止方式，无法重启。\n"
                         "请先在「编辑服务配置」里补充停止方式。")
            return res
        stop_res = stop_service(rec, settings)
        res.steps.extend(["第 2 步：" + s for s in stop_res.steps])
        if not stop_res.ok:
            res.error = "停止阶段失败，已中止重启。\n" + (stop_res.error or stop_res.message)
            return res
        res.add("第 2 步：已停止，端口已释放")
    else:
        res.add("第 2 步：当前未运行，跳过停止")

    start_res = start_service(rec, settings)
    res.steps.extend(["第 3 步：" + s for s in start_res.steps])
    if not start_res.ok:
        res.error = "启动阶段失败。\n" + (start_res.error or start_res.message)
        return res

    res.ok = True
    res.message = f"重启完成，端口 {port} 已恢复监听"
    if port:
        h = _verify_health(rec, settings)
        if h and h.get("ok"):
            res.message += "，健康检查通过"
        elif h:
            res.ok = False
            res.message += "，但健康检查失败"
            res.error = str(h.get("error") or h.get("status"))
    return res


# ---------------------------------------------------------------- 诊断
def _verify_health(rec: dict, settings: dict) -> dict | None:
    url = (rec.get("health_url") or "").strip()
    if not url:
        return None
    return scanner.http_probe(url, float(settings.get("http_timeout") or 2.0))


def _log_tail(rec: dict, lines: int = 30) -> str:
    p = (rec.get("log_path") or "").strip()
    if not p:
        return ""
    try:
        return store.read_text_tail(p, max_lines=lines)
    except Exception as e:
        return f"（读取日志失败：{e}）"


@dataclass
class Diagnosis:
    level: str = "info"                # ok | warn | error
    headline: str = ""
    findings: list[str] = field(default_factory=list)
    causes: list[str] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)
    log_tail: str = ""
    port_owner: str = ""
    can_retry: bool = False


ERROR_HINTS = [
    (r"address already in use|10048|端口.*占用|bind.*fail", "端口被其他程序占用"),
    (r"modulenotfounderror|no module named|importerror", "缺少 Python 依赖模块"),
    (r"permission denied|access is denied|拒绝访问|权限", "权限不足"),
    (r"filenotfounderror|no such file|cannot find", "找不到文件或路径"),
    (r"connection refused|10061", "目标端口拒绝连接（服务没在监听）"),
    (r"timeout|timed out|超时", "请求超时"),
    (r"traceback \(most recent call last\)", "程序抛出异常（见日志堆栈）"),
    (r"error|exception|失败|错误", "日志中出现错误关键字"),
]


def diagnose(rec: dict, settings: dict | None = None) -> Diagnosis:
    settings = settings or store.load_settings()
    port = int(rec.get("port") or 0)
    d = Diagnosis()
    name = rec.get("name") or f"端口 {port}"

    pids = port_pids(port) if port else []
    listening = bool(pids) or (bool(port) and scanner.tcp_check("127.0.0.1", port, 0.4))
    managed = (rec.get("start_mode") != "none") or (rec.get("stop_mode") != "none")

    if listening:
        pid = pids[0] if pids else None
        owner_desc = "未知"
        if pid:
            try:
                p = psutil.Process(pid)
                owner_desc = f"{p.name()}（PID {pid}）"
            except Exception:
                owner_desc = f"PID {pid}（信息不可读）"
        d.port_owner = owner_desc
        health = _verify_health(rec, settings)
        if health is None:
            d.level = "ok"
            d.headline = f"{name} 端口 {port} 正在监听，未配置健康检查"
            d.findings.append(f"端口 {port} 由 {owner_desc} 监听")
            d.findings.append("未配置健康检查地址，只能确认端口开了，不能确认服务本身可用")
            d.actions.append("建议在「编辑服务配置」中填写健康检查 URL（例如 http://127.0.0.1:%d/）" % port)
        elif health.get("ok"):
            d.level = "ok"
            d.headline = f"{name} 一切正常"
            d.findings.append(f"端口 {port} 监听中，属主进程 {owner_desc}")
            d.findings.append(f"健康检查通过：HTTP {health.get('status')}，耗时 {health.get('elapsed')}s")
        else:
            d.level = "error"
            d.headline = f"{name} 端口在监听，但健康检查失败"
            d.findings.append(f"端口 {port} 监听中，属主进程 {owner_desc}")
            d.findings.append(f"健康检查失败：{health.get('error') or ('HTTP ' + str(health.get('status')))}")
            d.causes += [
                "进程活着但内部逻辑卡住 / 加载中 / 依赖的下游服务（数据库、模型）不可用",
                "健康检查地址填错，或者该路径需要登录",
                "服务刚重启，还没初始化完成",
            ]
            d.actions.append("稍等 10~30 秒再刷新一次（可能只是启动慢）")
            if managed:
                d.actions.append("确认无误后可以「重启」该服务")
            d.can_retry = managed
    else:
        d.level = "warn"
        d.headline = f"{name} 端口 {port} 没有在监听"
        if not managed:
            d.causes.append("该服务没有配置启动方式，程序无法替它启动")
            d.actions.append("点「编辑服务配置」补充程序路径或计划任务名")
        else:
            mode = rec.get("start_mode")
            d.causes.append("服务进程已退出或从未启动")
            if mode == "command":
                exe = (rec.get("start_exe") or "").strip()
                if exe and not Path(exe).exists() and not shutil.which(exe):
                    d.causes.append(f"配置的程序路径不存在：{exe}")
                cwd = (rec.get("start_cwd") or "").strip()
                if cwd and not Path(cwd).is_dir():
                    d.causes.append(f"配置的工作目录不存在：{cwd}")
            elif mode == "scheduled_task":
                d.causes.append("计划任务可能被禁用或执行失败")
            elif mode == "windows_service":
                d.causes.append("Windows 服务可能已停止或被禁用")
            d.actions.append("点「启动」尝试拉起，随后看下面的日志")
            d.can_retry = True
        # 端口是否被别人占用
        if pids:
            d.findings.append(f"端口被 PID {pids[0]} 占用")

    d.log_tail = _log_tail(rec, 40)
    if d.log_tail:
        low = d.log_tail.lower()
        hits = []
        for pat, hint in ERROR_HINTS:
            import re as _re
            if _re.search(pat, low) and hint not in hits:
                hits.append(hint)
        for h in hits[:4]:
            line = f"日志线索：{h}"
            if line not in d.findings:
                d.findings.append(line)
    else:
        if (rec.get("log_path") or "").strip():
            d.findings.append("配置了日志路径，但当前读不到内容")
        else:
            d.findings.append("该服务未配置日志路径，无法提供日志线索")
    return d


def process_rows(pid: int | None) -> list[tuple[str, str]]:
    """进程信息（用于「查看进程信息」对话框）。"""
    if not pid:
        return [("状态", "该端口没有可确定的属主进程")]
    try:
        p = psutil.Process(pid)
    except psutil.NoSuchProcess:
        return [("状态", f"进程 {pid} 已不存在")]
    except psutil.AccessDenied:
        return [("状态", f"进程 {pid} 存在，但信息被系统拒绝读取（需要更高权限）")]
    rows = [("PID", str(pid))]
    for label, fn in (
        ("进程名", lambda: p.name()),
        ("可执行文件", lambda: p.exe()),
        ("启动命令", lambda: " ".join(p.cmdline())),
        ("工作目录", lambda: p.cwd()),
        ("所属用户", lambda: p.username()),
        ("启动时间", lambda: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(p.create_time()))),
        ("占用内存", lambda: f"{p.memory_info().rss / 1048576:.1f} MB"),
        ("线程数", lambda: str(p.num_threads())),
        ("父进程", lambda: f"{p.parent().name()}（PID {p.parent().pid}）" if p.parent() else "无"),
    ):
        try:
            rows.append((label, str(fn())))
        except psutil.AccessDenied:
            rows.append((label, "（权限不足，无法读取）"))
        except Exception as e:
            rows.append((label, f"（读取失败：{type(e).__name__}）"))
    # 该进程监听了哪些端口
    try:
        ports = sorted({c.laddr.port for c in p.net_connections(kind="tcp")
                        if c.status == psutil.CONN_LISTEN and c.laddr})
        rows.append(("监听端口", ", ".join(str(x) for x in ports) or "无"))
    except Exception:
        rows.append(("监听端口", "（无法读取）"))
    try:
        rows.append(("是否 Windows 服务", _svc_of_pid(pid) or "否"))
    except Exception:
        pass
    return rows


def _svc_of_pid(pid: int) -> str:
    try:
        for s in psutil.win_service_iter():
            try:
                if int(s.as_dict().get("pid") or 0) == pid:
                    d = s.as_dict()
                    return f"{d.get('display_name')}（服务名 {d.get('name')}）"
            except Exception:
                continue
    except Exception:
        pass
    return ""
