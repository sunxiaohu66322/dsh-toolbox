"""DSH 监控页 —— 把原 9190 网页控制台的功能原样搬进本程序。

功能对照（与网页版逐项一致）：
  ▶ 开始监控 / ■ 停止监控 / ⬇ 导出诊断包 —— 三个动作走 app/dshwatch.py
  实时状态：监控时长 · 事件条数 · 内存采样行 · 告警数 · watchId 等元信息
  监控日志（最近 60 行）· 关键事件（进程出现/退出/告警）
  已导出的诊断包列表（可直接打开所在目录）

与网页版的唯一差别：没有「关闭控制台」——本页是主程序里的一个页面，
关掉它不影响正在跑的监控器（监控器是独立进程，本来就不依赖界面）。
"""
from __future__ import annotations

import os
import time

from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel,
                             QPlainTextEdit, QPushButton, QScrollArea,
                             QVBoxLayout, QWidget)

from .. import dshwatch
from . import theme, widgets


class _Worker(QThread):
    """把可能长达十余秒的动作（启动确认、导出）挪出 UI 线程。

    主线程做这些 = 窗口整段不重绘，用户看到的就是「点了没反应、卡死」。
    """

    done = pyqtSignal(bool, str, str)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:  # noqa: D102
        try:
            ok, msg = self._fn()
        except Exception as exc:  # 任何异常都要显示出来，不许静默
            ok, msg = False, f"执行出错：{type(exc).__name__}: {exc}"
        extra = ""
        if not ok or "诊断包" in str(msg):
            extra = str(msg)
        self.done.emit(bool(ok), str(msg), extra)


def _fmt_age(s) -> str:
    if s is None:
        return "—"
    if s < 60:
        return f"{int(s)} 秒"
    if s < 3600:
        return f"{int(s // 60)} 分 {int(s % 60)} 秒"
    return f"{int(s // 3600)} 时 {int((s % 3600) // 60)} 分"


class WatchPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._busy = False
        self._last: dict = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        head = QWidget()
        hb = QVBoxLayout(head)
        hb.setContentsMargins(20, 16, 20, 10)
        hb.setSpacing(6)
        t = QLabel("DSH 异常监控")
        t.setObjectName("PageTitle")
        hb.addWidget(t)
        sub = QLabel("只读监控 · 不碰 DSH · 不重启 · 不终止任何进程　|　"
                     "原 9190 网页控制台的功能，现已内置在本程序里")
        sub.setObjectName("Hint")
        sub.setWordWrap(True)
        hb.addWidget(sub)
        lay.addWidget(head)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(20, 4, 20, 16)
        bl.setSpacing(10)

        # 状态灯
        c_state, l_state = widgets.card(padding=14, spacing=6)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.dot = widgets.Dot(theme.GRAY, 14)
        row.addWidget(self.dot, 0, Qt.AlignmentFlag.AlignVCenter)
        self.lbl_state = QLabel("读取中…")
        self.lbl_state.setObjectName("SectionTitle")
        row.addWidget(self.lbl_state, 1)
        self.lbl_watchid = QLabel("")
        self.lbl_watchid.setObjectName("Hint")
        self.lbl_watchid.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        row.addWidget(self.lbl_watchid, 0)
        l_state.addLayout(row)
        self.lbl_meta = QLabel("")
        self.lbl_meta.setObjectName("Hint")
        self.lbl_meta.setWordWrap(True)
        l_state.addWidget(self.lbl_meta)
        bl.addWidget(c_state)

        # 操作
        c_act, l_act = widgets.card(padding=14, spacing=8)
        ha = QLabel("操作")
        ha.setObjectName("SectionTitle")
        l_act.addWidget(ha)
        brow = QHBoxLayout()
        brow.setSpacing(10)
        self.b_start = QPushButton("▶ 开始监控")
        self.b_start.setObjectName("Primary")
        self.b_start.setMinimumHeight(40)
        self.b_start.clicked.connect(self._start)
        self.b_stop = QPushButton("■ 停止监控")
        self.b_stop.setMinimumHeight(40)
        self.b_stop.clicked.connect(self._stop)
        self.b_export = QPushButton("⬇ 导出诊断包")
        self.b_export.setMinimumHeight(40)
        self.b_export.clicked.connect(self._export)
        self.b_reload = QPushButton("刷新")
        self.b_reload.setObjectName("Ghost")
        self.b_reload.setMinimumHeight(40)
        self.b_reload.clicked.connect(self.refresh)
        for b in (self.b_start, self.b_stop, self.b_export, self.b_reload):
            brow.addWidget(b, 1)
        l_act.addLayout(brow)
        self.hint = QLabel("每次启动 DSH 前点「开始监控」，闪退后点「导出诊断包」。")
        self.hint.setObjectName("Hint")
        self.hint.setWordWrap(True)
        l_act.addWidget(self.hint)
        bl.addWidget(c_act)

        # 统计
        c_stat, l_stat = widgets.card(padding=14, spacing=8)
        hs = QLabel("实时状态")
        hs.setObjectName("SectionTitle")
        l_stat.addWidget(hs)
        grid = QGridLayout()
        grid.setSpacing(8)
        self.stats: dict[str, QLabel] = {}
        for i, (key, label) in enumerate((("run", "监控时长"), ("ev", "事件条数"),
                                          ("csv", "内存采样行"), ("alert", "告警"))):
            cell = QFrame()
            cell.setObjectName("Card")
            cl = QVBoxLayout(cell)
            cl.setContentsMargins(12, 9, 12, 9)
            cl.setSpacing(2)
            lab = QLabel(label)
            lab.setObjectName("StatLabel")
            val = QLabel("—")
            val.setObjectName("StatValue")
            cl.addWidget(lab)
            cl.addWidget(val)
            grid.addWidget(cell, 0, i)
            self.stats[key] = val
        l_stat.addLayout(grid)
        self.lbl_meta2 = QLabel("")
        self.lbl_meta2.setObjectName("Hint")
        self.lbl_meta2.setWordWrap(True)
        self.lbl_meta2.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        l_stat.addWidget(self.lbl_meta2)
        bl.addWidget(c_stat)

        # 日志
        c_log, l_log = widgets.card(padding=14, spacing=6)
        hl = QLabel("监控日志（最近 60 行 · 每 3 秒刷新）")
        hl.setObjectName("SectionTitle")
        l_log.addWidget(hl)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setObjectName("Mono")
        self.log.setMaximumBlockCount(200)
        self.log.setFixedHeight(210)
        l_log.addWidget(self.log)
        bl.addWidget(c_log)

        # 事件
        c_ev, l_ev = widgets.card(padding=14, spacing=6)
        he = QLabel("关键事件（进程出现 / 退出 / 告警）")
        he.setObjectName("SectionTitle")
        l_ev.addWidget(he)
        self.ev = QPlainTextEdit()
        self.ev.setReadOnly(True)
        self.ev.setObjectName("Mono")
        self.ev.setFixedHeight(150)
        l_ev.addWidget(self.ev)
        bl.addWidget(c_ev)

        # 导出包
        c_zip, l_zip = widgets.card(padding=14, spacing=6)
        hz = QLabel("已导出的诊断包")
        hz.setObjectName("SectionTitle")
        l_zip.addWidget(hz)
        self.zip_box = QVBoxLayout()
        self.zip_box.setSpacing(5)
        l_zip.addLayout(self.zip_box)
        brow2 = QHBoxLayout()
        b_dir = QPushButton("打开导出目录")
        b_dir.setObjectName("Ghost")
        b_dir.clicked.connect(self._open_dir)
        brow2.addWidget(b_dir)
        brow2.addStretch(1)
        l_zip.addLayout(brow2)
        note = QLabel("ZIP 已脱敏（Bearer / sk- / ghp_ / password / cookie 全部替换为 [REDACTED]）。"
                      "把最新的那个交回分析即可。")
        note.setObjectName("Hint")
        note.setWordWrap(True)
        l_zip.addWidget(note)
        bl.addWidget(c_zip)
        bl.addStretch(1)

        scroll.setWidget(body)
        lay.addWidget(scroll, 1)

        # 只在页面可见时刷新（不可见时不打扰、不占 CPU）
        self._timer = QTimer(self)
        self._timer.setInterval(3000)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    # ---------------------------------------------------------------- 交互
    def _tick(self) -> None:
        if self.isVisible() and not self._busy:
            self.refresh()

    def _set_hint(self, msg: str, ok=None) -> None:
        color = theme.TEXT_WEAK if ok is None else (theme.ACCENT if ok else theme.DANGER)
        self.hint.setText(msg)
        self.hint.setStyleSheet(f"color:{color};font-size:12px;")

    # 动作一律丢后台线程跑。
    # 为什么：start 要等最多 14 秒确认「真的起来了」，导出要跑十几秒 PowerShell。
    # 在主线程做这些 = 窗口整段不刷新，主人看到的就是「点了没反应」。
    def _run_async(self, fn, busy_text: str) -> None:
        if self._busy:
            return
        self._set_busy(True)
        self._set_hint(busy_text)
        self._worker = _Worker(fn, self)
        self._worker.done.connect(self._on_done)
        self._worker.start()

    def _on_done(self, ok: bool, msg: str, extra: str) -> None:
        self._set_busy(False)
        self._set_hint(msg, bool(ok))
        if extra and hasattr(self, "log"):
            self.log.setPlainText(extra)
        self.refresh()

    def _start(self) -> None:
        self._run_async(dshwatch.start_monitor, "正在启动监控…（最多等 14 秒确认它真的在跑）")

    def _stop(self) -> None:
        if not self.confirm("停止监控？\n\n这只停掉取证监控器本身，不会影响 DSH。"):
            return
        self._run_async(dshwatch.stop_monitor, "正在停止监控…")

    def _export(self) -> None:
        self._run_async(dshwatch.export_bundle, "正在导出诊断包…（十几秒，别关窗口）")

    def _open_dir(self) -> None:
        try:
            dshwatch.EXPORTS.mkdir(parents=True, exist_ok=True)
            os.startfile(str(dshwatch.EXPORTS))  # noqa: S606
        except Exception as e:
            self._set_hint(f"打不开目录：{e}", False)

    def _set_busy(self, b: bool) -> None:
        self._busy = b
        for b_ in (self.b_start, self.b_stop, self.b_export):
            b_.setEnabled(not b)

    def confirm(self, msg: str) -> bool:
        from PyQt6.QtWidgets import QMessageBox
        ret = QMessageBox.question(
            self, "确认", msg,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        return ret == QMessageBox.StandardButton.Yes

    # ---------------------------------------------------------------- 刷新
    def refresh(self) -> None:
        try:
            st = dshwatch.status()
        except Exception as e:
            self.lbl_state.setText("读取监控状态失败")
            self._set_hint(f"读取失败：{e}", False)
            return
        self._last = st

        if not st.get("available"):
            self.dot.set_color(theme.WARN)
            self.lbl_state.setText("这台机器上没有监控脚本")
            self.lbl_state.setStyleSheet(f"color:{theme.WARN};")
            self._set_hint(st.get("unavailable_reason") or "缺少 Watch-DSH.ps1", False)
            for b in (self.b_start, self.b_stop, self.b_export):
                b.setEnabled(False)
            return

        run = bool(st.get("running"))
        self.dot.set_color(theme.ACCENT if run else theme.GRAY)
        self.lbl_state.setText("监控中" if run else "已停止")
        self.lbl_state.setStyleSheet(f"color:{theme.ACCENT if run else theme.TEXT_WEAK};")
        wid = st.get("watchId")
        self.lbl_watchid.setText(f"watchId={wid}" if wid else "尚无监控记录")

        self.stats["run"].setText(_fmt_age(st.get("runSeconds")) if run else "—")
        self.stats["ev"].setText(str(st.get("eventCount", 0)))
        self.stats["csv"].setText(str(st.get("csvRows", 0)))
        al = int(st.get("alertCount") or 0)
        self.stats["alert"].setText(str(al))
        self.stats["alert"].setStyleSheet(f"color:{theme.WARN if al else theme.TEXT};")

        rows = st.get("meta") or []
        self.lbl_meta2.setText("　·　".join(f"{k}：{v}" for k, v in rows) if rows else "还没有元信息")
        self.lbl_meta.setText(f"监控目录：{st.get('base')}　|　"
                              f"最新日志：{st.get('logName') or '（还没有）'}")

        self.b_start.setEnabled(not run and not self._busy)
        self.b_stop.setEnabled(run and not self._busy)

        if not self.log.hasFocus():
            self.log.setPlainText("\n".join(st.get("logTail") or []) or "（暂无日志）")
        if not self.ev.hasFocus():
            self.ev.setPlainText("\n".join(st.get("evTail") or []) or "（暂无事件）")

        while self.zip_box.count():
            it = self.zip_box.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        zips = st.get("zips") or []
        if not zips:
            lab = QLabel("还没有导出过。点「导出诊断包」生成。")
            lab.setObjectName("Hint")
            self.zip_box.addWidget(lab)
        for z in zips[:8]:
            r = QHBoxLayout()
            r.setSpacing(6)
            name = QPushButton(z["name"])
            name.setObjectName("Ghost")
            name.setToolTip("打开所在目录")
            name.clicked.connect(lambda _c=False, p=z["path"]: self._open_zip(p))
            meta = QLabel(f"{z['size']} · {z['time']}")
            meta.setObjectName("Hint")
            r.addWidget(name, 1)
            r.addWidget(meta, 0)
            holder = QWidget()
            holder.setLayout(r)
            self.zip_box.addWidget(holder)

    def _open_zip(self, path: str) -> None:
        """打开导出包所在目录并尽量选中该文件（explorer /select 需要绝对路径）。"""
        try:
            import subprocess
            p = str(path)
            if os.path.exists(p):
                subprocess.Popen(["explorer", "/select,", p],
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            else:
                os.startfile(str(dshwatch.EXPORTS))  # noqa: S606
        except Exception as e:
            self._set_hint(f"打不开：{e}", False)

