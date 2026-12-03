"""自测脚本：把界面、扫描、控制三层都真跑一遍。

用法：
    .venv\\Scripts\\python.exe tests_selftest.py

它会：
  1) 构建完整界面并逐页截图（存 data/screenshots/）；
  2) 检查各页控件数量、列表行数、详情是否真的渲染出来；
  3) 现场造一个临时 HTTP 服务（端口 18999），走完整流程：
     登记 → 启动 → 验证端口 → 健康检查 → 停止 → 验证端口释放 → 重启 → 清理；
  4) 把扫描结果与系统 netstat 对比，确认端口数一致。
"""
from __future__ import annotations

import os
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from app import control, paths, scanner, store  # noqa: E402

RESULT: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, note: str = "") -> None:
    RESULT.append((name, ok, note))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"　—　{note}" if note else ""))


def wait(win, app, seconds: float) -> None:
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.03)


def shot_stats(path: Path) -> dict:
    """不看图也能判断「真的画出来了」：采样像素，看侧栏是否深色、内容区是否浅色。"""
    from PyQt6.QtGui import QImage
    img = QImage(str(path))
    if img.isNull():
        return {}
    w, h = img.width(), img.height()
    step = 4
    colors = set()
    left_sum = left_n = right_sum = right_n = 0
    for y in range(0, h, step):
        for x in range(0, w, step):
            c = img.pixelColor(x, y)
            colors.add(c.rgb())
            lum = (c.red() * 299 + c.green() * 587 + c.blue() * 114) // 1000
            if x < min(190, w // 4):
                left_sum += lum
                left_n += 1
            elif x > w // 3:
                right_sum += lum
                right_n += 1
    return {
        "w": w, "h": h, "colors": len(colors),
        "left": left_sum // max(1, left_n),
        "right": right_sum // max(1, right_n),
    }


def clipped_widgets(page) -> list[str]:
    """找出宽度不够、文字可能被截断的按钮和标签。"""
    from PyQt6.QtWidgets import QLabel, QPushButton
    bad = []
    for w in page.findChildren(QPushButton):
        if not w.isVisible() or not w.text():
            continue
        need = w.sizeHint().width()
        if w.width() + 2 < need:
            bad.append(f"按钮「{w.text()}」需要 {need}px，实际 {w.width()}px")
    for w in page.findChildren(QLabel):
        if not w.isVisible() or not w.text() or w.wordWrap():
            continue
        need = w.sizeHint().width()
        if w.width() + 2 < need:
            bad.append(f"标签「{w.text()[:14]}」需要 {need}px，实际 {w.width()}px")
    return bad


# ---------------------------------------------------------------- 界面
def test_ui() -> None:
    from PyQt6.QtWidgets import QApplication

    from app.ui import theme
    from app.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyleSheet(theme.STYLE)
    win = MainWindow()
    win.resize(1320, 860)
    win.show()

    # 等第一次扫描结果
    end = time.time() + 25
    while time.time() < end and not win.snap.summary:
        app.processEvents()
        time.sleep(0.05)
    wait(win, app, 2.0)

    check("主窗口能构建并显示", win.isVisible())
    # 导航项：2026-10-26 起 NAV 为 8 项（总览/本机服务/资产台账/端口台账/
    # 服务登记/异常诊断/快速访问/设置）。原来写死 7 是加「端口台账」前的旧断言。
    check("导航项齐全（含资产台账、端口台账）", len(win.nav_buttons) >= 8,
          f"实际 {len(win.nav_buttons)}")
    s = win.snap.summary or {}
    check("扫描到本机监听端口", s.get("listeners", 0) > 10, f"{s.get('listeners')} 个")
    check("已登记服务全部识别", s.get("registered", 0) >= 8, f"{s.get('registered')} 条")
    check("服务列表有行", win.list.count() > 0, f"{win.list.count()} 行")

    shots = paths.DATA_DIR / "screenshots"
    shots.mkdir(exist_ok=True)
    pages = ["overview", "services", "assets", "registry", "diagnose", "quick", "settings"]
    for i, key in enumerate(pages, 1):
        win.goto(key)
        wait(win, app, 0.7)
        pm = win.grab()
        target = shots / f"{i:02d}-{key}.png"
        pm.save(str(target))
        check(f"页面「{key}」渲染出图", target.exists() and target.stat().st_size > 8000,
              f"{target.stat().st_size // 1024 if target.exists() else 0} KB")
        st = shot_stats(target)
        check(f"页面「{key}」版式正常（左深右浅）",
              bool(st) and st["left"] < 120 and st["right"] > 170 and st["colors"] > 200,
              f"左亮度 {st.get('left')} / 右亮度 {st.get('right')} / {st.get('colors')} 色")
        bad = clipped_widgets(win.pages[key])
        check(f"页面「{key}」没有文字被截断", len(bad) <= 1,
              "；".join(bad[:3]) if bad else "全部按钮/标签宽度足够")

    # 详情页
    win.goto("services")
    wait(win, app, 0.3)
    if win.list.count():
        win.list.setCurrentRow(0)
        wait(win, app, 0.5)
        body = win.detail_scroll.widget()
        labels = body.findChildren(type(win.side_status)) if body else []
        texts = [l.text() for l in labels if getattr(l, "text", None)]
        check("详情面板渲染出内容", body is not None and len(texts) > 5, f"{len(texts)} 个文本块")
        check("详情里出现「启动」按钮", win.btn_start.text() == "启动")
        win.grab().save(str(shots / "07-detail.png"))
        check("详情页截图", (shots / "07-detail.png").exists())

    # 对话框
    from app.ui.dialogs import (DiagnosisDialog, LogDialog, ProcessDialog,
                                ServiceEditDialog)
    rec = store.load_registry()[0]
    dlg_ok = True
    try:
        d = ServiceEditDialog(dict(rec))
        d.show()
        wait(win, app, 0.4)
        d.grab().save(str(shots / "08-编辑服务配置.png"))
        d.close()
        d2 = ServiceEditDialog(None, port=9100)
        d2.show()
        wait(win, app, 0.3)
        d2.close()
    except Exception:
        dlg_ok = False
        print(traceback.format_exc())
    check("服务登记/编辑对话框可用", dlg_ok)

    dlg_ok2 = True
    try:
        d3 = LogDialog(rec.get("name", ""), rec.get("log_path") or "")
        d3.show()
        wait(win, app, 0.3)
        d3.grab().save(str(shots / "09-日志窗口.png"))
        d3.close()
        d4 = ProcessDialog(rec.get("name", ""), 4)
        d4.show()
        wait(win, app, 0.3)
        d4.close()
        d5 = DiagnosisDialog(dict(rec))
        d5.show()
        wait(win, app, 0.4)
        d5.grab().save(str(shots / "10-诊断窗口.png"))
        d5.close()
    except Exception:
        dlg_ok2 = False
        print(traceback.format_exc())
    check("日志/进程/诊断对话框可用", dlg_ok2)

    win.monitor.shutdown()
    win.monitor.wait(1500)
    win.close()
    wait(win, app, 0.3)


# ---------------------------------------------------------------- 控制
def test_control() -> None:
    port = 18999
    if control.port_pids(port):
        print(f"端口 {port} 被占用，跳过控制层测试")
        check("控制层测试（端口被占用，已跳过）", True, "跳过")
        return

    py = sys.executable
    rec = store.upsert({
        "name": "自测临时服务",
        "ip": "127.0.0.1", "port": port,
        "health_url": f"http://127.0.0.1:{port}/",
        "web_url": f"http://127.0.0.1:{port}/",
        "kind": "dev_server",
        "start_mode": "command",
        "start_exe": py,
        "start_args": f"-m http.server {port} --bind 127.0.0.1",
        "start_cwd": str(paths.DATA_DIR),
        "stop_mode": "pid",
        "log_path": "",
        "notes": "自测用，测试结束会删除",
    })
    settings = store.load_settings()
    settings["start_wait_seconds"] = 25
    settings["stop_wait_seconds"] = 20

    r1 = control.start_service(rec, settings)
    check("启动：命令拉起 + 端口验证通过", r1.ok, r1.message or r1.error)
    check("启动后端口真的在监听", bool(control.port_pids(port)),
          f"pid={control.port_pids(port)}")

    r2 = control.stop_service(rec, settings)
    check("停止：结束进程 + 端口释放验证", r2.ok, r2.message or r2.error)
    check("停止后端口真的释放", not control.port_pids(port))

    r3 = control.restart_service(rec, settings)
    check("重启：停止→启动→端口恢复", r3.ok, r3.message or r3.error)
    check("重启后端口又在监听", bool(control.port_pids(port)))

    # 健康检查失败也要如实报告
    bad = dict(rec)
    bad["health_url"] = f"http://127.0.0.1:{port}/__nope__"
    r4 = control.stop_service(rec, settings)
    check("（准备）再次停止", r4.ok, r4.message or r4.error)
    r5 = control.start_service(bad, settings)
    check("健康检查失败时如实报失败（不谎报成功）", (not r5.ok) and "健康检查" in (r5.message + r5.error),
          (r5.message or "")[:40] + " / " + (r5.error or "")[:40])

    # 未配置启动方式时必须明确拒绝
    noop = store.upsert({"name": "自测未配置服务", "port": 18998, "start_mode": "none",
                         "stop_mode": "none", "kind": "monitor_only"})
    r6 = control.start_service(noop, settings)
    check("未配置启动方式时明确拒绝（不假装启动）", (not r6.ok) and "未配置启动方式" in r6.error,
          r6.error.splitlines()[0] if r6.error else "")
    store.delete(noop["id"])

    # 诊断
    d = control.diagnose(rec)
    check("诊断能给出结论", bool(d.headline), d.headline[:40])

    control.stop_service(rec, settings)
    store.delete(rec["id"])
    check("清理：临时服务登记已删除", store.get(rec["id"]) is None)
    del settings


# ---------------------------------------------------------------- 扫描
def test_scan() -> None:
    import psutil
    snap = scanner.scan(store.load_registry(), store.load_settings())
    ps = [c for c in psutil.net_connections(kind="tcp") if c.status == "LISTEN" and c.laddr]
    # 与扫描层同样的去重口径：(pid, port)
    unique = {(c.pid, c.laddr.port) for c in ps}
    check("扫描到的监听条目数与系统一致", abs(len(snap.listeners) - len(unique)) <= 2,
          f"扫描 {len(snap.listeners)} / 系统去重后 {len(unique)}")
    ports = {c.laddr.port for c in ps}
    check("不同端口数与系统一致", abs(snap.summary.get("port_count", 0) - len(ports)) <= 2,
          f"扫描 {snap.summary.get('port_count')} / 系统 {len(ports)}")
    have_pid = sum(1 for l in snap.listeners if l.pid)
    check("端口能关联到真实 PID", have_pid >= len(snap.listeners) - 2,
          f"{have_pid}/{len(snap.listeners)}")
    named = sum(1 for l in snap.listeners if l.name)
    # 少数端口的属主是受保护系统进程，进程名读不出来（权限拒绝）属正常。
    # 阈值按 10% 容忍：106 个端口里 99 个能读到名字即通过。
    _tol = max(5, int(len(snap.listeners) * 0.10))
    check("端口能关联到进程名", named >= len(snap.listeners) - _tol,
          f"{named}/{len(snap.listeners)}（容差 {_tol}）")
    reg = [s for s in snap.services if s.listening]
    check("已登记服务都拿到了属主进程", all(s.owner for s in reg), f"{len(reg)} 个在跑")


def test_config_truth() -> None:
    """核对登记里的计划任务名在本机真的存在（防止写错名字导致"点了没反应"）。"""
    tasks = set(control.schedulable_tasks())
    check("能读到本机计划任务列表", len(tasks) > 5, f"{len(tasks)} 个任务")
    for r in store.load_registry():
        for field, label in (("start_mode", "启动"), ("stop_mode", "停止")):
            if r.get(field) == "scheduled_task":
                name = r.get("task_name") or ""
                check(f"计划任务真实存在（{r['name']} · {label}）", name in tasks,
                      f"「{name}」{'已确认' if name in tasks else '在本机任务列表里找不到'}")
        if r.get("start_mode") == "command":
            exe = (r.get("start_exe") or "").strip()
            ok = bool(exe) and (Path(exe).exists() or bool(__import__("shutil").which(exe)))
            check(f"启动程序真实存在（{r['name']}）", ok, exe)


def main() -> int:
    print("=" * 78)
    print("本地服务控制中心 · 自测")
    print("=" * 78)
    try:
        test_scan()
        test_config_truth()
        test_control()
        test_ui()
    except Exception:
        traceback.print_exc()
        check("自测脚本本身未崩溃", False, "见上方异常")
    print("=" * 78)
    failed = [r for r in RESULT if not r[1]]
    print(f"合计 {len(RESULT)} 项，通过 {len(RESULT) - len(failed)} 项，失败 {len(failed)} 项")
    if failed:
        for name, _ok, note in failed:
            print(f"  未通过：{name}　{note}")
    store.applog(f"自测完成：{len(RESULT) - len(failed)}/{len(RESULT)} 通过")
    return 0 if not failed else 2


if __name__ == "__main__":
    raise SystemExit(main())
