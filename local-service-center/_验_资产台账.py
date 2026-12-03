"""资产台账页自测：真起一次窗口、真切到该页、真截图，并核对关键数字。

    .venv\\Scripts\\python.exe _验_资产台账.py
退出码 0 = 全部通过。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton  # noqa: E402

from app import assets as A, paths  # noqa: E402
from app.ui import theme  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402

OK, BAD = [], []


def check(name: str, got, want=None, cond: bool | None = None) -> None:
    good = (bool(cond) if cond is not None else got == want)
    (OK if good else BAD).append(f"{name}: {got}" + ("" if good else f"（期望 {want}）"))
    print(("  ✓ " if good else "  ✗ ") + f"{name}: {got}" + ("" if good else f"（期望 {want}）"))


def main() -> int:
    app = QApplication(sys.argv)
    app.setStyleSheet(theme.STYLE)
    win = MainWindow()
    win.resize(1400, 880)
    win.show()
    for _ in range(12):
        app.processEvents()

    # 页面在导航里，且能切过去
    check("导航里有『资产台账』", "assets" in win.nav_buttons, cond="assets" in win.nav_buttons)
    win.goto("assets")
    for _ in range(12):
        app.processEvents()
    page = win.pages["assets"]
    check("当前页是资产台账", win.stack.currentWidget() is page,
          cond=win.stack.currentWidget() is page)

    rows = page._data["assets"]
    check("载入资产条数", len(rows), 265)
    check("列表渲染条数", page.list.count(), len(rows))
    check("分类下拉项数(含全部)", page.cat.count(), A.stats(rows)["categories"] + 1)

    st = A.stats(rows)
    local = sum(1 for a in rows if A.local_state(a)[0] == "local")
    check("统计卡-总数", page.stat_total.value.text(), str(st["total"]))
    check("统计卡-本机可用", page.stat_local.value.text(), str(local))
    check("统计卡-需关注", page.stat_att.value.text(), str(st["attention"]))
    check("统计卡-有文档", page.stat_doc.value.text(), str(st["with_doc"]))

    # 搜索：真输入，真过滤
    page.search.setText("hermes")
    for _ in range(6):
        app.processEvents()
    n_hermes = page.list.count()
    check("搜索 hermes 命中", n_hermes, cond=0 < n_hermes < len(rows))
    page.search.setText("")
    for _ in range(6):
        app.processEvents()
    check("清空搜索后恢复", page.list.count(), len(rows))

    # 仅看需关注
    page.only_att.setChecked(True)
    for _ in range(6):
        app.processEvents()
    check("仅看需关注", page.list.count(), st["attention"])
    page.only_att.setChecked(False)
    for _ in range(6):
        app.processEvents()

    # 分类筛选
    idx = 1
    page.cat.setCurrentIndex(idx)
    for _ in range(6):
        app.processEvents()
    cat_name = page.cat.itemData(idx)
    want = sum(1 for a in rows if (a.get("category") or "未分类") == cat_name)
    check(f"分类筛选 {cat_name}", page.list.count(), want)
    page.cat.setCurrentIndex(0)
    for _ in range(6):
        app.processEvents()

    # 详情面板：选中一条有文档、且本机路径存在的
    target = next((a for a in rows if A.local_state(a)[0] == "local" and A.has_doc_file(a)), None)
    check("找到『本机可用+有文档』样本", bool(target), cond=bool(target))
    if target:
        page._select(target.get("id") or "")
        for _ in range(8):
            app.processEvents()
        scroll = page.detail_scroll.widget()
        labels = [l.text() for l in scroll.findChildren(QLabel)]
        joined = " ".join(labels)
        name = target.get("cn_name") or target.get("name") or ""
        check("详情显示该资产名", name in joined, cond=name in joined)
        check("详情显示该资产路径",
              (target.get("path") or "") in joined, cond=(target.get("path") or "") in joined)
        btns = [b.text() for b in scroll.findChildren(QPushButton)]
        check("详情有『打开文件夹』按钮", "打开文件夹" in btns, cond="打开文件夹" in btns)
        check("详情有『复制路径』按钮", "复制路径" in btns, cond="复制路径" in btns)
        # 中文没有被挤成 0 宽（版式硬伤）
        check("详情无 0 宽度文字",
              all(l.width() > 0 for l in scroll.findChildren(QLabel) if l.text()),
              cond=all(l.width() > 0 for l in scroll.findChildren(QLabel) if l.text()))

    # 截图存档
    shot = paths.DATA_DIR / "screenshots" / "11-资产台账.png"
    shot.parent.mkdir(parents=True, exist_ok=True)
    win.grab().save(str(shot))
    check("截图已生成", shot.exists() and shot.stat().st_size > 10000,
          cond=shot.exists() and shot.stat().st_size > 10000)
    print(f"  截图：{shot}")

    win.monitor.shutdown()
    win.close()

    print("-" * 56)
    print(f"通过 {len(OK)} 项，失败 {len(BAD)} 项")
    if BAD:
        for b in BAD:
            print("  失败：" + b)
    return 0 if not BAD else 1


if __name__ == "__main__":
    raise SystemExit(main())
