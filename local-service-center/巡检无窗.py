"""启动项无窗巡检 —— 让「后台静默」成为默认，而不是每次靠人去抓。

跑法（必须经 wscript 无窗壳，否则它自己就是弹窗源）：
    wscript.exe _无窗\\_跑python无窗.vbs 本地服务控制中心\\巡检无窗.py

做的事：
    1. 扫全机启动项（计划任务 / 注册表 Run / 启动文件夹）
    2. 找出「会闪黑框」的
    3. 默认自动改造成 wscript 无窗壳（改前备份 XML，可还原）
    4. 结果追加写日志：data/无窗巡检.log

为什么可以自动改：
    改造只替换「谁去拉起这个进程」，不动程序、不动参数、不动触发时间、
    不动工作目录，也不停任何正在跑的东西。每一项都有 XML 备份。
    换句话说：最坏情况是改完还得还原，而不是把服务改坏。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from app import nowin, paths  # noqa: E402

LOG = paths.DATA_DIR / "无窗巡检.log"
#: 想改成「只报警不改」就把这里设成 False（或用环境变量 NOWIN_AUTOFIX=0）
AUTOFIX = True


def log(line: str) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {line}\n")
    except Exception:
        pass


def main() -> int:
    try:
        items = nowin.collect(include_ms=False)
    except Exception as exc:  # noqa: BLE001
        log(f"扫描失败 {type(exc).__name__}: {exc}")
        return 2

    s = nowin.summary(items)
    bad = [x for x in items if x["risk"].startswith("risk")]

    if not bad:
        log(f"OK 启动项 {s['total']} 项，全部后台静默（已禁用 {s['disabled']} 项）")
        return 0

    log(f"发现 {len(bad)} 个会闪黑框：{', '.join(x['name'] for x in bad)}")
    if not AUTOFIX:
        return 1

    fixed, failed = 0, []
    for x in bad:
        if not x.get("can_fix"):
            failed.append(f"{x['name']}（需人工：{x['why'][:60]}）")
            continue
        try:
            ok, msg = nowin.fix_nowin(x)
        except Exception as exc:  # noqa: BLE001
            ok, msg = False, f"{type(exc).__name__}: {exc}"
        if ok:
            fixed += 1
            log(f"  已改造 {x['name']} —— {msg}")
        else:
            failed.append(f"{x['name']}（{msg[:80]}）")

    log(f"本轮改造 {fixed} 项，需人工 {len(failed)} 项" + (("：" + "; ".join(failed)) if failed else ""))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
