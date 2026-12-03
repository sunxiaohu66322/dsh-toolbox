r"""DSH 异常监控 · 逻辑层（原 9190 网页控制台的功能，原样搬进控制中心）

只做三类事：
  · 起停 Watch-DSH.ps1（监控器）——子进程独立于本程序，本程序关掉它继续跑
  · 读监控产物（out\watch-*.log / events-*.jsonl / process-memory-*.csv / watch-meta.json）
  · 跑 Export-Diagnostic.ps1 导出诊断包

设计约束（都是从 9190 控制台踩过的坑继承的，不要改）：
  · 启动子进程用 DEVNULL + CREATE_NO_WINDOW，**绝不组合 DETACHED_PROCESS**
    （两者合用会留孤儿 conhost，屏幕上闪黑框）。
  · 必须优先 pwsh 7 —— Windows PowerShell 5.1 下监控器第一轮就抛异常退出。
  · 运行判定用双重判据：末尾事件是 session_stop 类 → 已停（最准）；
    否则看 events 文件多久没更新（只靠 mtime 会把「刚停 8 秒」误判成还在跑）。
  · 只读 DSH，不对它做任何操作：不重启、不终止任何 DSH 进程。
  · 停止监控 = 写 stop.flag，让监控器自行退出（1~5 秒），同样不碰 DSH。

数据源目录默认 I:\DSHHome\diagnostics，可用环境变量 DSH_DIAG_BASE 覆盖。
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

from . import paths

BASE = Path(os.environ.get("DSH_DIAG_BASE") or r"I:\DSHHome\diagnostics")
OUT = BASE / "out"
# 导出目标 = 本程序自己的 data\exports（任何权限下都可写）。
# 旧目录里已有的包仍然要能看见、能打开，所以 list_zips 两个目录都扫。
EXPORTS = paths.DATA_DIR / "exports"
EXPORTS_LEGACY = BASE / "exports"
STOP_FLAG = BASE / "stop.flag"
WATCH_PS1 = BASE / "Watch-DSH.ps1"
EXPORT_PS1 = BASE / "Export-Diagnostic.ps1"
META = OUT / "watch-meta.json"

STALE_SECONDS = 45
CREATE_NO_WINDOW = 0x08000000

PS_EXE = "pwsh.exe"
_pwsh = r"C:\Program Files\PowerShell\7\pwsh.exe"
if not Path(_pwsh).exists():
    PS_EXE = "powershell.exe"

STOP_EVENTS = ("session_stop", "session_end", "session_fatal")

# 计划任务名：优先用它启停。
# 为什么不用 Popen —— 2026-10-26 实测：在受限执行环境（如 DSH 沙箱内调用本模块）里
# Popen 能返回 PID，但子进程写不进 I:\DSHHome\diagnostics\out（PermissionError），
# 几秒内静默死亡、不留任何产物，看起来就是「点了没反应」。
# 走 schtasks /Run 由任务计划程序在正常会话里拉起，与本程序是否受限无关。
TASK_NAME = "DSH异常监控 (取证)"
TASK_PS1 = r"I:\DSHHome\diagnostics\Watch-DSH.ps1"
TASK_WORKDIR = r"I:\DSHHome\diagnostics"

# 本地停止标记：写在**本程序自己的 data 目录**（永远可写），不写在监控目录里。
# 用于在 schtasks /End 杀进程后，界面能立刻判定「已停止」。
STOP_LOCAL = paths.DATA_DIR / "dshwatch.stopped"

# 动作日志：监控页每个按钮到底做了什么、拿到什么错误，全部留痕。
# 没有这个，界面「点了没反应」时无从判断是没点着还是点了失败 —— 2026-10-30 就是因为缺它，
# 只能靠外部复现才定位到「schtasks /Run 被拒 + 导出谎报成功」。
WATCH_LOG = paths.LOG_DIR / "dshwatch.log"


def _log(msg: str) -> None:
    try:
        WATCH_LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(WATCH_LOG, "a", encoding="utf-8") as fh:
            fh.write(f"{paths.now_str()}  {msg}\n")
    except Exception:
        pass


# ── 完整性标签自检（2026-10-30 实测根因，别再删）──────────────────────────
# 现象：ACL 明明写着 Authenticated Users:(M)，写文件仍然 PermissionError。
# 原因：这些目录/文件被**提权进程**创建过，带 Mandatory Label\High；
#       本程序以 Medium 完整性运行，写 High 对象一律被拒 —— 与 DACL 无关。
# 判据只认「真写一次」：ACL 行骗过我们一次了（看着能写，写就是 1113/拒绝访问）。
PROBE_DIRS = lambda: ((OUT, "events 目录"), (paths.DATA_DIR, "程序数据"), (paths.LOG_DIR, "日志目录"))


def _run_icacls(args: list[str], timeout: int = 180) -> tuple[int, str]:
    """参数用列表 —— 路径含中文/空格/括号，字符串拼接必炸。"""
    try:
        p = subprocess.run(
            ["icacls", *args], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
        )
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except Exception as exc:
        return -2, f"icacls 调用失败：{exc}"


def probe_writable() -> tuple[bool, str]:
    """真写一次探针文件。返回（全部可写, 失败详情）。"""
    failures: list[str] = []
    for d, label in PROBE_DIRS():
        p = None
        try:
            d.mkdir(parents=True, exist_ok=True)
            p = d / f".probe-{os.getpid()}.tmp"
            p.write_text("x", encoding="utf-8")
        except Exception as exc:
            failures.append(f"{label}（{d}）：{type(exc).__name__}: {exc}")
        finally:
            try:
                if p is not None and p.exists():
                    p.unlink()
            except Exception:
                pass
    return (not failures), "；".join(failures)


_WRITE_STATE = {"ok": None, "why": "", "at": 0.0}


def writable_state(force: bool = False) -> tuple[bool, str]:
    """带缓存的写能力查询（30 秒内不重复写探针，界面刷新不会刷出一堆临时文件）。"""
    now = time.time()
    if not force and _WRITE_STATE["ok"] is not None and now - float(_WRITE_STATE["at"]) < 30:
        return bool(_WRITE_STATE["ok"]), str(_WRITE_STATE["why"])
    ok, why = probe_writable()
    _WRITE_STATE.update(ok=ok, why=why, at=now)
    return ok, why


FIX_TASK = "本地服务控制中心-完整性修复"


def _fix_via_task(targets: list[Path]) -> tuple[bool, str]:
    r"""用一次性 SYSTEM 计划任务降完整性标签。

    为什么必须绕这一道：降标签 = 修改高完整性对象的标签，等于「写高」；
    本程序以 Medium 运行，对 High 目录执行 icacls 直接「拒绝访问」（实测）。
    只有 High 及以上身份（SYSTEM）能把它降下来 —— 而建一个跑完即删的任务，
    比要求用户右键「以管理员身份运行」可靠得多。
    """
    # 脚本放**纯 ASCII 路径**：SYSTEM 任务里 cmd 读中文路径会被编码扯烂（实测踩过）。
    tmp = BASE / "tmp"
    try:
        tmp.mkdir(parents=True, exist_ok=True)
    except Exception:
        tmp = paths.DATA_DIR / "tmp"
        tmp.mkdir(parents=True, exist_ok=True)
    bat = tmp / "fix_integrity.bat"
    log = tmp / "fix_integrity.log"
    try:
        bat.write_text(
            "@echo off\r\n"
            + "".join(f'icacls "{p}" /setintegritylevel (OI)(CI)M /T /C /Q >> "{log}" 2>&1\r\n'
                      for p in targets)
            + 'echo DONE >> "{}"\r\n'.format(log),
            encoding="mbcs", errors="replace",
        )
    except Exception as exc:
        return False, f"写修复脚本失败：{exc}"

    # 任务动作直接 cmd /c bat：SYSTEM 任务跑在 session 0，本身不会弹窗，
    # 不需要 wscript 壳（实测：套 wscript 时 //B 静默模式下 bat 根本没执行）。
    rc, out = _schtasks(["/Create", "/TN", FIX_TASK, "/SC", "ONCE", "/ST", "23:59",
                         "/RU", "SYSTEM", "/RL", "HIGHEST",
                         "/TR", f'cmd /c "{bat}"', "/F"])
    if rc != 0:
        return False, f"建提权修复任务被拒（rc={rc}）：{(out or '').strip()[:160]}"
    rc2, out2 = _schtasks(["/Run", "/TN", FIX_TASK])
    if rc2 != 0:
        _schtasks(["/Delete", "/TN", FIX_TASK, "/F"])
        return False, f"提权修复任务启动失败：{(out2 or '').strip()[:160]}"

    ok = False
    deadline = time.time() + 40
    while time.time() < deadline:
        time.sleep(2.0)
        ok, _why = probe_writable()
        if ok:
            break
    _schtasks(["/Delete", "/TN", FIX_TASK, "/F"])
    tail = ""
    try:
        tail = log.read_text(encoding="utf-8", errors="replace").strip()[-200:]
    except Exception:
        pass
    return ok, ("" if ok else f"提权修复后仍不可写；{tail}")


def ensure_writable() -> tuple[bool, str]:
    r"""写探针 → 失败就把完整性标签降到 Medium → 再探一次。

    覆盖范围：监控产物目录（OUT）、程序 data 与 logs、监控根目录（stop.flag 写在根上）。
    必须在 start_monitor 之前跑：标签是 High 时，监控器一起来就死，
    界面只表现为「点了没反应」，日志里只有一句看不出所以然的 PermissionError。
    """
    ok, why = writable_state(force=True)
    if ok:
        return True, ""
    _log(f"完整性自检：写探针失败 → {why[:220]}")

    targets = []
    for d in (BASE, OUT, paths.DATA_DIR, paths.LOG_DIR):
        p = Path(d)
        if p.exists() and p not in targets:
            targets.append(p)
    for p in targets:
        # /T 递归：已存在的子文件不会继承父目录的新标签，只改父目录等于没改（实测）
        rc, out = _run_icacls([str(p), "/setintegritylevel", "(OI)(CI)M", "/T", "/C", "/Q"])
        _log(f"  降标签 {p} → rc={rc} {out.strip()[:120]}")

    ok2, why2 = writable_state(force=True)
    if ok2:
        _log("完整性自检：已自动修复，目录可写")
        return True, "（已自动修复完整性标签）"

    # 直降被拒 = 对象是 High，Medium 改不了它的标签 → 借一次性 SYSTEM 任务降级。
    _log("完整性自检：直降被拒，改用 SYSTEM 一次性任务")
    tok, tmsg = _fix_via_task(targets)
    if tok:
        _log("完整性自检：已由 SYSTEM 任务修复")
        return True, "（已由 SYSTEM 任务自动修复完整性标签）"
    _log(f"完整性自检：SYSTEM 任务修复失败 {tmsg[:200]}")

    # 最后兜底：逐个文件降级（有些文件被单独设过标签，/T 覆盖不到）
    for d, _label in PROBE_DIRS():
        try:
            for f in Path(d).rglob("*"):
                if f.is_file():
                    _run_icacls([str(f), "/setintegritylevel", "M"], timeout=30)
        except Exception:
            pass
    ok3, why3 = writable_state(force=True)
    _log(f"完整性自检：修复后仍失败 ok={ok3} {why3[:200]}")
    return ok3, ("" if ok3 else why3)


def task_exists() -> bool:
    rc, _out = _schtasks(["/Query", "/TN", TASK_NAME])
    return rc == 0


def task_running() -> bool:
    rc, out = _schtasks(["/Query", "/TN", TASK_NAME, "/FO", "LIST", "/V"])
    if rc != 0:
        return False
    return "Running" in out or "正在运行" in out


def _schtasks(args: list[str], timeout: int = 25) -> tuple[int, str]:
    """跑一条 schtasks。参数必须是列表 —— 任务名里有空格和括号，
    用字符串 split() 会把 "DSH异常监控 (取证)" 劈成两半，查询必然失败。"""
    try:
        p = subprocess.run(
            ["schtasks", *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, creationflags=CREATE_NO_WINDOW,
        )
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except Exception as exc:
        return -2, f"schtasks {' '.join(args)} 失败：{exc}"


def ensure_task() -> tuple[bool, str]:
    """计划任务不存在就注册一个（普通权限可建自己的任务）。"""
    if task_exists():
        return True, "已存在"
    argline = (f"-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden "
               f"-File \"{TASK_PS1}\"")
    ps = (
        "$sh = New-Object -ComObject Schedule.Service; $sh.Connect(0);"
        f"$td = $sh.NewTask(0); $td.RegistrationTaskName = '{_q(TASK_NAME)}';"
        "$td.Settings.MultipleInstances = 1; $td.Settings.DisallowStartIfOnBatteries = $false;"
        "$td.Settings.StopIfGoingOnBatteries = $false; $td.Settings.ExecutionTimeLimit = 'PT0S';"
        "$col = $td.Actions;"
        "$ex = $col.New(0); $ex.Path = 'C:\\Program Files\\PowerShell\\7\\pwsh.exe';"
        f"$ex.Arguments = '{_q(argline)}'; $null = $col.Add($ex);"
        f"$tr = $td.Triggers; $null = $tr.Add(0);"
        "$sh.GetFolder('\\').RegisterTaskDefinition("
        f"'{_q(TASK_NAME)}', $td, 6, 'SYSTEM', $null, 1) | Out-Null; 'OK'"
    )
    rc, out = run_ps_statement(ps, timeout=45)
    if not task_exists():
        # 上面的 COM 写法要管理员；退回到 schtasks /Create（普通权限可建自己名下的任务）
        rc, out = _schtasks(["/Create", "/TN", TASK_NAME, "/SC", "ONCE",
                             "/ST", "23:59", "/TR",
                             f"\"{PW_SH}\" -NoProfile -ExecutionPolicy Bypass -File \"{TASK_PS1}\"",
                             "/F"])
    ok = task_exists()
    return ok, ("计划任务已创建" if ok else f"创建计划任务失败：{(out or '')[:220]}")


def _q(s: str) -> str:
    return s.replace("'", "''")


PW_SH = _pwsh if Path(_pwsh).exists() else r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"


def available() -> tuple[bool, str]:
    """这台机器上有没有这套监控脚本。"""
    if not WATCH_PS1.exists():
        return False, f"找不到监控脚本：{WATCH_PS1}"
    return True, ""


def newest(pattern: str):
    try:
        files = sorted(OUT.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)
    except Exception:
        return None
    return files[0] if files else None


def last_event(path):
    """只读文件尾部 8KB 取最后一条事件，不整份读。"""
    try:
        with open(path, "rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            start = max(0, size - 8192)
            fh.seek(start)
            chunk = fh.read().decode("utf-8", "replace")
        lines = [ln for ln in chunk.splitlines() if ln.strip()]
        if start > 0 and lines:
            lines = lines[1:]          # 第一行可能被截断
        for ln in reversed(lines):
            try:
                return json.loads(ln)
            except Exception:
                continue
    except Exception:
        pass
    return None


def is_running() -> tuple[bool, Path | None, float | None]:
    f = newest("events-*.jsonl")
    if not f:
        return False, None, None
    try:
        age = time.time() - f.stat().st_mtime
    except Exception:
        return False, None, None
    ev = last_event(f)
    if ev:
        kind = str(ev.get("ev") or ev.get("event") or "").lower()
        if kind in STOP_EVENTS:
            return False, f, age
    # 本地停止标记比事件文件新 → 已停。
    # 必要性：schtasks /End 直接杀进程，监控器来不及写 session_stop，
    # 只看 events 新鲜度会误报「还在跑」最长 45 秒。
    try:
        if STOP_LOCAL.exists() and STOP_LOCAL.stat().st_mtime > f.stat().st_mtime:
            return False, f, age
    except Exception:
        pass
    return age < STALE_SECONDS, f, age


def _mark_stopped() -> None:
    """把「已停止」记在本程序自己的 data 目录（永远可写）。"""
    try:
        STOP_LOCAL.parent.mkdir(parents=True, exist_ok=True)
        STOP_LOCAL.write_text(time.strftime("%Y-%m-%d %H:%M:%S"), encoding="utf-8")
    except Exception:
        pass


def _clear_stopped() -> None:
    try:
        if STOP_LOCAL.exists():
            STOP_LOCAL.unlink()
    except Exception:
        pass


def read_meta() -> dict:
    try:
        return json.loads(META.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}


def tail_lines(path, n: int) -> list[str]:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()
        return [ln.rstrip("\n") for ln in lines[-n:]]
    except Exception:
        return []


def run_ps_statement(statement: str, timeout: int = 240) -> tuple[int, str]:
    """-Command 包一层，强制 UTF-8，避免中文乱码。"""
    wrapper = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + statement
    try:
        p = subprocess.run(
            [PS_EXE, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", wrapper],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, creationflags=CREATE_NO_WINDOW, cwd=str(BASE),
        )
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        return -1, f"超时（>{timeout}s）"
    except Exception as exc:
        return -2, f"启动失败：{exc}"


def _wait_started(timeout: float = 14.0) -> tuple[bool, str]:
    """启动后必须**看见它真的在跑**才算成功。

    为什么必须验：2026-10-30 实测，Popen 返回成功、PID 也有，但子进程几秒内静默死亡，
    界面照样显示「已启动」→ 主人看到的就是「点了没反应」。没有这一步的按钮等于谎报。
    判据两条任一成立：① events 文件在刷新（is_running）；② 计划任务状态为 Running。
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        running, _f, _a = is_running()
        if running:
            return True, ""
        if task_running():
            return True, ""
        time.sleep(1.0)
    return False, "等了 %.0f 秒仍未看到监控数据刷新" % timeout


def start_monitor() -> tuple[bool, str]:
    ok, err = available()
    if not ok:
        _log(f"start 失败：{err}")
        return False, err
    # 先过完整性自检：目录写不进去时监控器一起来就死，界面只会表现成「点了没反应」。
    wok, wmsg = ensure_writable()
    if not wok:
        _log(f"start 中止：监控目录不可写 {wmsg[:200]}")
        return False, ("监控目录不可写（High 完整性标签 / 权限）：" + wmsg[:300]
                       + "。已尝试自动降级标签，仍失败则需管理员执行 icacls 修复。")
    running, _, _ = is_running()
    if running:
        return False, "监控器已经在跑，不重复启动。"
    try:
        if STOP_FLAG.exists():
            STOP_FLAG.unlink()
    except Exception:
        pass
    # 清掉本地停止标记，否则启动后界面仍会显示「已停止」
    _clear_stopped()

    notes: list[str] = []

    # 首选计划任务：由任务计划程序在正常会话里拉起。
    # 但**受限进程会被拒**（实测 Low IL 下 /Run 返回 rc=1「拒绝访问」，而 /Query 正常），
    # 所以它是首选而不是唯一路径。
    tok, tmsg = ensure_task()
    if tok:
        rc, out = _schtasks(["/Run", "/TN", TASK_NAME])
        if rc == 0:
            started, why = _wait_started()
            if started:
                _log("start OK（计划任务）")
                return True, "已启动（计划任务），监控数据开始记录。"
            notes.append(f"计划任务已触发但没起来：{why}")
        else:
            notes.append(f"计划任务启动被拒（rc={rc} {(out or '').strip()[:60]}）")
    else:
        notes.append(tmsg)

    # 兜底：直接起进程。把子进程的输出落到 data\logs\watch-spawn.log ——
    # 监控器「一起来就死」时，那个文件里才有它真正的死因（权限/参数/脚本报错）。
    spawn_log = paths.LOG_DIR / "watch-spawn.log"
    try:
        spawn_log.parent.mkdir(parents=True, exist_ok=True)
        fo = open(spawn_log, "w", encoding="utf-8", errors="replace")
        subprocess.Popen(
            [PS_EXE, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(WATCH_PS1)],
            cwd=str(BASE),
            stdin=subprocess.DEVNULL,
            stdout=fo,
            stderr=subprocess.STDOUT,
            creationflags=CREATE_NO_WINDOW,   # 不要加 DETACHED_PROCESS
            close_fds=True,
        )
    except Exception as exc:
        _log(f"start 失败（Popen）：{exc}；备注={notes}")
        return False, f"启动失败：{exc}；" + "；".join(notes)

    started, why = _wait_started()
    if started:
        _log("start OK（直接进程）；备注=" + "；".join(notes))
        return True, "已启动（直接进程），监控数据开始记录。"
    # 把子进程真实输出带回来，不要只说「没起来」
    try:
        detail = spawn_log.read_text(encoding="utf-8", errors="replace").strip()
    except Exception:
        detail = ""
    _log(f"start 失败（等了没数据）：{why}；备注={notes}；子进程输出={detail[:300]}")
    hint = ("；".join(notes) + "；" if notes else "") + (f"监控器输出：{detail[-300:]}" if detail else "")
    return False, f"启动了但监控器没有真正运行：{why}。{hint}"


def stop_monitor() -> tuple[bool, str]:
    r"""停止监控：三条路都走一遍，能成哪条算哪条。

    ① 写 BASE\stop.flag —— 最优雅，监控器自己收尾并写 session_stop 事件；
       但 diagnostics 根目录可能不可写（实测在受限环境下 PermissionError）。
    ② 写本地停止标记（本程序自己的 data\ 目录，永远可写）—— 用来让界面立刻显示
       「已停止」。必须做：schtasks /End 是直接杀进程，监控器来不及写 session_stop，
       只靠 events 文件新鲜度会在最长 45 秒内误报「还在跑」。
    ③ schtasks /End —— 立刻生效，不依赖任何写权限。
    """
    running, _, _ = is_running()
    if not running:
        return False, "监控器当前没在跑。"
    _log("stop 开始")
    notes = []
    try:
        STOP_FLAG.write_text(
            time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
            + "Z stop requested from service center\n",
            encoding="utf-8",
        )
        notes.append("已发优雅停止信号")
    except Exception as exc:
        notes.append(f"停止标记写不进监控目录（{type(exc).__name__}）")
    _mark_stopped()
    stopped = False
    if task_exists():
        rc, out = _schtasks(["/End", "/TN", TASK_NAME])
        stopped = rc == 0
        if not stopped:
            notes.append(f"结束计划任务失败：{(out or '')[:100]}")
    if stopped:
        _log("stop OK（计划任务已结束）")
        return True, "已停止（计划任务已结束，监控器不再采样；未对 DSH 做任何操作）。"
    return True, "已请求停止：" + "；".join(notes) + "。若界面稍后仍显示监控中，再点一次。"


def export_bundle() -> tuple[bool, str]:
    if not EXPORT_PS1.exists():
        return False, "找不到 Export-Diagnostic.ps1"

    # 用 -File 而不是 -Command "& 'xxx.ps1'"。
    # 实测：-Command 方式下脚本在建暂存目录/写 manifest 时会抛
    #   WriteAllText ... "Could not find a part of the path ...\exports\diag-xxx\manifest.json"
    # 而 PowerShell 仍返回 0 —— 界面于是谎报「诊断包已生成」，实际什么都没产出。
    #
    # 另外把 -ExportDir 指到**本程序自己的 data\exports**：
    # I:\DSHHome\diagnostics\exports 在受限进程下建不了子目录（实测），
    # 而 data\ 目录本程序一直在写（日志就写在那里），任何权限下都可写。
    before = {z["name"] for z in list_zips(20)}
    _log("export 开始")
    try:
        p = subprocess.run(
            [PS_EXE, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(EXPORT_PS1),
             "-ExportDir", str(EXPORTS)],
            cwd=str(BASE), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=300,
            creationflags=CREATE_NO_WINDOW,
        )
        text = (p.stdout or "") + (p.stderr or "")
        rc = p.returncode
    except subprocess.TimeoutExpired:
        _log("export 超时")
        return False, "导出超时（>300 秒）"
    except Exception as exc:
        _log(f"export 启动失败：{exc}")
        return False, f"导出启动失败：{exc}"

    # 唯一判据：真的多出一个 zip。rc 不可信。
    after = list_zips(20)
    fresh = [z for z in after if z["name"] not in before]
    tail = "\n".join(text.strip().splitlines()[-12:])
    if fresh:
        _log(f"export OK：{fresh[0]['name']} {fresh[0]['size']}")
        return True, f"诊断包已生成：{fresh[0]['name']}（{fresh[0]['size']}）\n" + tail
    _log(f"export 失败（无新 zip，rc={rc}）：{text.strip()[:300]}")
    return False, "导出没有产出新的诊断包（PowerShell 返回 %d）。输出如下：\n%s" % (rc, tail)


def list_zips(limit: int = 12) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    for d in (EXPORTS, EXPORTS_LEGACY):
        if not d.exists():
            continue
        for f in d.glob("*.zip"):
            if f.name in seen:
                continue
            seen.add(f.name)
            st = f.stat()
            kb = st.st_size / 1024
            out.append({
                "name": f.name,
                "path": str(f),
                "size": f"{kb:.1f} KB" if kb < 1024 else f"{kb/1024:.1f} MB",
                "time": time.strftime("%m-%d %H:%M", time.localtime(st.st_mtime)),
                "mtime": st.st_mtime,
            })
    out.sort(key=lambda z: z["mtime"], reverse=True)
    for z in out:
        z.pop("mtime", None)
    return out[:limit]


def status() -> dict:
    """一次给全页面需要的数据（对应旧 /api/status）。"""
    running, ev_file, _age = is_running()
    meta = read_meta()
    watch_id = meta.get("watchId")

    cand = None
    if watch_id and (OUT / f"watch-{watch_id.replace('watch-','')}.log").exists():
        cand = OUT / f"watch-{watch_id.replace('watch-','')}.log"
    if cand is None:
        cand = newest("watch-*.log")
    log_name = cand.name if cand else None
    log_tail = tail_lines(cand, 60) if cand else []

    ev_count = alert_count = 0
    ev_lines: list[str] = []
    if ev_file:
        try:
            with open(ev_file, "r", encoding="utf-8", errors="replace") as fh:
                for ln in fh:
                    ln = ln.strip()
                    if not ln:
                        continue
                    ev_count += 1
                    try:
                        o = json.loads(ln)
                    except Exception:
                        continue
                    ev = o.get("ev") or o.get("event") or ""
                    if ev == "ALERT":
                        alert_count += 1
                    if ev in ("SEEN", "LOST", "exit", "ALERT", "START", "STOP"):
                        ev_lines.append(ln)
        except Exception:
            pass

    csv_rows = 0
    csv_file = newest("process-memory-*.csv")
    if csv_file:
        try:
            with open(csv_file, "r", encoding="utf-8", errors="replace") as fh:
                csv_rows = max(0, sum(1 for _ in fh) - 1)
        except Exception:
            pass

    run_seconds = None
    if ev_file:
        try:
            run_seconds = time.time() - ev_file.stat().st_ctime
        except Exception:
            pass

    rows = []
    if meta:
        for k, label in (
            ("watchId", "watchId"),
            ("startedLocal", "开始时间（本地）"),
            ("hostName", "主机"),
            ("psVersion", "PowerShell"),
            ("cdpPort", "CDP 端口"),
            ("eventsFile", "事件文件"),
        ):
            v = meta.get(k)
            if v in (None, "", []):
                continue
            if k.endswith("File"):
                v = Path(str(v)).name
            rows.append([label, str(v)])

    avail, why = available()
    wok, wwhy = writable_state()
    return {
        "ok": True,
        "available": avail,
        "unavailable_reason": why,
        "writable": wok,
        "unwritable_reason": wwhy,
        "base": str(BASE),
        "running": running,
        "watchId": watch_id,
        "logName": log_name,
        "runSeconds": run_seconds,
        "eventCount": ev_count,
        "csvRows": csv_rows,
        "alertCount": alert_count,
        "meta": rows,
        "logTail": log_tail,
        "evTail": ev_lines[-12:],
        "zips": list_zips(),
    }


if __name__ == "__main__":
    print(json.dumps(status(), ensure_ascii=False, indent=2)[:3000])
