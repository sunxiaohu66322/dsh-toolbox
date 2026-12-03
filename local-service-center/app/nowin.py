"""启动项 · 无窗治理。

一句话职责：把所有「会自己维持运行」的东西登记在一处，判定谁会闪黑框，
并在不改功能的前提下把它改成后台静默运行。

为什么需要这一层（血泪结论，实测得出）：
    计划任务的宿主是 svchost 里的 Task Scheduler，它自己没有控制台。
    它 spawn 任何「控制台子系统」程序（cmd / powershell / pwsh / python / node），
    Windows 都会新建一个可见的 conhost 窗口 —— 哪怕参数里写了
    -WindowStyle Hidden 也一样，那个参数只隐藏 PowerShell 自己的窗口，
    管不到「先建窗口再隐藏」这一步，所以你看到的仍是 0.1 秒的闪框。

    唯一可靠的做法：让 wscript.exe 去拉起子进程，
    WScript.Shell.Run(cmd, 0, False) 的第二个参数 0 = SW_HIDE，
    窗口在「创建那一刻」就是隐藏的，没有可见帧。

本模块只读枚举 + 受控改造，不主动杀进程、不停服务。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from . import paths

# ---------------------------------------------------------------- 常量

PS = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
WSCRIPT = r"C:\Windows\System32\wscript.exe"

#: 控制台子系统程序：计划任务直接拉起它们，必然新建可见 conhost
CONSOLE_EXES = {
    "cmd.exe", "powershell.exe", "pwsh.exe", "python.exe", "node.exe",
    "java.exe", "bash.exe", "sh.exe", "cscript.exe", "conhost.exe",
    "perl.exe", "php.exe", "ruby.exe", "wsl.exe", "ssh.exe", "scp.exe",
    "git.exe", "ffmpeg.exe", "nvidia-smi.exe", "tasklist.exe", "robocopy.exe",
}

#: 天然无窗的宿主
GUI_HOSTS = {"pythonw.exe", "wscript.exe", "javaw.exe", "mshta.exe"}

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

#: 无窗壳目录（本机既有约定）
SHELL_DIR = Path(r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\_无窗")
SHELL_VBS = SHELL_DIR / "_run_hidden.vbs"
PY_VBS = SHELL_DIR / "_跑python无窗.vbs"


# ---------------------------------------------------------------- 工具

#: 前置一段编码修正。不写这段，PowerShell 5 会按 GBK 输出，
#: 含中文的路径（例如 _无窗）传到 Python 就成了乱码，读文件必然失败。
_ENC = "[Console]::OutputEncoding=[Text.Encoding]::UTF8;$OutputEncoding=[Text.Encoding]::UTF8;"


def _run_ps(script: str, timeout: int = 40) -> tuple[int, str, str]:
    """跑一段 PowerShell，绝不弹窗。返回 (rc, stdout, stderr)。"""
    try:
        p = subprocess.run(
            [PS, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-Command", _ENC + script],
            capture_output=True, text=True, timeout=timeout,
            encoding="utf-8", errors="replace",
            creationflags=NO_WINDOW,
        )
        return p.returncode, p.stdout or "", p.stderr or ""
    except subprocess.TimeoutExpired:
        return -1, "", f"超时 {timeout}s"
    except Exception as exc:  # noqa: BLE001
        return -1, "", f"{type(exc).__name__}: {exc}"


def _basename(p: str) -> str:
    if not p:
        return ""
    return os.path.basename(p.replace("/", "\\"))


def _read_vbs_is_hidden(vbs_path: str) -> bool:
    """判断一个 .vbs 是不是 SW_HIDE 壳。

    坑：vbs 在本机有 UTF-16LE 和 UTF-8 两种写法。若按错误的编码解码，
    Python 往往不报错而是给出乱码，正则就白跑了 —— 所以这里对每种编码
    都试一遍，任意一种能判出来就算数。
    """
    try:
        raw = Path(vbs_path).read_bytes()
    except Exception:
        return False
    import re
    pats = (
        r"\.run\s*\(?[^,\r\n]*,\s*0\s*,",        # sh.Run cmd, 0, False / .Run(cmd, 0, ...)
        r"shellexecute\s*\([^)]*,\s*0\s*\)",      # ShellExecute(cmd, "", "", "open", 0)
    )
    for enc in ("utf-8-sig", "utf-16", "mbcs", "latin-1"):
        try:
            text = raw.decode(enc)
        except Exception:
            continue
        low = text.lower()
        if ".run" not in low and "shellexecute" not in low:
            continue
        for pat in pats:
            if re.search(pat, low):
                return True
    return False


# ---------------------------------------------------------------- 枚举

_PS_ENUM = r"""
$ErrorActionPreference='SilentlyContinue'
$out=@()
Get-ScheduledTask | ForEach-Object {
  $t=$_
  $i=Get-ScheduledTaskInfo -TaskPath $t.TaskPath -TaskName $t.TaskName
  $acts=@()
  foreach($a in $t.Actions){
    if($a.Execute){
      $acts += [pscustomobject]@{
        exe=$a.Execute; args=[string]$a.Arguments; cwd=[string]$a.WorkingDirectory
      }
    }
  }
  $trg=@($t.Triggers | ForEach-Object {
    $c=$_.CimClass.CimClassName -replace 'MSFT_Task',''
    $r=''; if($_.Repetition){$r=[string]$_.Repetition.Interval}
    [pscustomobject]@{kind=$c; every=$r}
  })
  $out += [pscustomobject]@{
    name=$t.TaskName; path=[string]$t.TaskPath; state=[string]$t.State
    logon=[string]$t.Principal.LogonType
    userId=[string]$t.Principal.UserId
    actions=$acts; triggers=$trg; enabled=$t.Settings.Enabled
    hidden=[bool]$t.Settings.Hidden
    lastRun=[string]$i.LastRunTime; lastResult=$i.LastTaskResult
    nextRun=[string]$i.NextRunTime
  }
}
$out | ConvertTo-Json -Depth 6 -Compress
"""


def list_scheduled_tasks() -> list[dict]:
    """枚举全部计划任务（含微软自带的，后面按路径过滤）。"""
    rc, out, err = _run_ps(_PS_ENUM, timeout=60)
    if rc != 0 or not out.strip():
        return []
    try:
        data = json.loads(out)
    except Exception:
        return []
    if isinstance(data, dict):
        data = [data]
    return data or []


def list_startup_entries() -> list[dict]:
    """注册表 Run/RunOnce + 启动文件夹。"""
    items: list[dict] = []
    script = r"""
$ErrorActionPreference='SilentlyContinue'
$keys=@(
 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run',
 'HKCU:\Software\Microsoft\Windows\CurrentVersion\RunOnce',
 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Run',
 'HKLM:\Software\Microsoft\Windows\CurrentVersion\RunOnce',
 'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run'
)
$out=@()
foreach($k in $keys){
  if(Test-Path $k){
    $p=Get-ItemProperty $k
    $p.PSObject.Properties | Where-Object {$_.Name -notlike 'PS*'} | ForEach-Object {
      $out += [pscustomobject]@{ key=$k; name=$_.Name; cmd=[string]$_.Value }
    }
  }
}
$out | ConvertTo-Json -Depth 4 -Compress
"""
    rc, out, _ = _run_ps(script, timeout=30)
    if rc == 0 and out.strip():
        try:
            data = json.loads(out)
            if isinstance(data, dict):
                data = [data]
            for d in data or []:
                cmd = d.get("cmd", "")
                items.append({
                    "kind": "registry",
                    "name": d.get("name", ""),
                    "path": d.get("key", ""),
                    "state": "Ready",
                    "logon": "Interactive",
                    "userId": "",
                    "actions": [{"exe": cmd, "args": "", "cwd": ""}],
                    "triggers": [{"kind": "LogonTrigger", "every": ""}],
                    "enabled": True,
                    "hidden": False,
                    "lastRun": "", "lastResult": "", "nextRun": "",
                })
        except Exception:
            pass

    folders = [
        Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs\Startup",
        Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / r"Microsoft\Windows\Start Menu\Programs\Startup",
    ]
    for folder in folders:
        if not folder or not folder.is_dir():
            continue
        try:
            for f in folder.iterdir():
                if f.is_file() and f.suffix.lower() in (".lnk", ".bat", ".cmd", ".vbs", ".exe", ".ps1"):
                    items.append({
                        "kind": "startup_folder",
                        "name": f.name,
                        "path": str(folder),
                        "state": "Ready",
                        "logon": "Interactive",
                        "userId": "",
                        "actions": [{"exe": str(f), "args": "", "cwd": str(folder)}],
                        "triggers": [{"kind": "LogonTrigger", "every": ""}],
                        "enabled": True,
                        "hidden": False,
                        "lastRun": "", "lastResult": "", "nextRun": "",
                    })
        except Exception:
            continue
    return items


# ---------------------------------------------------------------- 判定

def classify(item: dict) -> dict:
    """判定一项会不会闪黑框。

    返回 dict：risk / why / can_fix / expect_running
    risk 取值：
        safe_vbs      走 SW_HIDE 的 vbs 壳 —— 不弹
        safe_gui      宿主本身是 GUI 子系统（wscript/pythonw/javaw/mshta）—— 不弹
        safe_plain    非控制台程序（普通 exe 自带窗口或纯后台）—— 一般不弹
        risk_bare     直接拉起控制台程序 —— 必弹
        risk_script   直接指向 .cmd/.bat/.ps1 —— 必弹（要靠 cmd 解释，必然建窗口）
    """
    acts = item.get("actions") or []
    if not acts:
        return {"risk": "safe_plain", "why": "没有动作", "can_fix": False}

    verdicts = []
    for a in acts:
        exe = (a.get("exe") or "").strip().strip('"')
        args = a.get("args") or ""
        low_exe = _basename(exe).lower()
        low_args = args.lower()

        # ① vbs 壳
        vbs_path = None
        if low_exe == "wscript.exe" or low_exe == "cscript.exe":
            import re
            m = re.search(r'"([^"]+\.vbs)"|(\S+\.vbs)', args, re.I)
            if m:
                vbs_path = m.group(1) or m.group(2)
        if low_exe == "wscript.exe" and vbs_path:
            if _read_vbs_is_hidden(vbs_path):
                verdicts.append(("safe_vbs", f"wscript 壳已 SW_HIDE：{_basename(vbs_path)}", False))
                continue
            verdicts.append(("risk_bare", f"wscript 壳但未见 SW_HIDE：{_basename(vbs_path)}", True))
            continue
        if low_exe == "cscript.exe":
            verdicts.append(("risk_bare", "cscript 是控制台宿主，会建窗口", True))
            continue

        # ② 天然 GUI 宿主
        if low_exe in GUI_HOSTS:
            verdicts.append(("safe_gui", f"{low_exe} 无控制台", False))
            continue

        # ③ 直接指向脚本文件
        if low_exe.endswith((".cmd", ".bat", ".ps1", ".vbs")):
            verdicts.append(("risk_script", f"直接执行脚本 {_basename(exe)}，需经 cmd/解释器建窗口", True))
            continue

        # ④ 控制台程序直接裸跑
        if low_exe in CONSOLE_EXES:
            hidden_flag = ("-windowstyle hidden" in low_args) or ("-windowstylehidden" in low_args)
            if hidden_flag:
                verdicts.append(("risk_bare", "有 -WindowStyle Hidden 但仍是裸控制台 —— 该参数管不到 conhost，照样闪", True))
            else:
                verdicts.append(("risk_bare", f"{low_exe} 是控制台程序，直接拉起必建黑框", True))
            continue

        verdicts.append(("safe_plain", f"{low_exe or '未知'} 非控制台程序", False))

    # 取最严重的
    order = {"risk_bare": 0, "risk_script": 1, "safe_vbs": 2, "safe_gui": 3, "safe_plain": 4}
    verdicts.sort(key=lambda v: order.get(v[0], 9))
    worst = verdicts[0]
    return {
        "risk": worst[0],
        "why": worst[1],
        "can_fix": worst[2],
        "all": [{"risk": v[0], "why": v[1]} for v in verdicts],
    }


def annotate(items: list[dict]) -> list[dict]:
    """给每项打上判定结果与展示字段。"""
    out = []
    for it in items:
        v = classify(it)
        acts = it.get("actions") or [{}]
        a0 = acts[0]
        trig = it.get("triggers") or []
        every = ""
        for t in trig:
            if t.get("every"):
                every = t["every"]
                break
        kinds = ",".join(sorted({t.get("kind", "") for t in trig if t.get("kind")}))
        disabled = (str(it.get("state", "")).lower() == "disabled") or (it.get("enabled") is False)
        risk, why, can_fix = v["risk"], v["why"], v["can_fix"]
        if disabled:
            # 已禁用的东西不会自己跑，也就不会弹；但仍属于清单成员，原判定留在 why 里备查。
            risk, why, can_fix = "disabled", "已禁用（不会自动跑）｜原判定：" + v["why"], False
        it = dict(it)
        it.update({
            "risk": risk,
            "why": why,
            "can_fix": can_fix,
            "raw_risk": v["risk"],
            "disabled": disabled,
            "exe_display": _basename((a0.get("exe") or "").strip('"')) or (a0.get("exe") or ""),
            "args_display": (a0.get("args") or "")[:220],
            "every": every,
            "trigger_kinds": kinds,
            "is_ms": it.get("path", "").lower().startswith("\\microsoft\\"),
        })
        out.append(it)
    return out


def collect(include_ms: bool = False) -> list[dict]:
    """全量收集 + 判定。"""
    items = list_scheduled_tasks() + list_startup_entries()
    items = annotate(items)
    if not include_ms:
        items = [x for x in items if not x["is_ms"]]
    items.sort(key=lambda x: (
        0 if x["risk"].startswith("risk") else (2 if x["risk"] == "disabled" else 1),
        x["name"].lower(),
    ))
    return items


def summary(items: list[dict]) -> dict:
    bad = [x for x in items if x["risk"].startswith("risk")]
    dis = [x for x in items if x["risk"] == "disabled"]
    return {
        "total": len(items),
        "risk": len(bad),
        "risk_names": [x["name"] for x in bad],
        "disabled": len(dis),
        "ok": len(items) - len(bad) - len(dis),
    }


# ---------------------------------------------------------------- 改造

def _backup_xml(task_path: str, task_name: str, tag: str) -> str:
    """改之前把 XML 存一份，改坏能原样还原。"""
    d = paths.DATA_DIR / "_bak-无窗改造"
    d.mkdir(parents=True, exist_ok=True)
    safe = "".join(c if c not in '\\/:*?"<>|' else "_" for c in (task_path + task_name))
    f = d / f"{safe}-{tag}.xml"
    rc, out, err = _run_ps(
        f"$ErrorActionPreference='SilentlyContinue';"
        f"$x=Export-ScheduledTask -TaskName '{task_name}' -TaskPath '{task_path}';"
        f"if($x){{[IO.File]::WriteAllText('{f}', $x, (New-Object Text.UTF8Encoding $false)); 'OK'}}"
    )
    return str(f) if rc == 0 and "OK" in out else ""


def fix_nowin(item: dict) -> tuple[bool, str]:
    """把一项改成无窗运行。只改「怎么拉起来」，不改程序、不改触发、不改工作目录。"""
    if item.get("kind") in ("registry", "startup_folder"):
        return False, "注册表 / 启动文件夹项请用「打开位置」手动处理（这类不在计划任务里，改法不同）"

    if not item.get("risk", "").startswith("risk"):
        return True, "本来就是无窗的，不用改"

    path = item.get("path", "\\")
    name = item.get("name", "")
    acts = item.get("actions") or []
    if not acts:
        return False, "没有动作可改"

    a0 = acts[0]
    old_exe = (a0.get("exe") or "").strip().strip('"')
    old_args = a0.get("args") or ""
    old_cwd = a0.get("cwd") or ""

    # 已经是 vbs 壳但没 SW_HIDE —— 换成本机的标准壳
    low_exe = _basename(old_exe).lower()
    if low_exe in ("wscript.exe", "cscript.exe"):
        import re
        m = re.search(r'"([^"]+\.vbs)"|(\S+\.vbs)', old_args, re.I)
        inner = (m.group(1) or m.group(2)) if m else ""
        return False, f"该项已用 vbs 壳（{_basename(inner) or '?'}），但壳里没写 SW_HIDE；请先修那个 vbs 或改指向 _run_hidden.vbs"

    if not SHELL_VBS.is_file():
        return False, f"无窗壳不存在：{SHELL_VBS}"

    # python.exe → 优先用现成的 python 壳（保留解释器绝对路径）
    use_vbs = SHELL_VBS
    if low_exe == "python.exe" and PY_VBS.is_file():
        use_vbs = PY_VBS
        new_args = '"' + old_exe + '"'
        if old_args:
            new_args = new_args + " " + old_args
    else:
        new_args = '"' + old_exe + '"'
        if old_args:
            new_args = new_args + " " + old_args

    bak = _backup_xml(path, name, time.strftime("%Y%m%d-%H%M%S"))
    if not bak:
        return False, "备份 XML 失败，为安全起见不动（避免改坏无法还原）"

    # 用 PowerShell 改：Execute=wscript.exe，Argument="<vbs>" "<原exe>" <原参数>
    def q(s: str) -> str:
        return "'" + s.replace("'", "''") + "'"

    ps = (
        "$ErrorActionPreference='Stop';"
        f"$p=New-ScheduledTaskAction -Execute {q(WSCRIPT)} -Argument {q('\"' + str(use_vbs) + '\" ' + new_args)}"
        + (f" -WorkingDirectory {q(old_cwd)}" if old_cwd else "")
        + ";"
        f"Set-ScheduledTask -TaskName {q(name)} -TaskPath {q(path)} -Action $p | Out-Null;"
        "$a=(Get-ScheduledTask -TaskName " + q(name) + " -TaskPath " + q(path) + ").Actions[0];"
        "$a.Execute + '|' + $a.Arguments"
    )
    rc, out, err = _run_ps(ps, timeout=40)
    if rc != 0:
        return False, f"改失败：{(err or out).strip()[:300]}"

    # 读回校验：必须是 wscript + 指向壳
    ok = ("wscript.exe" in out.lower()) and (str(use_vbs) in out)
    if not ok:
        return False, f"改完读回不符预期：{out.strip()[:200]}"
    return True, f"已改为无窗壳（备份 {os.path.basename(bak)}）"


def revert(item: dict, xml_file: str) -> tuple[bool, str]:
    """从未改动前的 XML 还原。"""
    path = item.get("path", "\\")
    name = item.get("name", "")
    if not xml_file or not os.path.isfile(xml_file):
        return False, "找不到备份 XML"
    def q(s: str) -> str:
        return "'" + s.replace("'", "''") + "'"
    ps = (
        "$ErrorActionPreference='Stop';"
        f"Register-ScheduledTask -TaskName {q(name)} -TaskPath {q(path)} "
        f"-Xml (Get-Content -LiteralPath {q(xml_file)} -Raw -Encoding UTF8) -Force | Out-Null;"
        "'OK'"
    )
    rc, out, err = _run_ps(ps, timeout=40)
    if rc != 0 or "OK" not in out:
        return False, f"还原失败：{(err or out).strip()[:300]}"
    return True, "已还原为改造前的定义"


def find_backups(item: dict) -> list[str]:
    """找某一项的历史备份 XML（最新在前）。"""
    d = paths.DATA_DIR / "_bak-无窗改造"
    if not d.is_dir():
        return []
    safe = "".join(c if c not in '\\/:*?"<>|' else "_" for c in (item.get("path", "\\") + item.get("name", "")))
    files = sorted(d.glob(f"{safe}-*.xml"), key=lambda p: p.stat().st_mtime, reverse=True)
    return [str(f) for f in files]


# ---------------------------------------------------------------- 控制

def _q(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def start_task(item: dict) -> tuple[bool, str]:
    path = item.get("path", "\\"); name = item.get("name", "")
    rc, out, err = _run_ps(
        f"$ErrorActionPreference='Stop';Start-ScheduledTask -TaskName {_q(name)} -TaskPath {_q(path)};'OK'",
        timeout=30)
    if rc != 0 or "OK" not in out:
        return False, (err or out).strip()[:300]
    return True, "已触发一次运行"


def stop_task(item: dict) -> tuple[bool, str]:
    path = item.get("path", "\\"); name = item.get("name", "")
    rc, out, err = _run_ps(
        f"$ErrorActionPreference='Stop';Stop-ScheduledTask -TaskName {_q(name)} -TaskPath {_q(path)};'OK'",
        timeout=30)
    if rc != 0 or "OK" not in out:
        return False, (err or out).strip()[:300]
    return True, "已停止当前实例"


def set_enabled(item: dict, enabled: bool) -> tuple[bool, str]:
    path = item.get("path", "\\"); name = item.get("name", "")
    verb = "Enable" if enabled else "Disable"
    rc, out, err = _run_ps(
        f"$ErrorActionPreference='Stop';{verb}-ScheduledTask -TaskName {_q(name)} -TaskPath {_q(path)};'OK'",
        timeout=30)
    if rc != 0 or "OK" not in out:
        return False, (err or out).strip()[:300]
    return True, ("已启用" if enabled else "已禁用（不再自动跑，直到你重新启用）")


def target_path(item: dict) -> str:
    """这一项实际要打开的位置：脚本所在目录优先。"""
    acts = item.get("actions") or []
    if not acts:
        return ""
    exe = (acts[0].get("exe") or "").strip().strip('"')
    args = acts[0].get("args") or ""
    import re
    for m in re.finditer(r'"([A-Za-z]:\\[^"]+)"', args):
        p = m.group(1)
        if os.path.isfile(p):
            return os.path.dirname(p)
    if os.path.isfile(exe):
        return os.path.dirname(exe)
    return ""
