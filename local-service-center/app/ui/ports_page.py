"""端口台账页 —— 防端口冲突：新建服务之前，先在这里看一眼。

为什么单独一页，而不并进「本机服务」：
  · 本机服务回答的是「这个服务现在怎么样」；
  · 端口台账回答的是「这个端口归谁、空不空、有没有撞车」—— 是建东西之前的检查，
    不是建好之后的监控。混在一起看，就得在一百多行里自己找「哪些口是空的」。
"""
from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QGuiApplication
from PyQt6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView,
                             QLabel, QLineEdit, QMessageBox, QPushButton,
                             QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import ports as P
from .. import scanner, store
from . import theme, widgets


def _color(key: str) -> str:
    return getattr(theme, key, theme.GRAY)


class PortsPage(QWidget):
    """端口台账：登记 × 预留 × 实监听，三张表对一遍。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: list[dict] = []

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.setSpacing(10)

        head = QHBoxLayout()
        box = QVBoxLayout()
        box.setSpacing(1)
        t = QLabel("端口台账")
        t.setObjectName("PageTitle")
        self.sub = QLabel("新建服务前先看这里：哪个口归谁、哪些口空着、有没有撞车")
        self.sub.setObjectName("PageSub")
        box.addWidget(t)
        box.addWidget(self.sub)
        head.addLayout(box, 1)
        b_free = QPushButton("推荐空闲端口")
        b_free.clicked.connect(self._recommend)
        head.addWidget(b_free)
        b_ref = QPushButton("刷新")
        b_ref.setObjectName("Primary")
        b_ref.clicked.connect(self.reload)
        head.addWidget(b_ref)
        lay.addLayout(head)

        srow = QHBoxLayout()
        srow.setSpacing(10)
        self.c_ok = widgets.StatCard("登记 + 在听", "—", theme.ACCENT)
        self.c_auto = widgets.StatCard("在听但没登记", "—", theme.PURPLE, "野端口，最该留意")
        self.c_rsv = widgets.StatCard("已预留", "—", theme.INFO, "给还没建的服务留着")
        self.c_bad = widgets.StatCard("撞车 / 写重", "—", theme.DANGER, "预留被占 或 同口两条登记")
        for c in (self.c_ok, self.c_auto, self.c_rsv, self.c_bad):
            srow.addWidget(c, 1)
        lay.addLayout(srow)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.filter = QComboBox()
        self.filter.addItems(["全部", "只看空位", "只看撞车", "只看野端口", "只看登记了没在听"])
        self.filter.currentTextChanged.connect(lambda _t: self._fill())
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜端口号 / 名称 / 进程…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t: self._fill())
        self.count_label = QLabel("")
        self.count_label.setObjectName("Tiny")
        bar.addWidget(self.filter, 0)
        bar.addWidget(self.search, 1)
        bar.addWidget(self.count_label, 0)
        lay.addLayout(bar)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["端口", "状态", "归属", "进程 / PID", "备注"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(0, 80)
        self.table.setColumnWidth(1, 190)
        lay.addWidget(self.table, 1)

        # 预留：新服务还没建，先把口占住
        rrow = QHBoxLayout()
        rrow.setSpacing(8)
        lr = QLabel("预留端口")
        lr.setObjectName("MiniTitle")
        self.ed_port = QLineEdit()
        self.ed_port.setPlaceholderText("端口，如 9130")
        self.ed_port.setMaximumWidth(120)
        self.ed_name = QLineEdit()
        self.ed_name.setPlaceholderText("留给谁 / 项目名")
        self.ed_name.setMaximumWidth(220)
        self.ed_note = QLineEdit()
        self.ed_note.setPlaceholderText("备注（可空）")
        b_add = QPushButton("占住这个口")
        b_add.setObjectName("Primary")
        b_add.clicked.connect(self._reserve)
        b_del = QPushButton("取消选中行的预留")
        b_del.setObjectName("Ghost")
        b_del.clicked.connect(self._release)
        rrow.addWidget(lr, 0)
        rrow.addWidget(self.ed_port, 0)
        rrow.addWidget(self.ed_name, 0)
        rrow.addWidget(self.ed_note, 1)
        rrow.addWidget(b_add, 0)
        rrow.addWidget(b_del, 0)
        lay.addLayout(rrow)

        self.hint = QLabel("")
        self.hint.setObjectName("Tiny")
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)

    # ------------------------------------------------------------ 数据
    def reload(self) -> None:
        try:
            registry = store.load_registry()
        except Exception:
            registry = []
        try:
            listeners = scanner.collect_listeners()
        except Exception:
            listeners = []
        self._rows = P.table(registry, listeners, P.load_reserved())
        st = P.summary(self._rows)
        self.c_ok.set_value(st["ok"])
        self.c_auto.set_value(st["auto"], "不是从这台机器启停的，或没登记")
        self.c_rsv.set_value(st["reserved"] + st["busy"])
        self.c_bad.set_value(st["busy"] + st["conflict"],
                             f"预留被占 {st['busy']} · 同口两条登记 {st['conflict']}")
        self._fill()

    def _visible(self) -> list[dict]:
        mode = self.filter.currentText()
        q = (self.search.text() or "").strip().lower()
        out = []
        for r in self._rows:
            if mode == "只看空位" and r["state"] != "reserved":
                continue
            if mode == "只看撞车" and r["state"] not in ("busy", "conflict"):
                continue
            if mode == "只看野端口" and r["state"] != "auto":
                continue
            if mode == "只看登记了没在听" and r["state"] != "down":
                continue
            if q and q not in f"{r['port']} {r['owner']} {r['proc']} {r['note']}".lower():
                continue
            out.append(r)
        return out

    def _fill(self) -> None:
        rows = self._visible()
        self.table.setRowCount(0)
        for r in rows:
            i = self.table.rowCount()
            self.table.insertRow(i)
            col = QColor(_color(r["color_key"]))
            cells = [
                str(r["port"]),
                r["state_text"],
                r["owner"],
                (f"{r['proc']} / {r['pid']}" if r["proc"] else "—"),
                r["note"] or "",
            ]
            for c, text in enumerate(cells):
                it = QTableWidgetItem(text)
                if c in (0, 1):
                    it.setForeground(col)
                self.table.setItem(i, c, it)
            self.table.setRowHeight(i, 26)
        self.count_label.setText(f"显示 {len(rows)} / {len(self._rows)} 条")

    # ------------------------------------------------------------ 动作
    def _reserve(self) -> None:
        raw = (self.ed_port.text() or "").strip()
        if not raw.isdigit():
            self.hint.setText("端口要填数字，比如 9130。")
            return
        port = int(raw)
        busy = [r for r in self._rows if r["port"] == port]
        if busy and busy[0]["state"] in ("ok", "auto", "busy", "conflict"):
            box = QMessageBox(self)
            box.setWindowTitle("这个口现在有人用")
            box.setText(f"{port} 当前状态：{busy[0]['state_text']}")
            box.setInformativeText(f"占用者：{busy[0]['proc'] or busy[0]['owner']}\n"
                                   "仍然要预留的话，它只是记在台账上，不会把别人赶走。")
            box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            box.setDefaultButton(QMessageBox.StandardButton.No)
            if box.exec() != QMessageBox.StandardButton.Yes:
                return
        ok, msg = P.reserve(port, self.ed_name.text(), self.ed_note.text())
        self.hint.setText(msg)
        if ok:
            self.ed_port.clear()
            self.ed_name.clear()
            self.ed_note.clear()
            self.reload()

    def _release(self) -> None:
        row = self.table.currentRow()
        if row < 0:
            self.hint.setText("先在表里选一行。")
            return
        item = self.table.item(row, 0)
        if not item:
            return
        try:
            port = int(item.text())
        except Exception:
            return
        if not any(r["port"] == port for r in P.load_reserved()):
            self.hint.setText(f"{port} 不是预留的口，没什么可取消的。")
            return
        self.hint.setText(P.release(port)[1])
        self.reload()

    def _recommend(self) -> None:
        taken = {int(r["port"]) for r in store.load_registry() if r.get("port")}
        taken |= {int(r["port"]) for r in P.load_reserved()}
        segs = []
        for lo, hi in ((9100, 9399), (18000, 18999)):
            segs.extend(scanner.free_port_ranges(lo, hi, taken))
        if not segs:
            QMessageBox.information(self, "空闲端口", "这两段里没有空着的端口了。")
            return
        labels = [f"{s}–{e}" if e > s else str(s) for s, e in segs]
        text = "　".join(labels[:12])
        self.hint.setText(f"空着的端口段（登记与预留都已排除）：{text}"
                          + ("　…" if len(labels) > 12 else ""))
        QGuiApplication.clipboard().setText("\n".join(labels))
        self.sub.setText(f"空闲端口段已复制到剪贴板 · 共 {sum(e - s + 1 for s, e in segs)} 个")
