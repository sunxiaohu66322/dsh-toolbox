# -*- coding: utf-8 -*-
"""服务控制中心 · 每日自动刷新（计划任务用，无窗）

做两件事，分工明确：
  ① 机器做的：跑 _刷新台账.py --apply —— 用实测证据（监听进程 / 门牌库 / 计划任务）
     重写 services.json 与 端口占用台账.json。零 token、确定性、DSH 没开也能跑。
  ② DSH 做的：只有出现「新端口 / 冲突 / 名字对不上」这类需要判断的东西时，
     才起一次 dsh headless 会话，让它读 _刷新结果.json，把判断写成
     data/台账体检报告.md（该改名的改名建议、该挂牌的挂牌、该停用的标 retired）。
     没有待判断的东西就不花钱 —— 主人按 token 计费，不为「再确认一下」开会话。

用法：
    python 每日刷新.py            正常跑（由计划任务经 _跑python无窗.vbs 调用）
    python 每日刷新.py --no-dsh   只刷数据，不起 DSH 会话
    python 每日刷新.py --force-dsh 有/没有待判断项都起 DSH（调试用）
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
PYEXE = Path(sys.executable)
RESULT = BASE / "_刷新结果.json"
REPORT = BASE / "data" / "台账体检报告.md"
RUNLOG = BASE / "data" / "logs" / "每日刷新.log"
CREATE_NO_WINDOW = 0x08000000
NO_DSH = "--no-dsh" in sys.argv
FORCE_DSH = "--force-dsh" in sys.argv


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def log(msg: str) -> None:
    try:
        RUNLOG.parent.mkdir(parents=True, exist_ok=True)
        with open(RUNLOG, "a", encoding="utf-8") as f:
            f.write(f"[{now()}] {msg}\n")
    except Exception:
        pass


def find_dsh() -> str:
    """找 dsh 命令：PATH → 已知位置。找不到就返回空串（只刷数据，不起会话）。"""
    for name in ("dsh.cmd", "dsh"):
        p = os.environ.get("PATH", "")
        for d in p.split(os.pathsep):
            f = Path(d) / name
            if f.exists():
                return str(f)
        # shutil.which 在受限环境里偶尔返 None，这里保底查一个已知位置
    for guess in (r"F:\Users\Administrator\bin\dsh.cmd",
                  r"I:\DSHHome\bin\dsh.cmd"):
        if Path(guess).exists():
            return guess
    return ""


def prompt_text(res: dict) -> str:
    conflicts = res.get("conflicts") or []
    changes = res.get("changes") or []
    added = [c for c in changes if c.startswith("+ ")]
    renamed = [c for c in changes if "name:" in c]
    return f"""你在本机 Windows 上负责「本地服务控制中心」的端口台账体检。脚本已经用实测证据刷新完数据（监听进程 + 项目门牌库 + 计划任务三层硬证据），现在只剩需要你判断的模糊项。

真源文件（都在 {BASE}）：
- _刷新结果.json         本次刷新的机器可读结果
- data\\services.json    控制中心的登记（界面读它）
- data\\端口占用台账.json  端口占用真源（含 status 字段）
- ..\\项目门牌\\门牌库\\*.json  各项目自己挂牌的地方

本次数字：端口 {res.get('total')} 条，新增 {res.get('added')}，刷新 {res.get('updated')}，冲突 {len(conflicts)}。

冲突清单（实测进程与登记/门牌不一致）：
{chr(10).join('- ' + c for c in conflicts) if conflicts else '（无）'}

新增端口：
{chr(10).join('- ' + c for c in added[:40]) if added else '（无）'}

名字与实测不符（已按实测改名）：
{chr(10).join('- ' + c for c in renamed[:40]) if renamed else '（无）'}

请做四件事，按顺序，做完就写文件收工：
1. 逐条读冲突项，只靠文件取证判断（读门牌 json、读 services.json 里那条的 notes、必要时列那个项目的目录看有没有在听的服务）。每条给结论：登记对 / 门牌贴错 / 项目已停用 / 证据不足。
2. 对「项目已停用」的端口，在 data\\端口占用台账.json 里把该条 status 保持为 idle 并在 note 写清「停用但保留占用，新项目不得复用」；只有主人明确说可以放开的才写 free。不许删记录。
3. 需要改门的（门牌贴错），不要自己改门牌库，只在报告里写出「建议把门牌 X 移到端口 Y」，由人决定。
4. 把结果写成 Markdown 覆盖 data\\台账体检报告.md，结构固定：
   # 台账体检报告（{now()}）
   ## 一、结论（一句话：有没有需要人出手的）
   ## 二、逐条冲突判定（表格：端口 / 登记名 / 实测 / 判定 / 依据）
   ## 三、要主人定的事（没有就写「无」）
   ## 四、建议动作（谁做：我做 / 需要你做）
最后回一句话总结即可，不要长篇输出。"""


def main() -> int:
    log("=== 每日刷新开始 ===")
    # ① 确定性刷新
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"      # 子进程 print 一律 UTF-8，避免 gbk/utf-8 互串
    env["PYTHONUTF8"] = "1"
    try:
        r = subprocess.run([str(PYEXE), str(BASE / "_刷新台账.py"), "--apply", "--json"],
                           cwd=str(BASE), timeout=1800, creationflags=CREATE_NO_WINDOW,
                           env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT)
        out = (r.stdout or b"").decode("utf-8", errors="replace")
    except Exception as e:
        log(f"刷新失败：{type(e).__name__}: {e}")
        return 1
    first = (out.splitlines() or [""])[0]
    log(f"刷新退出码 {r.returncode}｜{first[:200]}")
    Path(BASE / "_最近一次刷新.txt").write_text(out, encoding="utf-8")

    try:
        res = json.loads(RESULT.read_text(encoding="utf-8"))
    except Exception as e:
        log(f"读 _刷新结果.json 失败：{e}")
        res = {}

    conflicts = res.get("conflicts") or []
    added = [c for c in (res.get("changes") or []) if c.startswith("+ ")]
    need_dsh = bool(conflicts or added) or FORCE_DSH

    if NO_DSH or not need_dsh:
        log(f"不起 DSH 会话（冲突 {len(conflicts)}，新增 {len(added)}，"
            f"{'指定 --no-dsh' if NO_DSH else '无待判断项'}）")
        if not NO_DSH:
            REPORT.write_text(
                f"# 台账体检报告（{now()}）\n\n## 一、结论\n"
                f"本轮无冲突、无新端口 —— 台账与实测一致，不需要人出手。\n\n"
                f"## 二、数字\n端口 {res.get('total')} 条｜刷新 {res.get('updated')} 条"
                f"（说明与启动方式按实测重写）｜冲突 0｜新增 0\n",
                encoding="utf-8")
        log("=== 每日刷新结束 ===")
        return 0

    dsh = find_dsh()
    if not dsh:
        log("找不到 dsh 命令，跳过 DSH 判断环节（数据已刷新）")
        write_fallback(res, "找不到 dsh 命令")
        return 0

    prompt = prompt_text(res)
    log(f"起 DSH 会话判断 {len(conflicts)} 条冲突 / {len(added)} 个新端口")
    try:
        p = subprocess.run([dsh, "headless", prompt], cwd=str(BASE), timeout=900,
                           creationflags=CREATE_NO_WINDOW,
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT)
        o = (p.stdout or b"").decode("utf-8", errors="replace")
        Path(BASE / "_最近一次DSH判断.txt").write_text(o, encoding="utf-8")
        quota = ("QUOTA" in o) or ("Insufficient Balance" in o)
        replied = re.search(r'"type"\s*:\s*"final"\s*,\s*"text"\s*:\s*"[^"]', o) \
            or ("final" not in o and p.returncode == 0 and len(o) > 120)
        ok = (p.returncode == 0 and not quota and replied and REPORT.exists()
              and datetime.fromtimestamp(REPORT.stat().st_mtime).strftime("%Y-%m-%d")
              == datetime.now().strftime("%Y-%m-%d"))
        log(f"DSH 退出码 {p.returncode}｜输出 {len(o)} 字｜额度不足={quota}｜今日报告已生成={ok}")
        if not ok:
            reason = ("模型额度不足（QUOTA / Insufficient Balance）" if quota
                      else "会话没有产出报告")
            log(f"DSH 判断未落地（{reason}），改写机器版报告")
            write_fallback(res, reason + "：" + short_txt(o, 120))
    except Exception as e:
        log(f"DSH 会话失败：{type(e).__name__}: {e}（数据已刷新，判断留到下轮）")
        write_fallback(res, f"{type(e).__name__}: {e}")
    log("=== 每日刷新结束 ===")
    return 0


def short_txt(s: str, n: int) -> str:
    s = re.sub(r"\s+", " ", (s or "")).strip()
    return s if len(s) <= n else s[:n] + "…"


def write_fallback(res: dict, why: str) -> None:
    """DSH 起不来 / 额度不足时也要交出一份报告 —— 数据事实是机器给的，
    判断这一层留白并写明原因，不许假装分析过。"""
    conflicts = res.get("conflicts") or []
    added = [c for c in (res.get("changes") or []) if c.startswith("+ ")]
    lines = [f"# 台账体检报告（{now()}）", "",
             "## 一、结论",
             f"数据已按实测刷新（{res.get('summary', '')}）。"
             f"**本轮 AI 判断环节未执行：{why}**，下面的冲突只做机械列举，没有判定。",
             "", "## 二、冲突逐条（待判断）"]
    if conflicts:
        lines += [f"- {c}" for c in conflicts]
    else:
        lines.append("（无冲突：所有登记的名称与门牌，都能对上此刻真在跑的进程）")
    if added:
        lines += ["", "## 三、本轮新出现的端口（待确认要不要挂牌）"]
        lines += [f"- {c}" for c in added[:40]]
    lines += ["", "## 四、要主人定的事",
              "- 额度恢复后，让我重跑一次判断（重跑命令见下）。",
              f"  `python \"{BASE / '每日刷新.py'}\" --force-dsh`"]
    try:
        REPORT.parent.mkdir(parents=True, exist_ok=True)
        REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except Exception as e:
        log(f"写回退报告失败：{e}")


if __name__ == "__main__":
    raise SystemExit(main())
