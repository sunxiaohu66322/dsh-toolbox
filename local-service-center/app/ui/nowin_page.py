"""启动项 · 无窗管理页。

给主人一个地方：看得见「哪些东西在自动维持运行」，一眼认出「谁还会闪黑框」，
并且能在这里手动控制 —— 立即跑一次、停、启用/禁用、一键改成无窗、打开所在位置。

为什么要有这一页（而不是在系统设置里翻）：
    本机有 120 多个启动项，散在计划任务、注册表 Run、启动文件夹三处。
    黑框的成因只有一个：有人在「没有控制台的宿主」里直接拉起「控制台程序」。
    这一页就是按这个成因把全机扫一遍，谁中招一目了然。
"""
from __future__ import annotations

import os

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtCore import QUrl
from PyQt6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFrame,
                             QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                             QMessageBox, QPushButton, QTableWidget,
                             QTableWidgetItem, QVBoxLayout, QWidget)

from .. import nowin
from . import theme, widgets

RISK_TEXT = {
    "risk_bare": "会闪黑框",
    "risk_script": "会闪黑框",
    "safe_vbs": "无窗",
    "safe_gui": "无窗",
    "safe_plain": "不弹",
    "disabled": "已禁用",
}
RISK_COLOR = {
    "risk_bare": theme.DANGER,
    "risk_script": theme.DANGER,
    "safe_vbs": theme.ACCENT,
    "safe_gui": theme.ACCENT,
    "safe_plain": theme.GRAY,
    "disabled": theme.TEXT_WEAK,
}


class _Load(QThread):
    """枚举全机启动项要几秒，放后台免得窗口白屏。"""
    done = pyqtSignal(list, dict, str)

    def __init__(self, include_ms: bool, parent=None):
        super().__init__(parent)
        self._ms = include_ms

    def run(self) -> None:  # noqa: D102
        try:
            items = nowin.collect(include_ms=self._ms)
            self.done.emit(items, nowin.summary(items), "")
        except Exception as exc:  # noqa: BLE001
            self.done.emit([], {}, f"{type(exc).__name__}: {exc}")


class _Act(QThread):
    """单项动作（改无窗/启停/跑一次）也可能卡几秒。"""
    done = pyqtSignal(bool, str, str)

    def __init__(self, fn, item, tag: str, parent=None):
        super().__init__(parent)
        self._fn, self._item, self._tag = fn, item, tag

    def run(self) -> None:  # noqa: D102
        try:
            ok, msg = self._fn(self._item)
        except Exception as exc:  # noqa: BLE001
            ok, msg = False, f"{type(exc).__name__}: {exc}"
        self.done.emit(bool(ok), str(msg), self._tag)


class NowinPage(QWidget):
    COLS = ("启动项名称", "类型", "拉起的程序", "触发", "状态", "无窗判定", "说明")

    def __init__(self, parent=None):
        super().__init__(parent)
        self._items: list[dict] = []
        self._busy = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        head = QWidget()
        hb = QVBoxLayout(head)
        hb.setContentsMargins(20, 16, 20, 8)
        hb.setSpacing(6)
        t = QLabel("启动项 · 无窗管理")
        t.setObjectName("PageTitle")
        hb.addWidget(t)
        sub = QLabel(
            "本页把全机「会自己维持运行」的东西登记在一处：计划任务 · 注册表 Run · 启动文件夹。"
            "　判定只有一个标准 —— 谁来拉起这个进程。"
        )
        sub.setObjectName("Hint")
        sub.setWordWrap(True)
        hb.addWidget(sub)
        lay.addWidget(head)

        # ---- 统计
        c_stat = QWidget()
        sl = QHBoxLayout(c_stat)
        sl.setContentsMargins(20, 2, 20, 8)
        sl.setSpacing(10)
        self.stats: dict[str, QLabel] = {}
        for key, label, color in (("total", "启动项总数", theme.TEXT),
                                  ("risk", "会闪黑框", theme.DANGER),
                                  ("ok", "后台静默", theme.ACCENT),
                                  ("disabled", "已禁用", theme.TEXT_WEAK)):
            f = QFrame()
            f.setObjectName("Card")
            fl = QVBoxLayout(f)
            fl.setContentsMargins(14, 9, 14, 9)
            fl.setSpacing(2)
            lab = QLabel(label)
            lab.setObjectName("StatLabel")
            val = QLabel("—")
            val.setObjectName("StatValue")
            val.setStyleSheet(f"color:{color};")
            fl.addWidget(lab)
            fl.addWidget(val)
            sl.addWidget(f, 1)
            self.stats[key] = val
        lay.addWidget(c_stat)

        # ---- 工具栏
        bar = QWidget()
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(20, 0, 20, 8)
        bl.setSpacing(8)

        self.search = QLineEdit()
        self.search.setPlaceholderText("搜名称 / 程序 / 说明…")
        self.search.setMinimumHeight(34)
        self.search.textChanged.connect(self._apply_filter)
        bl.addWidget(self.search, 2)

        self.f_filter = QComboBox()
        self.f_filter.setMinimumHeight(34)
        self.f_filter.addItems(["全部", "只看会弹的", "只看后台静默", "只看已禁用"])
        self.f_filter.currentIndexChanged.connect(self._apply_filter)
        bl.addWidget(self.f_filter, 1)

        self.chk_ms = QCheckBox("含系统自带")
        self.chk_ms.setToolTip("Windows 自己的维护任务，通常不需要管")
        self.chk_ms.stateChanged.connect(lambda _s: self.refresh())
        bl.addWidget(self.chk_ms, 0)

        self.b_fix = QPushButton("一键改无窗")
        self.b_fix.setObjectName("Primary")
        self.b_fix.setMinimumHeight(34)
        self.b_fix.clicked.connect(self._fix_all)
        bl.addWidget(self.b_fix, 0)

        self.b_reload = QPushButton("刷新")
        self.b_reload.setObjectName("Ghost")
        self.b_reload.setMinimumHeight(34)
        self.b_reload.clicked.connect(self.refresh)
        bl.addWidget(self.b_reload, 0)
        lay.addWidget(bar)

        # ---- 表格
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(list(self.COLS))
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(False)
        self.table.setShowGrid(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(0, 210)
        self.table.setColumnWidth(1, 80)
        self.table.setColumnWidth(3, 120)
        self.table.setColumnWidth(4, 66)
        self.table.setColumnWidth(5, 84)
        self.table.itemSelectionChanged.connect(self._on_select)
        lay.addWidget(self.table, 1)

        # ---- 底部：选中项的操作
        foot = QWidget()
        fb = QHBoxLayout(foot)
        fb.setContentsMargins(20, 8, 20, 12)
        fb.setSpacing(8)
        self.lbl_sel = QLabel("选中一行后可以单独操作")
        self.lbl_sel.setObjectName("Hint")
        fb.addWidget(self.lbl_sel, 1)
        self.b_run = QPushButton("立即跑一次")
        self.b_stop = QPushButton("停止")
        self.b_toggle = QPushButton("启用 / 禁用")
        self.b_fix1 = QPushButton("改成无窗")
        self.b_open = QPushButton("打开位置")
        for b in (self.b_run, self.b_stop, self.b_toggle, self.b_fix1, self.b_open):
            b.setMinimumHeight(32)
            b.setEnabled(False)
            fb.addWidget(b)
        self.b_run.clicked.connect(lambda: self._act_single(nowin.start_task, "run"))
        self.b_stop.clicked.connect(lambda: self._act_single(nowin.stop_task, "stop"))
        self.b_toggle.clicked.connect(self._toggle)
        self.b_fix1.clicked.connect(lambda: self._act_single(nowin.fix_nowin, "fix"))
        self.b_open.clicked.connect(self._open_loc)
        lay.addWidget(foot)

        self.refresh()

    # ------------------------------------------------------------ 数据

    def refresh(self) -> None:
        if self._busy:
            return
        self._busy = True
        self.b_reload.setEnabled(False)
        self.lbl_sel.setText("正在扫描全机启动项…")
        w = _Load(self.chk_ms.isChecked(), self)
        w.done.connect(self._loaded)
        w.start()
        self._w = w

    def _loaded(self, items: list, s: dict, err: str) -> None:
        self._busy = False
        self.b_reload.setEnabled(True)
        if err:
            self.lbl_sel.setText("扫描失败：" + err)
            return
        self._items = items or []
        for k, v in (("total", s.get("total", 0)), ("risk", s.get("risk", 0)),
                     ("ok", s.get("ok", 0)), ("disabled", s.get("disabled", 0))):
            self.stats[k].setText(str(v))
        if s.get("risk"):
            self.lbl_sel.setText(
                f"发现 {s['risk']} 个会闪黑框的启动项 —— 点「一键改无窗」全部转为后台静默（会先备份，可还原）")
        else:
            self.lbl_sel.setText("全机启动项均为后台静默运行，没有会闪黑框的项")
        self._fill()

    def _fill(self) -> None:
        q = self.search.text().strip().lower()
        mode = self.f_filter.currentIndex()
        rows = []
        for x in self._items:
            if q and q not in (x.get("name", "") + " " + x.get("exe_display", "") + " "
                               + x.get("args_display", "") + " " + x.get("why", "")).lower():
                continue
            r = x.get("risk", "")
            if mode == 1 and not r.startswith("risk"):
                continue
            if mode == 2 and r not in ("safe_vbs", "safe_gui", "safe_plain"):
                continue
            if mode == 3 and r != "disabled":
                continue
            rows.append(x)

        self.table.setRowCount(len(rows))
        for i, x in enumerate(rows):
            kind = {"registry": "注册表", "startup_folder": "启动夹"}.get(x.get("kind", ""), "计划任务")
            trig = x.get("trigger_kinds", "") or ""
            if x.get("every"):
                trig = f"{trig}({x['every']})"
            cells = [
                x.get("name", ""),
                kind,
                x.get("exe_display", ""),
                trig[:38],
                "启用" if not x.get("disabled") else "禁用",
                RISK_TEXT.get(x.get("risk", ""), "?"),
                x.get("why", ""),
            ]
            for c, text in enumerate(cells):
                it = QTableWidgetItem(str(text))
                if c == 5:
                    it.setForeground(Qt.GlobalColor.black)
                    color = RISK_COLOR.get(x.get("risk", ""), theme.TEXT)
                    it.setData(Qt.ItemDataRole.ForegroundRole, None)
                    from PyQt6.QtGui import QBrush, QColor
                    it.setForeground(QBrush(QColor(color)))
                it.setData(Qt.ItemDataRole.UserRole, x)
                self.table.setItem(i, c, it)
            self.table.setRowHeight(i, 30)

    def _apply_filter(self) -> None:
        self._fill()

    # ------------------------------------------------------------ 选择

    def _sel_item(self) -> dict | None:
        r = self.table.currentRow()
        if r < 0:
            return None
        it = self.table.item(r, 0)
        if not it:
            return None
        d = it.data(Qt.ItemDataRole.UserRole)
        return d if isinstance(d, dict) else None

    def _on_select(self) -> None:
        x = self._sel_item()
        has = x is not None
        is_task = has and x.get("kind") not in ("registry", "startup_folder")
        for b in (self.b_run, self.b_stop, self.b_toggle):
            b.setEnabled(bool(is_task))
        self.b_fix1.setEnabled(bool(has and x.get("can_fix")))
        self.b_open.setEnabled(bool(has))
        if has:
            self.lbl_sel.setText(f"已选：{x.get('name')}　|　{x.get('why', '')}")

    # ------------------------------------------------------------ 动作

    def _act_single(self, fn, tag: str) -> None:
        x = self._sel_item()
        if not x:
            return
        self.lbl_sel.setText(f"正在处理：{x.get('name')} …")
        for b in (self.b_run, self.b_stop, self.b_toggle, self.b_fix1):
            b.setEnabled(False)
        w = _Act(fn, x, tag, self)
        w.done.connect(self._act_done)
        w.start()
        self._a = w

    def _act_done(self, ok: bool, msg: str, tag: str) -> None:
        self.lbl_sel.setText(("完成：" if ok else "失败：") + msg)
        self.refresh()

    def _toggle(self) -> None:
        x = self._sel_item()
        if not x:
            return
        want = bool(x.get("disabled"))
        self.lbl_sel.setText(("正在启用…" if want else "正在禁用…") + str(x.get("name")))
        w = _Act(lambda it: nowin.set_enabled(it, want), x, "toggle", self)
        w.done.connect(self._act_done)
        w.start()
        self._a = w

    def _fix_all(self) -> None:
        bad = [x for x in self._items if x.get("risk", "").startswith("risk") and x.get("can_fix")]
        if not bad:
            QMessageBox.information(self, "无需处理", "当前没有需要改造的启动项。")
            return
        names = "\n".join("· " + b.get("name", "") for b in bad[:12])
        more = f"\n… 另有 {len(bad) - 12} 项" if len(bad) > 12 else ""
        ok = QMessageBox.question(
            self, "确认改造",
            f"将对 {len(bad)} 个启动项做「只换拉起方式」的改造：\n\n{names}{more}\n\n"
            "改的是什么：把「任务调度器直接拉起控制台程序」换成「wscript 以 SW_HIDE 拉起」。\n"
            "不改什么：不改程序、不改参数、不改触发时间、不停任何正在跑的服务。\n"
            "每项改前都会存一份 XML 备份，可一键还原。")
        if ok != QMessageBox.StandardButton.Yes:
            return
        self.lbl_sel.setText(f"正在改造 {len(bad)} 项…")
        w = _Act(lambda _it: self._fix_batch(bad), {}, "fixall", self)
        w.done.connect(self._act_done)
        w.start()
        self._a = w

    def _fix_batch(self, bad: list) -> tuple[bool, str]:
        ok_n, fails = 0, []
        for b in bad:
            try:
                ok, msg = nowin.fix_nowin(b)
            except Exception as exc:  # noqa: BLE001
                ok, msg = False, f"{type(exc).__name__}: {exc}"
            if ok:
                ok_n += 1
            else:
                fails.append(f"{b.get('name')}：{msg}")
        if fails:
            return False, f"成功 {ok_n} 项，失败 {len(fails)} 项 —— {fails[0][:200]}"
        return True, f"已改造 {ok_n} 项，全部改为后台静默（备份在 data/_bak-无窗改造）"

    def _open_loc(self) -> None:
        x = self._sel_item()
        if not x:
            return
        p = nowin.target_path(x)
        if not p or not os.path.isdir(p):
            QMessageBox.information(self, "找不到位置", "这一项没有可打开的本机目录。")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(p))
