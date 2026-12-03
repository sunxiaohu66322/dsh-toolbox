"""内置自检：打包成 exe 之后，用 `本地服务控制中心.exe --selftest` 自己验一遍。

为什么要有这个：源码目录里跑自测通过，只能证明源码对；exe 是另一份运行时
（PyInstaller 可能漏模块、data 目录也换了一个位置）。所以让 exe 自己做完这套检查，
把结果写成文件 —— 这比「窗口弹出来了就算成功」可靠。

不带参数运行时完全不执行这里，不影响正常使用。
"""
from __future__ import annotations

from pathlib import Path


def run(win, app, out: Path) -> int:
    """跑一遍关键检查，把结果写到 out，返回失败项数量。"""
    from PyQt6.QtWidgets import QLabel, QPushButton

    from . import assets as A, paths, ports as P, store

    lines: list[str] = []
    ok = 0
    bad = 0

    def chk(name: str, cond: bool, got: str = "") -> None:
        nonlocal ok, bad
        if cond:
            ok += 1
            lines.append(f"[PASS] {name}　{got}")
        else:
            bad += 1
            lines.append(f"[FAIL] {name}　{got}")

    for _ in range(10):
        app.processEvents()

    chk("窗口已显示", win.isVisible(), win.windowTitle())
    # 2026-10-28：加了「DSH 监控」页后导航为 9 项；断言改为「至少 9 且含三张关键页」，
    # 不再写死数字（写死过一次，加一页就误报一次失败）。
    chk("导航 ≥9 项且含 DSH监控 / 资产台账 / 端口台账",
        len(win.nav_buttons) >= 9 and "watch" in win.nav_buttons
        and "assets" in win.nav_buttons and "ports" in win.nav_buttons,
        f"{len(win.nav_buttons)} 项")

    # 通知开关页（2026-10-28 新增）：两条出站邮件链路的暂停闸门
    from .ui import notify_page as NP
    win.goto("notify")
    for _ in range(10):
        app.processEvents()
    np_ = win.pages["notify"]
    chk("切到通知开关页", win.stack.currentWidget() is np_)
    chk("通知开关有两条链路", len(np_.rows) == 2, f"{len(np_.rows)} 条")
    chk("开关文件路径已定义", NP.SWITCH_FILE.name.endswith(".json"), str(NP.SWITCH_FILE.name))
    # 真往返：读 → 写回原值 → 再读，必须一致（不改变主人的开关状态）
    _k = "dsh_session"
    _原 = NP.读开关(_k)
    NP.写开关(_k, _原["enabled"], _原["note"])
    _后 = NP.读开关(_k)
    chk("开关读→写→读 一致", _后["enabled"] == _原["enabled"] and _后["note"] == _原["note"],
        f"{_k} enabled={_后['enabled']}")
    np_.refresh()
    _灯 = np_.rows[_k]["btn"].text()
    chk("按钮文案随开关变", _灯 in ("暂停", "恢复发送"), _灯)
    shot3 = paths.DATA_DIR / "screenshots" / "14-exe-通知开关.png"
    shot3.parent.mkdir(parents=True, exist_ok=True)
    win.grab().save(str(shot3))
    chk("通知开关页截图落盘", shot3.exists() and shot3.stat().st_size > 15000,
        f"{shot3.stat().st_size // 1024 if shot3.exists() else 0} KB")
    win.goto("overview")
    for _ in range(6):
        app.processEvents()

    # 数据文件到位
    data = A.load()
    rows = data["assets"]
    chk("资产台账已载入", len(rows) == 265, f"{len(rows)} 条")
    chk("详情文档已就位", len(list(A.DOCS_DIR.glob("*.md"))) > 400,
        f"{len(list(A.DOCS_DIR.glob('*.md')))} 篇")
    regs = store.load_registry()
    chk("服务登记已载入", len(regs) > 100, f"{len(regs)} 条")

    # 路径状态缓存：这是「点进资产台账不再扫半天」的机制本身
    cache = A.load_path_cache()
    states = cache.get("states") or {}
    chk("路径状态缓存已落盘", len(states) >= len(rows),
        f"{len(states)} 条 · {A.cache_age_text(cache)}")
    live = sum(1 for a in rows if A.local_state(a)[0] == "local")
    cached = sum(1 for v in states.values() if v and v[0] == "local")
    chk("缓存与本机实测一致", abs(live - cached) <= 3, f"缓存 {cached} / 实测 {live}")

    # 切页 + 渲染
    win.goto("assets")
    for _ in range(10):
        app.processEvents()
    page = win.pages["assets"]
    chk("切到资产台账页", win.stack.currentWidget() is page)
    chk("列表按全量渲染", page.list.count() == len(rows), f"{page.list.count()} 行")
    chk("统计卡数字正确",
        page.stat_total.value.text() == str(len(rows)), page.stat_total.value.text())

    # 搜索
    page.search.setText("hermes")
    for _ in range(6):
        app.processEvents()
    n = page.list.count()
    chk("搜索能过滤", 0 < n < len(rows), f"hermes → {n} 条")
    page.search.setText("")
    for _ in range(6):
        app.processEvents()
    chk("清空搜索后恢复", page.list.count() == len(rows), f"{page.list.count()} 行")

    # 再进一次：走缓存，不该再扫盘
    import time as _t
    t0 = _t.time()
    win.goto("assets")
    app.processEvents()
    dt = _t.time() - t0
    chk("再进资产台账不扫盘（<0.8s）", dt < 0.8, f"{dt:.2f}s")

    # 详情
    local_one = next((a for a in rows if A.local_state(a)[0] == "local"), None)
    chk("存在本机可打开路径的资产", local_one is not None)
    if local_one:
        page._select(local_one.get("id") or "")
        for _ in range(8):
            app.processEvents()
        w = page.detail_scroll.widget()
        labels = " ".join(l.text() for l in w.findChildren(QLabel))
        name = local_one.get("cn_name") or local_one.get("name") or ""
        chk("详情显示资产名", name in labels, name[:24])
        btns = [b.text() for b in w.findChildren(QPushButton)]
        chk("详情有打开文件夹按钮", "打开文件夹" in btns)

    # 端口台账（原 18801 的用处：建服务前先看口占没占）
    win.goto("ports")
    for _ in range(10):
        app.processEvents()
    pp = win.pages["ports"]
    chk("切到端口台账页", win.stack.currentWidget() is pp)
    chk("端口台账有行", pp.table.rowCount() > 50, f"{pp.table.rowCount()} 行")
    pst = P.summary(pp._rows)
    chk("分得出「登记在听」与「野端口」", pst["ok"] > 0 and pst["auto"] > 0,
        f"ok={pst['ok']} auto={pst['auto']} down={pst['down']}")
    chk("冲突检测可调用", isinstance(P.conflicts(regs), dict),
        f"{len(P.conflicts(regs))} 个端口写重")
    chk("预留清单可读", isinstance(P.load_reserved(), list), f"{len(P.load_reserved())} 条")
    shot2 = paths.DATA_DIR / "screenshots" / "13-exe-端口台账.png"
    shot2.parent.mkdir(parents=True, exist_ok=True)
    win.grab().save(str(shot2))
    chk("端口台账截图落盘", shot2.exists() and shot2.stat().st_size > 15000,
        f"{shot2.stat().st_size // 1024 if shot2.exists() else 0} KB")
    win.goto("assets")
    for _ in range(6):
        app.processEvents()

    # 截图（真像素）
    shot = paths.DATA_DIR / "screenshots" / "12-exe-资产台账.png"
    shot.parent.mkdir(parents=True, exist_ok=True)
    img = win.grab()
    img.save(str(shot))
    chk("截图落盘", shot.exists() and shot.stat().st_size > 20000,
        f"{shot.stat().st_size // 1024 if shot.exists() else 0} KB")

    # 版式：侧栏应深、主区应浅（防止整页空白或错位）
    q = img.toImage()
    left = q.pixelColor(100, 400)
    # 主区取三个点里的最亮值：版式会随窗口大小变，单点容易正好落在按钮/边框上
    pts = [(int(q.width() * 0.6), int(q.height() * 0.45)),
           (int(q.width() * 0.75), int(q.height() * 0.6)),
           (int(q.width() * 0.9), int(q.height() * 0.3))]
    vals = [q.pixelColor(x, y).lightness() for x, y in pts]
    chk("侧栏是深色", left.lightness() < 110, f"亮度 {left.lightness()}")
    chk("主区是浅色", max(vals) > 200, f"采样 {vals}")

    lines.append("")
    lines.append(f"合计 {ok + bad} 项，通过 {ok} 项，失败 {bad} 项")
    text = "\n".join(lines)
    try:
        out.write_text(text, encoding="utf-8")
    except Exception:
        pass
    print(text)
    # 停掉监控线程，避免退出时 QThread 报警
    try:
        win.monitor.shutdown()
    except Exception:
        pass
    return bad
