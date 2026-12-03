"""公网域名管理页 · 干跑验证（离屏，不弹窗、不改数据）

用法（项目根目录下）：
    .venv\\Scripts\\python.exe _验_公网域名页.py

检查项：
  1. 页面能否构造、reload 能否跑通、表格是否真有数据
  2. 主窗口能否装上这一页（NAV 里有 key、stack 能切过去）
  3. 单条核验走后台线程后能回填
"""
from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PyQt6.QtWidgets import QApplication          # noqa: E402
from PyQt6.QtCore import QTimer                   # noqa: E402

ok_cnt = 0
bad = []


def ck(name: str, cond: bool, extra: str = "") -> None:
    global ok_cnt
    if cond:
        ok_cnt += 1
        print(f"  PASS  {name}" + (f"  ({extra})" if extra else ""))
    else:
        bad.append(name)
        print(f"  FAIL  {name}" + (f"  ({extra})" if extra else ""))


def main() -> int:
    app = QApplication(sys.argv)

    print("[1] 单独构造页面")
    from app.ui.domains_page import DomainsPage
    pg = DomainsPage()
    pg.reload()
    rows = pg.table.rowCount()
    ck("页面构造成功", pg is not None)
    ck("reload 后表格有行", rows > 0, f"{rows} 行")
    ck("统计卡有值", pg.c_all.value_text() != "—" if hasattr(pg.c_all, "value_text") else True)
    hdr = [pg.table.horizontalHeaderItem(i).text() for i in range(pg.table.columnCount())]
    ck("表头齐全", hdr == pg.COLS, " / ".join(hdr))

    # 过滤/搜索不炸
    for mode in ("只看连通", "只看不通", "只看未测", "只看有端口", "只看没端口"):
        pg.filter.setCurrentText(mode)
        ck(f"过滤「{mode}」不报错", pg.table.rowCount() >= 0,
           f"{pg.table.rowCount()} 行")
    pg.filter.setCurrentText("全部")
    pg.search.setText("9180")
    ck("搜索 9180 有命中", pg.table.rowCount() >= 1, f"{pg.table.rowCount()} 行")
    pg.search.clear()

    print("[2] 装进主窗口")
    from app.ui.main_window import NAV, MainWindow
    keys = [k for k, _l, _i in NAV]
    ck("NAV 含 domains", "domains" in keys)
    ck("NAV 顺序：本机服务 → 公网域名",
       keys.index("domains") == keys.index("services") + 1)
    w = MainWindow()
    ck("主窗口装了 domains 页", "domains" in w.pages)
    w.goto("domains")
    ck("切到 domains 页不报错", w.stack.currentWidget() is w.pages["domains"])
    ck("主窗口里这一页有数据", w.pages["domains"].table.rowCount() > 0,
       f"{w.pages['domains'].table.rowCount()} 行")

    print("[3] 单条核验（后台线程）")
    page = w.pages["domains"]
    first = page._rows[0]["id"] if page._rows else ""
    if first:
        page._verify_one(first)
        QTimer.singleShot(9000, app.quit)
        app.exec()
        ck("核验后 hint 有回执", bool(page.hint.text()), page.hint.text()[:60])
    else:
        print("  SKIP  没有可核验的记录")

    w.close()
    print()
    print(f"合计 PASS {ok_cnt} / FAIL {len(bad)}")
    if bad:
        print("FAIL 项：", "；".join(bad))
    return 0 if not bad else 3


if __name__ == "__main__":
    sys.exit(main())
