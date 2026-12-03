# -*- coding: utf-8 -*-
"""离屏渲染「公网域名管理」页并落盘成 PNG（不弹窗、不动数据）。

用途：机器自检时留一张真实的页面渲染证据 —— 用的是真实台账数据与真实布局。
"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from PyQt6.QtWidgets import QApplication  # noqa: E402
from PyQt6.QtCore import QTimer            # noqa: E402
from PyQt6.QtGui import QFontDatabase, QFont  # noqa: E402

OUT = r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\_域名页-渲染.png"


def _load_cjk(app) -> str:
    """离屏平台不带中文字体，会渲染成方块 —— 手动挂一个系统字体。"""
    for cand in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\msyhbd.ttc",
                 r"C:\Windows\Fonts\simhei.ttf", r"C:\Windows\Fonts\simsun.ttc"):
        if os.path.exists(cand):
            fid = QFontDatabase.addApplicationFont(cand)
            fams = QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
            if fams:
                f = QFont(fams[0])
                f.setPointSize(9)
                app.setFont(f)
                return fams[0]
    return ""


def main() -> int:
    app = QApplication(sys.argv)
    fam = _load_cjk(app)
    print("字体:", fam or "（没找到中文字体，图里会是方块）")
    from app.ui.main_window import MainWindow
    w = MainWindow()
    w.resize(1360, 900)
    w.show()
    w.goto("domains")
    done = {}

    def shoot():
        page = w.pages["domains"]
        pm = page.grab()
        pm.save(OUT, "PNG")
        done["ok"] = True
        done["rows"] = page.table.rowCount()
        done["cards"] = [page.c_all.value_label.text() if hasattr(page.c_all, "value_label") else "",
                         page.c_multi.value_label.text() if hasattr(page.c_multi, "value_label") else ""]
        app.quit()

    QTimer.singleShot(1200, shoot)
    app.exec()
    print("saved:", OUT, os.path.getsize(OUT), "B")
    print("行数:", done.get("rows"))
    w.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
