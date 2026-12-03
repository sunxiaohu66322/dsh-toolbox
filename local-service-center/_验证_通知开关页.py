import sys, os
sys.path.insert(0, r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\本地服务控制中心")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication
from app.ui.main_window import MainWindow
from app.ui import theme, notify_page as NP

app = QApplication([]); app.setStyleSheet(theme.STYLE)
w = MainWindow(); w.show()
for _ in range(12):
    app.processEvents()
print("导航项:", list(w.nav_buttons))
w.goto("notify")
for _ in range(14):
    app.processEvents()
np_ = w.pages["notify"]
print("当前页=通知开关:", w.stack.currentWidget() is np_, "| 链路:", len(np_.rows))
for k, r in np_.rows.items():
    print(" -", k, "| 按钮:", r["btn"].text(), "| 状态:", r["state"].text()[:90])
    print("   最近:", r["last"].text().replace("\n", " / ")[:180])

原 = NP.读开关("inkos_chapter")
NP.写开关("inkos_chapter", False, "无模态往返测试")
np_.refresh()
print("暂停后按钮:", np_.rows["inkos_chapter"]["btn"].text(),
      "| 状态:", np_.rows["inkos_chapter"]["state"].text()[:46])
NP.写开关("inkos_chapter", 原["enabled"], 原["note"])
np_.refresh()
print("还原后按钮:", np_.rows["inkos_chapter"]["btn"].text())
print("还原一致:", NP.读开关("inkos_chapter") == 原)

w.resize(1280, 860)
shot = r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\本地服务控制中心\data\screenshots\14-exe-通知开关.png"
os.makedirs(os.path.dirname(shot), exist_ok=True)
print("保存:", w.grab().save(shot), "| 字节:", os.path.getsize(shot) if os.path.exists(shot) else 0)
try:
    w.monitor.shutdown()
except Exception as e:
    print("shutdown:", e)
print("DONE")
