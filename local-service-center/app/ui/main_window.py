"""主窗口：左侧导航 + 中间服务列表 + 右侧详情操作区（仿微信电脑版结构）。"""
from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

from PyQt6.QtCore import QSize, Qt, QThread, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QDesktopServices, QGuiApplication, QIcon
from PyQt6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDoubleSpinBox,
                             QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                             QListWidget, QListWidgetItem, QMainWindow, QMenu,
                             QMessageBox, QPlainTextEdit, QPushButton, QScrollArea,
                             QSizePolicy, QSpinBox, QSplitter, QStackedWidget,
                             QStatusBar, QSystemTrayIcon, QTableWidget,
                             QTableWidgetItem, QVBoxLayout, QWidget)

from .. import control, domains, paths, scanner, store
from . import dialogs, theme, widgets
from .asset_page import AssetPage
from .notify_page import NotifyPage
from .ports_page import PortsPage
from .watch_page import WatchPage
from .domains_page import DomainsPage
from .github_page import GithubPage
from .nowin_page import NowinPage

NAV = [
    ("overview", "总览", "home"),
    ("services", "本机服务", "list"),
    ("domains", "公网域名", "link"),
    ("nowin", "启动项无窗", "play"),
    ("watch", "DSH 监控", "gear"),
    ("notify", "通知开关", "mail"),
    ("assets", "资产台账", "archive"),
    ("ports", "端口台账", "sliders"),
    ("github", "GitHub 上传", "globe"),
    ("registry", "服务登记", "plus"),
    ("diagnose", "异常诊断", "warn"),
    ("quick", "快速访问", "globe"),
    ("settings", "设置", "gear"),
]


# ---------------------------------------------------------------- 故障判定
# 「没在跑」≠「出故障」：按需启动的服务（调试台、工具类）退出属正常状态。
def _expect_running(rec) -> bool:
    """该服务是否期望常驻。缺字段时按常驻处理（保守）。"""
    if not rec:
        return True
    return bool(rec.get("expect_running", True))


def _is_problem(status: str, rec) -> bool:
    """是否算真故障：unhealthy（端口在但检查失败）一定算；
    exited / stopped 只有「期望常驻」时才算。"""
    if status == "unhealthy":
        return True
    if status in ("exited", "stopped"):
        return _expect_running(rec)
    return False


def _rank(status: str, rec) -> int:
    """列表排位：真故障最前，其次健康，按需启动的已退出沉到后面。"""
    if _is_problem(status, rec):
        return 0 if status == "unhealthy" else 1
    if status in ("exited", "stopped"):
        return 8
    return {"healthy": 2, "listening": 3, "monitor_only": 4,
            "discovered": 5, "unknown": 6}.get(status, 9)


# ---------------------------------------------------------------- 后台线程
class MonitorThread(QThread):
    snapshot_ready = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._pause = threading.Event()
        self.interval = 15.0
        self.manual_next = False

    def run(self) -> None:
        while not self._stop.is_set():
            if not self._pause.is_set():
                manual = self.manual_next
                self.manual_next = False
                snap = None
                try:
                    snap = scanner.scan(store.load_registry(), store.load_settings(), manual)
                except Exception as e:  # 扫描失败不能把线程带走
                    store.applog(f"扫描失败：{type(e).__name__}: {e}")
                if snap is not None and not self._stop.is_set():
                    self.snapshot_ready.emit(snap)
            self._wake.wait(max(3.0, float(self.interval)))
            self._wake.clear()

    def wake(self, manual: bool = False) -> None:
        if manual:
            self.manual_next = True
        self._wake.set()

    def set_paused(self, paused: bool) -> None:
        if paused:
            self._pause.set()
        else:
            self._pause.clear()
            self._wake.set()

    @property
    def paused(self) -> bool:
        return self._pause.is_set()

    def shutdown(self) -> None:
        self._stop.set()
        self._wake.set()


class ActionThread(QThread):
    done = pyqtSignal(object)

    def __init__(self, fn, label: str = "操作", parent=None):
        super().__init__(parent)
        self.fn = fn
        self.label = label

    def run(self) -> None:
        try:
            result = self.fn()
        except control.SafetyError as e:
            result = control.OpResult(ok=False, action=self.label, service="", error=str(e))
        except Exception as e:
            result = control.OpResult(ok=False, action=self.label, service="",
                                      error=f"{type(e).__name__}: {e}")
        self.done.emit(result)


# ---------------------------------------------------------------- 主窗口
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{paths.APP_NAME}  v{paths.APP_VERSION}")
        self.resize(1300, 840)
        self.setMinimumSize(1080, 700)

        self.settings = store.load_settings()
        self.assets = {}
        try:
            from . import icon as icon_mod
            self.assets = icon_mod.ensure_assets()
            if self.assets.get("png"):
                self.setWindowIcon(QIcon(self.assets["png"]))
        except Exception:
            pass

        self.snap = scanner.Snapshot()
        self._rows: dict[str, dict] = {}
        self._current_id: str | None = None
        self._signature = ""
        self._workers: list[ActionThread] = []
        self._last_bad: set[str] = set()
        self._recover_times: dict[str, list[float]] = {}
        self._busy = False
        self._filter = "全部"

        self._build_ui()
        self._init_tray()
        self._start_monitor()

    # ------------------------------------------------------------ 界面骨架
    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ---- 左侧导航
        side = QWidget()
        side.setObjectName("Sidebar")
        side.setFixedWidth(200)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(12, 16, 12, 12)
        sl.setSpacing(4)

        brand = QHBoxLayout()
        brand.setSpacing(8)
        logo = QLabel()
        if self.assets.get("png"):
            logo.setPixmap(QIcon(self.assets["png"]).pixmap(28, 28))
        brand.addWidget(logo, 0)
        btxt = QVBoxLayout()
        btxt.setSpacing(0)
        b1 = QLabel("服务控制中心")
        b1.setObjectName("Brand")
        b2 = QLabel("本机 · 只在本机运行")
        b2.setObjectName("BrandSub")
        btxt.addWidget(b1)
        btxt.addWidget(b2)
        brand.addLayout(btxt, 1)
        sl.addLayout(brand)
        sl.addSpacing(14)

        self.nav_buttons: dict[str, QPushButton] = {}
        for key, label, ico in NAV:
            btn = QPushButton("  " + label)
            btn.setObjectName("NavBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setIcon(widgets.icon(ico, "#aeb5be", 19))
            btn.setIconSize(QSize(19, 19))
            btn.setMinimumHeight(38)
            btn.clicked.connect(lambda _c=False, k=key: self.goto(k))
            self.nav_buttons[key] = btn
            sl.addWidget(btn)
        sl.addStretch(1)

        self.side_status = QLabel("正在扫描…")
        self.side_status.setObjectName("SideFoot")
        self.side_status.setWordWrap(True)
        sl.addWidget(self.side_status)

        self.btn_pause = QPushButton("暂停监控")
        self.btn_pause.setObjectName("Ghost")
        self.btn_pause.setStyleSheet("color:#b7bdc6;")
        self.btn_pause.clicked.connect(self.toggle_pause)
        sl.addWidget(self.btn_pause)
        outer.addWidget(side)

        # ---- 右侧页面容器
        self.stack = QStackedWidget()
        self.pages: dict[str, QWidget] = {
            "overview": self._page_overview(),
            "services": self._page_services(),
            "domains": DomainsPage(self),
            "nowin": NowinPage(self),
            "watch": WatchPage(self),
            "notify": NotifyPage(self),
            "assets": AssetPage(self),
            "ports": PortsPage(self),
            "github": GithubPage(self),
            "registry": self._page_registry(),
            "diagnose": self._page_diagnose(),
            "quick": self._page_quick(),
            "settings": self._page_settings(),
        }
        for key, _l, _i in NAV:
            self.stack.addWidget(self.pages[key])
        # 资产台账里「对应的本机服务」→ 跳到这一页并按端口搜索
        try:
            self.pages["assets"].on_open_service = self._jump_to_service
        except Exception:
            pass
        outer.addWidget(self.stack, 1)

        sb = QStatusBar()
        sb.setStyleSheet(f"background:{theme.CARD_BG}; border-top:1px solid {theme.BORDER}; color:{theme.TEXT_SUB};")
        self.setStatusBar(sb)
        self.status_label = QLabel("就绪")
        sb.addWidget(self.status_label, 1)
        self.scan_label = QLabel("")
        sb.addPermanentWidget(self.scan_label)
        self.goto("overview")

    # ------------------------------------------------------------ 通用小件
    def _header(self, title: str, sub: str = "") -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(10)
        box = QVBoxLayout()
        box.setSpacing(1)
        t = QLabel(title)
        t.setObjectName("PageTitle")
        box.addWidget(t)
        if sub:
            s = QLabel(sub)
            s.setObjectName("PageSub")
            box.addWidget(s)
        row.addLayout(box, 1)
        return row

    def _page(self) -> tuple[QWidget, QVBoxLayout]:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.setSpacing(12)
        return w, lay

    def goto(self, key: str) -> None:
        idx = [k for k, _l, _i in NAV].index(key)
        self.stack.setCurrentIndex(idx)
        for k, btn in self.nav_buttons.items():
            btn.setChecked(k == key)
        if key == "diagnose":
            self._refresh_diagnose()
        elif key == "registry":
            self._refresh_registry_table()
        elif key == "quick":
            self._refresh_quick()
        elif key == "assets":
            self.pages["assets"].reload()
        elif key == "ports":
            self.pages["ports"].reload()
        elif key == "notify":
            self.pages["notify"].refresh()
        elif key == "domains":
            self.pages["domains"].reload()
        elif key == "github":
            self.pages["github"].reload()

    def _jump_to_service(self, svc: dict) -> None:
        """资产台账 →「本机服务」：按端口优先、其次名称，搜索并切过去。"""
        term = str((svc or {}).get("port") or "") or str((svc or {}).get("name") or "")
        try:
            self.search.setText(term)
        except Exception:
            pass
        self.goto("services")
        self.status_label.setText(f"已跳到本机服务，按「{term}」筛选")

    # ------------------------------------------------------------ 总览
    def _page_overview(self) -> QWidget:
        w, lay = self._page()
        head = self._header("总览", "所有数据都来自本机实时扫描，不联网")
        btn_scan = QPushButton("一键刷新")
        btn_scan.setObjectName("Primary")
        btn_scan.clicked.connect(lambda: self.monitor.wake(False))
        btn_full = QPushButton("全量扫描")
        btn_full.setToolTip("重新探测所有端口的网页标题（较慢，约 2~5 秒）")
        btn_full.clicked.connect(lambda: self.monitor.wake(True))
        head.addWidget(btn_full)
        head.addWidget(btn_scan)
        lay.addLayout(head)

        row1 = QHBoxLayout()
        row1.setSpacing(10)
        self.card_running = widgets.StatCard("运行中的服务", "—", theme.ACCENT, "端口正在监听")
        self.card_ok = widgets.StatCard("正常", "—", theme.ACCENT, "含未配健康检查的")
        self.card_bad = widgets.StatCard("异常", "—", theme.DANGER, "端口在但健康检查失败")
        self.card_stop = widgets.StatCard("已停止", "—", theme.GRAY, "登记了但没在跑")
        for c in (self.card_running, self.card_ok, self.card_bad, self.card_stop):
            row1.addWidget(c, 1)
        lay.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(10)
        self.card_ports = widgets.StatCard("监听端口数", "—", theme.INFO, "本机 TCP LISTEN")
        self.card_disc = widgets.StatCard("自动发现", "—", theme.PURPLE, "在跑但没登记的服务")
        self.card_sys = widgets.StatCard("系统端口", "—", theme.GRAY, "svchost 等系统进程占用")
        self.card_unmanaged = widgets.StatCard("仅监控", "—", theme.WARN, "没有配置启停方式")
        for c in (self.card_ports, self.card_disc, self.card_sys, self.card_unmanaged):
            row2.addWidget(c, 1)
        lay.addLayout(row2)

        body = QSplitter(Qt.Orientation.Horizontal)
        bad_card, bl = widgets.card(padding=14, spacing=8)
        t1 = QLabel("最近的异常")
        t1.setObjectName("SectionTitle")
        bl.addWidget(t1)
        self.bad_box = QVBoxLayout()
        self.bad_box.setSpacing(4)
        bl.addLayout(self.bad_box)
        bl.addStretch(1)
        bad_card.setMinimumWidth(360)
        body.addWidget(bad_card)

        op_card, ol = widgets.card(padding=14, spacing=8)
        t2 = QLabel("最近执行的启动 / 停止 / 重启")
        t2.setObjectName("SectionTitle")
        ol.addWidget(t2)
        self.op_box = QVBoxLayout()
        self.op_box.setSpacing(4)
        ol.addLayout(self.op_box)
        ol.addStretch(1)
        body.addWidget(op_card)
        body.setSizes([420, 560])
        lay.addWidget(body, 1)
        return w

    def _fill_recent(self) -> None:
        while self.bad_box.count():
            it = self.bad_box.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        problems = [s for s in self.snap.services if _is_problem(s.status, s.rec)]
        if not problems:
            lab = QLabel("没有发现异常。")
            lab.setObjectName("Hint")
            self.bad_box.addWidget(lab)
        for s in problems[:6]:
            row = QHBoxLayout()
            dot = widgets.Dot(s.status_color, 9)
            name = QLabel(f"{s.rec.get('name')}　{s.rec.get('ip')}:{s.rec.get('port')}")
            name.setObjectName("KVVal")
            name.setWordWrap(True)
            txt = QLabel(s.status_text)
            txt.setStyleSheet(f"color:{s.status_color};font-size:11px;")
            row.addWidget(dot, 0, Qt.AlignmentFlag.AlignTop)
            row.addWidget(name, 1)
            row.addWidget(txt, 0, Qt.AlignmentFlag.AlignTop)
            holder = QWidget()
            holder.setLayout(row)
            self.bad_box.addWidget(holder)

        while self.op_box.count():
            it = self.op_box.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        rows = store.read_oplog(12)
        if not rows:
            lab = QLabel("还没有执行过操作。")
            lab.setObjectName("Hint")
            self.op_box.addWidget(lab)
        for r in rows[:8]:
            ts = r.get("ts", "")
            mark = "✓" if r.get("ok") else "✗"
            color = theme.ACCENT if r.get("ok") else theme.DANGER
            line = QLabel(f"{mark} {r.get('action')} {r.get('service')}　"
                          f"<span style='color:{theme.TEXT_WEAK}'>{ts[11:]}</span>")
            line.setTextFormat(Qt.TextFormat.RichText)
            line.setStyleSheet(f"color:{color if not r.get('ok') else theme.TEXT};font-size:12px;")
            line.setWordWrap(True)
            self.op_box.addWidget(line)

    # ------------------------------------------------------------ 本机服务
    def _page_services(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        headbox = QWidget()
        hb = QVBoxLayout(headbox)
        hb.setContentsMargins(20, 16, 20, 10)
        hb.setSpacing(10)
        head = self._header("本机服务", "左边选服务，中间看它关联哪些域名，右边看详情并执行操作")
        self.btn_domains = QPushButton("关联域名")
        self.btn_domains.setCheckable(True)
        self.btn_domains.setChecked(True)
        self.btn_domains.setToolTip("显示 / 隐藏中间的「关联域名」栏")
        self.btn_domains.toggled.connect(self._toggle_domain_pane)
        head.addWidget(self.btn_domains)
        btn_scan = QPushButton("刷新状态")
        btn_scan.clicked.connect(lambda: self.monitor.wake(False))
        head.addWidget(btn_scan)
        hb.addLayout(head)
        lay.addWidget(headbox)

        split = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        left.setObjectName("ListPane")
        ll = QVBoxLayout(left)
        ll.setContentsMargins(10, 4, 6, 10)
        ll.setSpacing(6)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索：名称 / 端口 / PID")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t: self._rebuild_list())
        ll.addWidget(self.search)

        frow = QHBoxLayout()
        frow.setSpacing(6)
        self.filter_box = QComboBox()
        self.filter_box.addItems(["全部", "已登记", "自动发现", "仅异常"])
        self.filter_box.currentTextChanged.connect(self._on_filter)
        self.chk_sys = QCheckBox("系统端口")
        self.chk_sys.setChecked(bool(self.settings.get("show_system_ports")))
        self.chk_sys.toggled.connect(self._on_show_sys)
        frow.addWidget(self.filter_box, 1)
        frow.addWidget(self.chk_sys, 0)
        ll.addLayout(frow)

        self.list = QListWidget()
        self.list.setSpacing(1)
        self.list.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self.list.currentItemChanged.connect(self._on_select)
        ll.addWidget(self.list, 1)
        left.setMinimumWidth(240)
        left.setMaximumWidth(430)
        split.addWidget(left)

        split.addWidget(self._build_domain_pane())

        self.detail_scroll = QScrollArea()
        self.detail_scroll.setWidgetResizable(True)
        self.detail_scroll.setStyleSheet("background:#ffffff;")
        split.addWidget(self.detail_scroll)
        split.setSizes([300, 320, 700])
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 0)
        split.setStretchFactor(2, 1)
        for _i in (0, 1):           # 三栏都能拖动
            split.setCollapsible(_i, False)
        self.svc_split = split
        lay.addWidget(split, 1)
        return page

    # ---------------------------------------------------- 关联域名（中间栏）
    def _build_domain_pane(self) -> QWidget:
        box = QWidget()
        box.setObjectName("DomainPane")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(6, 4, 6, 10)
        lay.setSpacing(6)

        hrow = QHBoxLayout()
        hrow.setSpacing(6)
        t = QLabel("关联域名")
        t.setObjectName("SectionTitle")
        hrow.addWidget(t)
        hrow.addStretch(1)
        self.domain_count = QLabel("—")
        self.domain_count.setStyleSheet(f"color:{theme.TEXT_WEAK};font-size:12px;")
        hrow.addWidget(self.domain_count)
        lay.addLayout(hrow)

        brow = QHBoxLayout()
        brow.setSpacing(4)
        b_disc = QPushButton("发现")
        b_disc.setToolTip("从 Cloudflare 隧道运行态、项目导航配置、服务登记自动发现\n"
                          "不扫公网，不按名字猜；发现结果带来源与证据")
        b_disc.clicked.connect(self._domain_discover)
        b_ver = QPushButton("核验")
        b_ver.setToolTip("对当前服务的全部域名做 DNS / TLS / 公网可达检查")
        b_ver.clicked.connect(self._domain_verify)
        b_add = QPushButton("＋")
        b_add.setToolTip("手工登记一个域名")
        b_add.clicked.connect(self._domain_add)
        for b in (b_disc, b_ver, b_add):
            brow.addWidget(b)
        brow.addStretch(1)
        lay.addLayout(brow)

        self.domain_list = QListWidget()
        self.domain_list.setSpacing(1)
        self.domain_list.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self.domain_list.itemDoubleClicked.connect(
            lambda it: self._domain_open(it.data(Qt.ItemDataRole.UserRole)))
        self.domain_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.domain_list.customContextMenuRequested.connect(self._domain_menu)
        lay.addWidget(self.domain_list, 1)

        self.domain_hint = QLabel("选中一个服务，这里显示它关联的域名")
        self.domain_hint.setObjectName("Hint")
        self.domain_hint.setWordWrap(True)
        self.domain_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.domain_hint)
        lay.setStretch(3, 1)

        box.setMinimumWidth(230)
        self.domain_pane = box
        return box

    def _toggle_domain_pane(self, on: bool) -> None:
        if hasattr(self, "domain_pane"):
            self.domain_pane.setVisible(bool(on))
        if on:
            self._refresh_domains(self._current_row())

    def flash(self, msg: str, ok: bool = True) -> None:
        """在底部状态栏给一句回执（域名相关操作共用）。"""
        self.status_label.setText(("✔ " if ok else "✖ ") + msg)

    def confirm(self, msg: str) -> bool:
        ret = QMessageBox.question(
            self, "确认", msg,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        return ret == QMessageBox.StandardButton.Yes

    def _current_port(self) -> int:
        rec = (self._current_row() or {}).get("rec") or {}
        try:
            if rec.get("port"):
                return int(rec["port"])
        except Exception:
            pass
        row = self._current_row() or {}
        try:
            return int(str(row.get("addr") or "").rsplit(":", 1)[-1])
        except Exception:
            return 0

    def _refresh_domains(self, row: dict | None) -> None:
        if not hasattr(self, "domain_list"):
            return
        self.domain_list.clear()
        self._domain_rows = {}
        if not row:
            self.domain_count.setText("—")
            self.domain_hint.setText("选中一个服务，这里显示它关联的域名")
            self.domain_hint.setVisible(True)
            return
        rec = row.get("rec") or {}
        port = self._current_port()
        try:
            rows = domains.for_service(rec.get("id") or "", port)
        except Exception:
            rows = []
        self.domain_hint.setVisible(not rows)
        if not rows:
            self.domain_count.setText("0")
            self.domain_hint.setText(
                f"「{row.get('title', '')}」没有登记域名。\n"
                "点「发现」从隧道与项目配置里找，或点「＋」手工登记。")
            return
        self.domain_count.setText(str(len(rows)))
        for d in rows:
            it = QListWidgetItem()
            it.setData(Qt.ItemDataRole.UserRole, d.get("id"))
            it.setSizeHint(QSize(10, 74))
            self.domain_list.addItem(it)
            self.domain_list.setItemWidget(it, widgets.DomainRow(d))
            self._domain_rows[d.get("id")] = d

    def _domain_selected(self) -> dict | None:
        it = self.domain_list.currentItem() if hasattr(self, "domain_list") else None
        if not it:
            return None
        return (getattr(self, "_domain_rows", {}) or {}).get(it.data(Qt.ItemDataRole.UserRole))

    def _domain_menu(self, pos) -> None:
        it = self.domain_list.itemAt(pos)
        if not it:
            return
        self.domain_list.setCurrentItem(it)
        d = self._domain_selected()
        if not d:
            return
        m = QMenu(self)
        m.addAction("复制域名", lambda: self._domain_copy(d))
        m.addAction("复制完整说明（给别的 AI）", lambda: self._domain_copy_text(d))
        m.addAction("在浏览器打开", lambda: self._domain_open(d.get("id")))
        m.addSeparator()
        m.addAction("核验这一条", lambda: self._domain_verify_one(d.get("id")))
        m.addAction("编辑", lambda: self._domain_edit(d))
        m.addSeparator()
        m.addAction("移除关联（不动 DNS / 隧道）", lambda: self._domain_remove(d))
        m.exec(self.domain_list.mapToGlobal(pos))

    def _domain_copy(self, d: dict) -> None:
        u = domains.url_of(d)
        QApplication.clipboard().setText(u)
        self.flash(f"已复制：{u}", ok=True)

    def _domain_copy_text(self, d: dict) -> None:
        txt = domains.copy_text(d.get("id"))
        QApplication.clipboard().setText(txt)
        self.flash("已复制该域名的完整说明（可直接粘给别的 AI）", ok=True)

    def _domain_open(self, dom_id: str) -> None:
        d = domains.get(dom_id or "")
        if not d:
            return
        QDesktopServices.openUrl(QUrl(domains.url_of(d)))

    def _domain_verify_one(self, dom_id: str) -> None:
        r = domains.verify(dom_id or "")
        if not r.get("ok"):
            self.flash(r.get("error", "核验失败"), ok=False)
            return
        self.flash(f"{r['host']}　DNS {'通' if r['dns_ok'] else '不通'}　"
                   f"HTTP {r['http_status'] or '-'}", ok=bool(r.get("public_ok")))
        self._refresh_domains(self._current_row())

    def _domain_verify(self) -> None:
        port = self._current_port()
        rec = (self._current_row() or {}).get("rec") or {}
        rows = domains.for_service(rec.get("id") or "", port)
        if not rows:
            self.flash("当前服务没有登记域名", ok=False)
            return
        ok = 0
        for d in rows:
            r = domains.verify(d.get("id"))
            ok += 1 if r.get("public_ok") else 0
        self.flash(f"核验 {len(rows)} 条：通 {ok}，不通 {len(rows) - ok}", ok=ok == len(rows))
        self._refresh_domains(self._current_row())

    def _domain_discover(self) -> None:
        try:
            res = domains.discover_and_merge()
        except Exception as e:
            self.flash(f"自动发现失败：{e}", ok=False)
            return
        mg = res.get("merge") or {}
        rep = res.get("report") or {}
        self.flash(f"发现完成：新增 {mg.get('added', 0)}，更新 {mg.get('updated', 0)}，"
                   f"跳过 {mg.get('skipped', 0)}", ok=True)
        self._refresh_domains(self._current_row())
        warn = rep.get("warnings") or []
        src = rep.get("sources") or {}
        msg = "\n".join(f"· {k}：{v}" for k, v in src.items())
        if warn:
            msg += "\n\n需要人工确认：\n" + "\n".join(f"· {w}" for w in warn)
        QMessageBox.information(self, "自动发现结果",
                                f"新增 {mg.get('added', 0)} 条，更新 {mg.get('updated', 0)} 条。\n\n"
                                f"数据来源：\n{msg}")

    def _domain_add(self) -> None:
        port = self._current_port()
        rec = (self._current_row() or {}).get("rec") or {}
        d = dialogs.DomainDialog(parent=self, port=port,
                                 service_id=rec.get("id") or "",
                                 service_name=rec.get("name") or (self._current_row() or {}).get("title", ""))
        if d.exec() != d.DialogCode.Accepted:
            return
        r = domains.add(**d.values())
        self.flash("已登记" if r.get("ok") else r.get("error", "登记失败"), ok=bool(r.get("ok")))
        self._refresh_domains(self._current_row())

    def _domain_edit(self, d: dict) -> None:
        dlg = dialogs.DomainDialog(parent=self, rec=d, port=d.get("port") or 0)
        if dlg.exec() != dlg.DialogCode.Accepted:
            return
        r = domains.update(d.get("id"), dlg.values(), action="edit", actor="human")
        self.flash("已保存" if r.get("ok") else r.get("error", "保存失败"), ok=bool(r.get("ok")))
        self._refresh_domains(self._current_row())

    def _domain_remove(self, d: dict) -> None:
        if not self.confirm(f"移除「{domains.url_of(d)}」的登记关系？\n\n"
                            f"这只删除控制中心的记录，不会动 DNS、隧道或服务器配置。"):
            return
        r = domains.remove(d.get("id"))
        self.flash("已移除" if r.get("ok") else r.get("error", "移除失败"), ok=bool(r.get("ok")))
        self._refresh_domains(self._current_row())

    def _on_filter(self, text: str) -> None:
        self._filter = text
        self._rebuild_list()

    def _on_show_sys(self, on: bool) -> None:
        self.settings["show_system_ports"] = on
        store.save_settings(self.settings)
        self._rebuild_list()

    def _visible_rows(self) -> list[dict]:
        q = (self.search.text() or "").strip().lower()
        rows = self.snap.all_rows()
        out = []
        for r in rows:
            if self._filter == "已登记" and r["kind_row"] != "service":
                continue
            if self._filter == "自动发现" and r["kind_row"] != "discovered":
                continue
            if self._filter == "仅异常" and not _is_problem(r["status"], r.get("rec")):
                continue
            if q:
                hay = f"{r['title']} {r['addr']} {r['pid']} {r['status_text']}".lower()
                if q not in hay:
                    continue
            out.append(r)
        if self.chk_sys.isChecked():
            for l in self.snap.system_ports:
                row = {
                    "kind_row": "system", "id": f"sys-{l.port}-{l.pid}",
                    "title": l.display_name, "addr": l.addr, "status": "unknown",
                    "status_text": "系统端口", "status_short": "系统", "color": theme.GRAY,
                    "pid": l.pid, "managed": False, "rec": None, "state": l,
                }
                if q and q not in f"{row['title']} {row['addr']}".lower():
                    continue
                out.append(row)
        # 真故障优先；置顶的排前面；按需启动的已退出服务沉到最后（它不是问题）
        out.sort(key=lambda r: (0 if (r.get("rec") or {}).get("pinned") else 1,
                                _rank(r["status"], r.get("rec")), r["title"]))
        return out

    def _rebuild_list(self) -> None:
        rows = self._visible_rows()
        self._rows = {r["id"]: r for r in rows}
        keep = self._current_id
        scroll = self.list.verticalScrollBar().value()
        self.list.blockSignals(True)
        self.list.clear()
        for r in rows:
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, r["id"])
            w = widgets.ServiceRow(r)
            item.setSizeHint(QSize(10, 54))
            self.list.addItem(item)
            self.list.setItemWidget(item, w)
        self.list.blockSignals(False)
        self.list.verticalScrollBar().setValue(scroll)
        if keep and keep in self._rows:
            self._select_id(keep)
        elif rows:
            self._select_id(rows[0]["id"])
        else:
            self._show_empty_detail("没有符合条件的服务")
            self._refresh_domains(None)

    def _select_id(self, rid: str) -> None:
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.data(Qt.ItemDataRole.UserRole) == rid:
                self.list.setCurrentItem(it)
                return

    def _on_select(self, cur, _prev) -> None:
        if cur is None:
            return
        rid = cur.data(Qt.ItemDataRole.UserRole)
        self._current_id = rid
        row = self._rows.get(rid)
        if row:
            self._build_detail(row)
            self._refresh_domains(row)

    def _show_empty_detail(self, text: str) -> None:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(30, 40, 30, 30)
        lab = QLabel(text)
        lab.setObjectName("Hint")
        lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(lab)
        lay.addStretch(1)
        self.detail_scroll.setWidget(w)

    # ------------------------------------------------------------ 详情
    def _current_row(self) -> dict | None:
        return self._rows.get(self._current_id or "")

    def _build_detail(self, row: dict) -> None:
        rec = row.get("rec")
        state = row.get("state")
        listener = state.owner if isinstance(state, scanner.ServiceState) else state
        w = QWidget()
        w.setStyleSheet("background:#ffffff;")
        lay = QVBoxLayout(w)
        lay.setContentsMargins(22, 18, 22, 18)
        lay.setSpacing(12)

        # 标题
        top = QHBoxLayout()
        tbox = QVBoxLayout()
        tbox.setSpacing(2)
        title = QLabel(row["title"])
        title.setObjectName("PageTitle")
        addr = QLabel(f"{row['addr']}　·　{row['status_text']}")
        addr.setObjectName("PageSub")
        addr.setStyleSheet(f"color:{row['color']};")
        tbox.addWidget(title)
        tbox.addWidget(addr)
        top.addLayout(tbox, 1)
        if not row.get("managed"):
            tip = widgets.Pill("仅监控 · 未配启停", theme.PURPLE)
            top.addWidget(tip, 0, Qt.AlignmentFlag.AlignTop)
        lay.addLayout(top)

        # 操作按钮
        managed = bool(row.get("managed"))
        listening = row["status"] in ("healthy", "listening", "unhealthy")
        b1 = QHBoxLayout()
        b1.setSpacing(8)
        self.btn_start = QPushButton("启动")
        self.btn_start.setObjectName("Primary")
        self.btn_start.clicked.connect(lambda: self._do_action("start"))
        self.btn_stop = QPushButton("停止")
        self.btn_stop.setObjectName("Danger")
        self.btn_stop.clicked.connect(lambda: self._do_action("stop"))
        self.btn_restart = QPushButton("重启")
        self.btn_restart.clicked.connect(lambda: self._do_action("restart"))
        self.btn_refresh = QPushButton("刷新状态")
        self.btn_refresh.clicked.connect(lambda: self.monitor.wake(False))
        for b in (self.btn_start, self.btn_stop, self.btn_restart, self.btn_refresh):
            b1.addWidget(b)

        can_start = managed and rec.get("start_mode") != "none"
        can_stop = managed and rec.get("stop_mode") != "none"
        self.btn_start.setEnabled(bool(rec) and can_start and not listening and not self._busy)
        self.btn_stop.setEnabled(bool(rec) and can_stop and listening and not self._busy)
        self.btn_restart.setEnabled(bool(rec) and can_start and not self._busy)
        if rec and not can_start:
            self.btn_start.setToolTip("未配置启动方式，请点下面「编辑配置」补充")
            self.btn_restart.setToolTip("未配置启动方式，无法重启")
        if rec and not can_stop:
            self.btn_stop.setToolTip("未配置停止方式，请点下面「编辑配置」补充")
        if not rec:
            for b in (self.btn_start, self.btn_stop, self.btn_restart):
                b.setEnabled(False)
                b.setToolTip("这是自动发现的端口，尚未登记，无法启动/停止")
        b1.addStretch(1)
        lay.addLayout(b1)

        b2 = QHBoxLayout()
        b2.setSpacing(8)
        btn_log = QPushButton("查看日志")
        btn_log.clicked.connect(self._open_log)
        btn_proc = QPushButton("查看进程信息")
        btn_proc.clicked.connect(self._open_proc)
        btn_web = QPushButton("打开网页")
        btn_web.clicked.connect(self._open_web)
        btn_diag = QPushButton("诊断")
        btn_diag.clicked.connect(self._open_diag)
        btn_diag.setEnabled(bool(rec))
        for b in (btn_log, btn_proc, btn_web, btn_diag):
            b2.addWidget(b)
        b2.addStretch(1)
        if rec:
            btn_edit = QPushButton("编辑配置")
            btn_edit.clicked.connect(self._edit_current)
            btn_del = QPushButton("移除登记")
            btn_del.setObjectName("Danger")
            btn_del.clicked.connect(self._delete_current)
            b2.addWidget(btn_edit)
            b2.addWidget(btn_del)
        else:
            btn_reg = QPushButton("登记为受管服务")
            btn_reg.setObjectName("Primary")
            btn_reg.clicked.connect(self._register_current)
            b2.addWidget(btn_reg)
        lay.addLayout(b2)

        # 信息卡
        card, cl = widgets.card(padding=14, spacing=2)
        h = QLabel("基本信息")
        h.setObjectName("SectionTitle")
        cl.addWidget(h)
        cl.addSpacing(4)

        def kv(k: str, v: str) -> None:
            cl.addWidget(widgets.kv_row(k, v))

        if rec:
            kv("本地地址", f"{rec['ip']}:{rec['port']}")
            kv("服务类型", store.KINDS.get(rec["kind"], rec["kind"]))
            kv("启动方式", self._mode_desc(rec, "start"))
            kv("停止方式", self._mode_desc(rec, "stop"))
            if rec.get("health_url"):
                hv = f"{rec['health_url']}"
                if isinstance(state, scanner.ServiceState) and state.health:
                    hv += ("　→ 通过" if state.health.get("ok")
                           else f"　→ 失败（{state.health.get('error') or state.health.get('status')}）")
                kv("健康检查", hv)
            kv("网页地址", rec.get("web_url") or "")
            kv("日志路径", rec.get("log_path") or "")
            kv("检查间隔", f"{rec.get('interval')} 秒")
            if rec.get("notes"):
                kv("备注", rec["notes"])
            if rec.get("auto_recover"):
                kv("自动恢复", "已开启（异常时尝试重启）")
        if listener:
            kv("当前 PID", str(listener.pid) if listener.pid else "未知")
            kv("进程名", listener.name or "未知")
            kv("程序路径", listener.exe or listener.read_error or "（无法读取）")
            kv("启动命令", listener.cmdline or "（无法读取）")
            kv("工作目录", listener.cwd or "（无法读取）")
            kv("所属用户", listener.user or "（无法读取）")
            if listener.create_time:
                kv("进程启动于", time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(listener.create_time)))
            if listener.svc_name:
                kv("Windows 服务", f"{listener.svc_display}（{listener.svc_name}）")
        else:
            kv("当前状态", "端口上没有监听进程")
        kv("最后检查", time.strftime("%H:%M:%S", time.localtime(self.snap.ts or time.time())))
        lay.addWidget(card)

        # ---- 这个端口是干什么的（门牌说明）
        port_no = 0
        if rec and rec.get("port"):
            try:
                port_no = int(rec["port"])
            except Exception:
                port_no = 0
        elif row.get("addr"):
            try:
                port_no = int(str(row["addr"]).rsplit(":", 1)[-1])
            except Exception:
                port_no = 0
        if port_no:
            try:
                from .. import doorplate as _dp
                dp = _dp.describe(port_no, listener)
            except Exception as e:  # 读不到门牌不该让详情页崩掉
                dp = {"name": "", "purpose": f"读取端口说明失败：{e}", "tech": "", "entry": "",
                      "gotchas": [], "source_text": "读取失败", "color": theme.GRAY}
            if dp and (dp.get("purpose") or dp.get("name")):
                card3, cl3 = widgets.card(padding=14, spacing=3)
                head3 = QHBoxLayout()
                h3 = QLabel("这个端口是干什么的")
                h3.setObjectName("SectionTitle")
                head3.addWidget(h3)
                head3.addStretch(1)
                head3.addWidget(widgets.Pill(dp.get("source_text", ""), dp.get("color", theme.PURPLE)))
                cl3.addLayout(head3)
                cl3.addSpacing(2)
                nm = QLabel(dp.get("name") or "（未命名）")
                nm.setStyleSheet("font-size:14px;font-weight:600;")
                nm.setWordWrap(True)
                cl3.addWidget(nm)
                pp = QLabel(dp.get("purpose") or "")
                pp.setObjectName("KVVal")
                pp.setWordWrap(True)
                cl3.addWidget(pp)
                for label, key in (("技术/协议", "tech"), ("入口", "entry"), ("项目目录", "project_path")):
                    val = str(dp.get(key) or "").strip()
                    if val:
                        cl3.addWidget(widgets.kv_row(label, val))
                for g in (dp.get("gotchas") or [])[:4]:
                    gl = QLabel("· " + str(g))
                    gl.setStyleSheet(f"font-size:11.5px;color:{theme.TEXT_SUB};")
                    gl.setWordWrap(True)
                    cl3.addWidget(gl)
                row3 = QHBoxLayout()
                row3.setSpacing(8)
                b_copy = QPushButton("复制给别的 AI")
                b_copy.setToolTip("把这段说明复制到剪贴板，粘给任何 AI，它就知道这个端口是干什么的")
                b_copy.clicked.connect(lambda: self._copy_doorplate(port_no, listener))
                row3.addWidget(b_copy)
                if dp.get("llms_url"):
                    b_llms = QPushButton("打开服务自述")
                    b_llms.setToolTip(dp["llms_url"])
                    b_llms.clicked.connect(
                        lambda _=False, u=dp["llms_url"]: QDesktopServices.openUrl(QUrl(u)))
                    row3.addWidget(b_llms)
                if dp.get("file"):
                    b_file = QPushButton("打开门牌文件夹")
                    b_file.setToolTip(dp["file"])
                    b_file.clicked.connect(
                        lambda _=False, f=dp["file"]: QDesktopServices.openUrl(
                            QUrl.fromLocalFile(str(Path(f).parent))))
                    row3.addWidget(b_file)
                row3.addStretch(1)
                cl3.addLayout(row3)
                lay.addWidget(card3)

        if isinstance(state, scanner.ServiceState) and state.detail:
            hint, hl = widgets.card(padding=12, spacing=3)
            t = QLabel("判定依据")
            t.setObjectName("MiniTitle")
            hl.addWidget(t)
            d = QLabel(state.detail)
            d.setObjectName("KVVal")
            d.setWordWrap(True)
            hl.addWidget(d)
            lay.addWidget(hint)

        # 该服务最近操作
        ops = [r for r in store.read_oplog(60)
               if r.get("service") and (row["title"] in str(r.get("service")))]
        if ops:
            card2, cl2 = widgets.card(padding=12, spacing=3)
            t = QLabel("最近操作记录")
            t.setObjectName("MiniTitle")
            cl2.addWidget(t)
            for r in ops[:5]:
                ok = r.get("ok")
                line = QLabel(f"{'✓' if ok else '✗'} {r.get('ts','')[5:]}　{r.get('action')}　"
                              f"{(r.get('error') or '').splitlines()[0][:60] if not ok else ''}")
                line.setStyleSheet(f"font-size:11.5px;color:{theme.TEXT if ok else theme.DANGER};")
                line.setWordWrap(True)
                cl2.addWidget(line)
            lay.addWidget(card2)

        lay.addStretch(1)
        self.detail_scroll.setWidget(w)

    def _copy_doorplate(self, port_no: int, listener) -> None:
        """把端口说明复制成一段可直接粘给别的 AI 的纯文本。"""
        try:
            from .. import doorplate as _dp
            txt = _dp.ai_snippet(port_no, listener)
            QApplication.clipboard().setText(txt)
            self.statusBar().showMessage(f"端口 {port_no} 的说明已复制，粘给任何 AI 即可", 6000)
        except Exception as e:
            QMessageBox.warning(self, "复制失败", str(e))

    def _mode_desc(self, rec: dict, which: str) -> str:
        if which == "start":
            mode = rec.get("start_mode")
            label = store.START_MODES.get(mode, mode)
            if mode == "command":
                return f"{label}：{rec.get('start_exe')} {rec.get('start_args')}".strip()
            if mode == "scheduled_task":
                return f"{label}：{rec.get('task_name') or '（未填任务名）'}"
            if mode == "windows_service":
                return f"{label}：{rec.get('service_name') or '（未填服务名）'}"
            if mode == "http_api":
                return f"{label}：{rec.get('start_url') or '（未填地址）'}"
            return label
        mode = rec.get("stop_mode")
        label = store.STOP_MODES.get(mode, mode)
        if mode == "command":
            return f"{label}：{rec.get('stop_exe')} {rec.get('stop_args')}".strip()
        if mode in ("scheduled_task", "windows_service"):
            return f"{label}：{rec.get('task_name') or rec.get('service_name') or '（未填）'}"
        return label

    # ------------------------------------------------------------ 操作
    def _run_action(self, fn, label: str, name: str) -> None:
        if self._busy:
            QMessageBox.information(self, "正在执行", "上一个操作还没结束，请稍等。")
            return
        self._busy = True
        self.status_label.setText(f"正在{label}：{name} …")
        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(False)
        self.btn_restart.setEnabled(False)
        worker = ActionThread(fn, label, self)
        worker.done.connect(self._on_action_done)
        self._workers.append(worker)
        worker.start()

    def _on_action_done(self, result: control.OpResult) -> None:
        self._busy = False
        store.oplog(result.service or "?", result.action, result.ok,
                   detail=result.message, error=result.error)
        self.status_label.setText(f"{result.action}{'成功' if result.ok else '失败'}：{result.service}")
        box = QMessageBox(self)
        box.setWindowTitle(f"{result.action}结果")
        if result.ok:
            box.setIcon(QMessageBox.Icon.Information)
            box.setText(f"✅ {result.action}成功：{result.service}\n{result.message}")
        else:
            box.setIcon(QMessageBox.Icon.Warning)
            box.setText(f"❌ {result.action}失败：{result.service}\n{result.message or ''}")
            box.setInformativeText(result.error or "没有更多信息")
        detail = "\n".join(result.steps)
        if detail:
            box.setDetailedText(detail)
        box.exec()
        row = self._current_row()
        if row:
            self._build_detail(row)
        self.monitor.wake(False)
        self._fill_recent()

    def _do_action(self, action: str) -> None:
        row = self._current_row()
        if not row or not row.get("rec"):
            return
        rec = dict(row["rec"])
        name = rec.get("name") or f"端口 {rec.get('port')}"
        settings = store.load_settings()

        if action in ("stop", "restart") and settings.get("confirm_dangerous", True):
            if action == "stop":
                text = (f"确定要停止「{name}」吗？\n\n"
                        f"端口：{rec.get('ip')}:{rec.get('port')}\n"
                        f"停止方式：{store.STOP_MODES.get(rec.get('stop_mode'), rec.get('stop_mode'))}\n\n"
                        "停止后该服务将无法访问，需要时再点「启动」恢复。")
            else:
                text = (f"确定要重启「{name}」吗？\n\n"
                        f"端口：{rec.get('ip')}:{rec.get('port')}\n\n"
                        "重启会先停止再启动，期间该服务短暂不可用。")
            ret = QMessageBox.question(
                self, "确认操作", text,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if ret != QMessageBox.StandardButton.Yes:
                return

        if action == "start":
            self._run_action(lambda: control.start_service(rec, settings), "启动", name)
        elif action == "stop":
            self._run_action(lambda: control.stop_service(rec, settings), "停止", name)
        else:
            self._run_action(lambda: control.restart_service(rec, settings), "重启", name)

    def _open_log(self) -> None:
        row = self._current_row()
        if not row:
            return
        rec = row.get("rec") or {}
        dialogs.LogDialog(row["title"], rec.get("log_path") or "", self).exec()

    def _open_proc(self) -> None:
        row = self._current_row()
        if not row:
            return
        dialogs.ProcessDialog(row["title"], row.get("pid"), self).exec()

    def _open_web(self) -> None:
        row = self._current_row()
        if not row:
            return
        rec = row.get("rec") or {}
        url = (rec.get("web_url") or "").strip()
        if not url and row.get("kind_row") == "discovered":
            # 只有在探测到 HTTP 标题时才认为它是网页
            meta = store.load_meta().get(str(row["addr"].split(":")[-1])) or {}
            if meta.get("title"):
                url = "http://" + row["addr"].replace("0.0.0.0", "127.0.0.1")
        if not url:
            QMessageBox.information(self, "没有网页地址",
                                    "这个服务没有配置网页地址。\n"
                                    "可以在「编辑配置」里填写（例如 http://127.0.0.1:9100/）。")
            return
        if not url.startswith("http"):
            url = "http://" + url
        QDesktopServices.openUrl(QUrl(url))

    def _open_diag(self) -> None:
        row = self._current_row()
        if not row or not row.get("rec"):
            return
        dlg = dialogs.DiagnosisDialog(dict(row["rec"]), self)
        dlg.exec()
        if dlg.retry_requested:
            self._do_action("restart")

    def _edit_current(self) -> None:
        row = self._current_row()
        if not row or not row.get("rec"):
            return
        dlg = dialogs.ServiceEditDialog(dict(row["rec"]), parent=self)
        if dlg.exec():
            self.status_label.setText("配置已保存")
            self.monitor.wake(False)
            self._refresh_registry_table()

    def _delete_current(self) -> None:
        row = self._current_row()
        if not row or not row.get("rec"):
            return
        rec = row["rec"]
        ret = QMessageBox.question(
            self, "移除登记",
            f"从管理列表里移除「{rec.get('name')}」？\n\n"
            "只是删掉这条登记，不会停止服务、不会删任何文件。\n"
            "移除后它可能出现在「自动发现」里，仍然可以重新登记。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if ret == QMessageBox.StandardButton.Yes:
            store.delete(rec["id"])
            self._current_id = None
            self.status_label.setText("已移除登记")
            self.monitor.wake(False)
            self._refresh_registry_table()

    def _register_current(self) -> None:
        row = self._current_row()
        if not row:
            return
        listener = row.get("state")
        prefill = {"name": row["title"], "port": int(row["addr"].split(":")[-1])}
        if isinstance(listener, scanner.Listener) and listener.exe:
            prefill["start_exe"] = listener.exe
            prefill["start_cwd"] = listener.cwd or ""
        dlg = dialogs.ServiceEditDialog(None, port=prefill["port"], prefill=prefill, parent=self)
        if dlg.exec():
            self.status_label.setText("已登记，请补充启动方式后即可启停")
            self.monitor.wake(False)
            self._refresh_registry_table()

    # ------------------------------------------------------------ 登记页
    def _page_registry(self) -> QWidget:
        w, lay = self._page()
        head = self._header("服务登记与配置", "登记了才能启动 / 停止 / 重启；没登记的只能看")
        btn_add = QPushButton("＋ 登记新服务")
        btn_add.setObjectName("Primary")
        btn_add.clicked.connect(self._add_service)
        head.addWidget(btn_add)
        btn_free = QPushButton("查找空闲端口")
        btn_free.setToolTip("在原端口管理器的老区间里找没人监听、也没登记过的端口段")
        btn_free.clicked.connect(self._find_free_ports)
        head.addWidget(btn_free)
        lay.addLayout(head)

        self.reg_table = QTableWidget(0, 8)
        self.reg_table.setHorizontalHeaderLabels(
            ["服务名称", "地址", "类型", "启动方式", "停止方式", "监控", "自动恢复", "置顶"])
        self.reg_table.verticalHeader().setVisible(False)
        self.reg_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.reg_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.reg_table.horizontalHeader().setStretchLastSection(True)
        self.reg_table.setColumnWidth(0, 170)
        self.reg_table.setColumnWidth(1, 150)
        self.reg_table.setColumnWidth(2, 170)
        self.reg_table.setColumnWidth(3, 170)
        self.reg_table.setColumnWidth(4, 170)
        self.reg_table.doubleClicked.connect(lambda _i: self._edit_from_table())
        lay.addWidget(self.reg_table, 1)

        row = QHBoxLayout()
        b_edit = QPushButton("编辑选中")
        b_edit.clicked.connect(self._edit_from_table)
        b_del = QPushButton("移除选中")
        b_del.setObjectName("Danger")
        b_del.clicked.connect(self._delete_from_table)
        b_export = QPushButton("导出配置…")
        b_export.clicked.connect(self._export_config)
        b_import = QPushButton("导入配置…")
        b_import.clicked.connect(self._import_config)
        for b in (b_edit, b_del, b_export, b_import):
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)

        backup_card, bl = widgets.card(padding=12, spacing=6)
        t = QLabel("配置备份（每次保存自动留一份，可回滚）")
        t.setObjectName("MiniTitle")
        bl.addWidget(t)
        brow = QHBoxLayout()
        self.backup_box = QComboBox()
        brow.addWidget(self.backup_box, 1)
        b_reload = QPushButton("刷新")
        b_reload.setObjectName("Ghost")
        b_reload.clicked.connect(self._reload_backups)
        b_restore = QPushButton("恢复到选中备份")
        b_restore.clicked.connect(self._restore_backup)
        brow.addWidget(b_reload)
        brow.addWidget(b_restore)
        bl.addLayout(brow)
        lay.addWidget(backup_card)
        return w

    def _refresh_registry_table(self) -> None:
        try:
            self.reg_table
        except AttributeError:
            return
        regs = store.load_registry()
        self.reg_table.setRowCount(len(regs))
        for i, r in enumerate(regs):
            vals = [
                r.get("name") or "（未命名）",
                f"{r.get('ip')}:{r.get('port')}",
                store.KINDS.get(r.get("kind"), r.get("kind") or ""),
                store.START_MODES.get(r.get("start_mode"), r.get("start_mode") or ""),
                store.STOP_MODES.get(r.get("stop_mode"), r.get("stop_mode") or ""),
                "启用" if r.get("enabled") else "停用",
                "开" if r.get("auto_recover") else "关",
                "★" if r.get("pinned") else "",
            ]
            for j, v in enumerate(vals):
                item = QTableWidgetItem(str(v))
                if j == 0:
                    item.setData(Qt.ItemDataRole.UserRole, r.get("id"))
                self.reg_table.setItem(i, j, item)
        self._reload_backups()

    def _selected_reg(self) -> dict | None:
        items = self.reg_table.selectedItems()
        if not items:
            return None
        rid = self.reg_table.item(items[0].row(), 0).data(Qt.ItemDataRole.UserRole)
        return store.get(rid)

    def _find_free_ports(self) -> None:
        """原 18801 端口管理器的「分配下一个可用端口」：这里只报告，不占位。"""
        reserved = {int(r.get("port") or 0) for r in store.load_registry()}
        segs: list[tuple[int, int]] = []
        for lo, hi in ((9100, 9399), (18000, 18999)):
            segs.extend(scanner.free_port_ranges(lo, hi, reserved))
        if not segs:
            QMessageBox.information(self, "空闲端口", "这两段里没有空着的端口了。")
            return
        labels = [f"{s}–{e}" if e > s else str(s) for s, e in segs]
        total = sum(e - s + 1 for s, e in segs)
        box = QMessageBox(self)
        box.setWindowTitle("空闲端口")
        box.setText(f"共 {total} 个端口空着，第一段从 {segs[0][0]} 开始。")
        box.setInformativeText("空的端口段：\n" + "\n".join(labels[:40])
                               + ("\n…" if len(labels) > 40 else ""))
        box.setDetailedText(
            "范围：9100–9399 与 18000–18999。\n"
            "已排除：当前有程序监听的端口 + 已登记的端口。\n"
            "只报告不占位 —— 用哪个由你决定。")
        b_copy = box.addButton("复制这些端口段", QMessageBox.ButtonRole.ActionRole)
        box.addButton("关闭", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is b_copy:
            QGuiApplication.clipboard().setText("\n".join(labels))
            self.status_label.setText("空闲端口段已复制")

    def _add_service(self) -> None:
        dlg = dialogs.ServiceEditDialog(parent=self)
        if dlg.exec():
            self.status_label.setText("已登记新服务")
            self.monitor.wake(False)
            self._refresh_registry_table()

    def _edit_from_table(self) -> None:
        rec = self._selected_reg()
        if not rec:
            QMessageBox.information(self, "先选一行", "请在表格里选一条服务再点编辑。")
            return
        dlg = dialogs.ServiceEditDialog(dict(rec), parent=self)
        if dlg.exec():
            self.status_label.setText("配置已保存")
            self.monitor.wake(False)
            self._refresh_registry_table()

    def _delete_from_table(self) -> None:
        rec = self._selected_reg()
        if not rec:
            QMessageBox.information(self, "先选一行", "请在表格里选一条服务再点移除。")
            return
        ret = QMessageBox.question(
            self, "移除登记",
            f"移除「{rec.get('name')}」的登记？\n\n只是删掉这条配置，不会停止服务、不会删文件。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if ret == QMessageBox.StandardButton.Yes:
            store.delete(rec["id"])
            self.monitor.wake(False)
            self._refresh_registry_table()

    def _reload_backups(self) -> None:
        try:
            self.backup_box
        except AttributeError:
            return
        self.backup_box.clear()
        for p in store.list_backups()[:20]:
            self.backup_box.addItem(p.name, str(p))

    def _restore_backup(self) -> None:
        path = self.backup_box.currentData()
        if not path:
            QMessageBox.information(self, "没有备份", "还没有可用的备份文件。")
            return
        ret = QMessageBox.question(
            self, "恢复备份",
            f"用备份「{Path(path).name}」覆盖当前服务登记？\n\n当前配置会先自动备份一份。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if ret == QMessageBox.StandardButton.Yes:
            try:
                store.restore_backup(path)
                self.status_label.setText("配置已从备份恢复")
                self.monitor.wake(False)
                self._refresh_registry_table()
            except Exception as e:
                QMessageBox.warning(self, "恢复失败", str(e))

    def _export_config(self) -> None:
        from PyQt6.QtWidgets import QFileDialog
        target, _ = QFileDialog.getSaveFileName(
            self, "导出配置", str(Path.home() / "服务控制中心配置.json"), "JSON (*.json)")
        if not target:
            return
        try:
            store.export_config(target)
            QMessageBox.information(self, "已导出", f"配置已导出到：\n{target}")
        except Exception as e:
            QMessageBox.warning(self, "导出失败", str(e))

    def _import_config(self) -> None:
        from PyQt6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(self, "导入配置", "", "JSON (*.json)")
        if not path:
            return
        try:
            n, s = store.import_config(path)
            QMessageBox.information(self, "已导入", f"导入 {n} 条服务登记。")
            self.monitor.wake(False)
            self._refresh_registry_table()
        except Exception as e:
            QMessageBox.warning(self, "导入失败", str(e))

    # ------------------------------------------------------------ 诊断页
    def _page_diagnose(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        headbox = QWidget()
        hb = QVBoxLayout(headbox)
        hb.setContentsMargins(20, 16, 20, 10)
        head = self._header("异常诊断", "挑一个异常的服务，看它为什么不对")
        b = QPushButton("重新诊断")
        b.clicked.connect(self._refresh_diagnose)
        head.addWidget(b)
        hb.addLayout(head)
        lay.addWidget(headbox)

        split = QSplitter(Qt.Orientation.Horizontal)
        self.diag_list = QListWidget()
        self.diag_list.setSpacing(1)
        self.diag_list.currentItemChanged.connect(self._on_diag_select)
        left = QWidget()
        left.setObjectName("ListPane")
        ll = QVBoxLayout(left)
        ll.setContentsMargins(10, 4, 6, 10)
        ll.addWidget(self.diag_list, 1)
        left.setMinimumWidth(280)
        left.setMaximumWidth(400)
        split.addWidget(left)

        self.diag_scroll = QScrollArea()
        self.diag_scroll.setWidgetResizable(True)
        self.diag_scroll.setStyleSheet("background:#ffffff;")
        split.addWidget(self.diag_scroll)
        split.setSizes([320, 900])
        lay.addWidget(split, 1)
        return page

    def _refresh_diagnose(self) -> None:
        try:
            self.diag_list
        except AttributeError:
            return
        self.diag_list.blockSignals(True)
        self.diag_list.clear()
        bad = [s for s in self.snap.services
               if s.status in ("unhealthy", "exited", "stopped", "monitor_only", "unknown")]
        if not bad:
            item = QListWidgetItem("没有发现需要处理的问题")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.diag_list.addItem(item)
        for s in bad:
            item = QListWidgetItem(f"{s.rec.get('name')}　{s.rec.get('ip')}:{s.rec.get('port')}"
                                   f"　—　{s.status_text}")
            item.setData(Qt.ItemDataRole.UserRole, s.rec["id"])
            item.setForeground(QColor(s.status_color))
            self.diag_list.addItem(item)
        self.diag_list.blockSignals(False)
        if self.diag_list.count():
            self.diag_list.setCurrentRow(0)

    def _on_diag_select(self, cur, _prev) -> None:
        if cur is None:
            return
        sid = cur.data(Qt.ItemDataRole.UserRole)
        rec = store.get(sid) if sid else None
        if not rec:
            return
        d = control.diagnose(rec)
        color = {"ok": theme.ACCENT, "warn": theme.WARN, "error": theme.DANGER}.get(d.level, theme.INFO)
        w = QWidget()
        w.setStyleSheet("background:#ffffff;")
        lay = QVBoxLayout(w)
        lay.setContentsMargins(22, 18, 22, 18)
        lay.setSpacing(10)
        title = QLabel(d.headline)
        title.setStyleSheet(f"font-size:16px;font-weight:600;color:{color};")
        title.setWordWrap(True)
        lay.addWidget(title)
        if d.port_owner:
            own = QLabel(f"端口属主：{d.port_owner}")
            own.setObjectName("Hint")
            lay.addWidget(own)

        def block(name: str, items: list[str]) -> None:
            if not items:
                return
            c, cl = widgets.card(padding=12, spacing=3)
            t = QLabel(name)
            t.setObjectName("SectionTitle")
            cl.addWidget(t)
            for it in items:
                lab = QLabel("· " + it)
                lab.setWordWrap(True)
                lab.setObjectName("KVVal")
                cl.addWidget(lab)
            lay.addWidget(c)

        block("现象", d.findings)
        block("可能的原因", d.causes)
        block("可以做的事", d.actions)
        if d.log_tail:
            c, cl = widgets.card(padding=12, spacing=4)
            t = QLabel("最近的日志")
            t.setObjectName("SectionTitle")
            cl.addWidget(t)
            view = QPlainTextEdit()
            view.setReadOnly(True)
            view.setPlainText(d.log_tail)
            view.setFixedHeight(220)
            from PyQt6.QtGui import QFont
            f = QFont("Consolas")
            f.setPointSize(9)
            view.setFont(f)
            cl.addWidget(view)
            lay.addWidget(c)
        btns = QHBoxLayout()
        btn_retry = QPushButton("一键重试")
        btn_retry.setObjectName("Primary")
        btn_retry.setEnabled(rec.get("start_mode") != "none")
        btn_retry.clicked.connect(lambda: self._retry(rec))
        btn_log = QPushButton("查看完整日志")
        btn_log.clicked.connect(lambda: dialogs.LogDialog(rec.get("name"), rec.get("log_path") or "", self).exec())
        btn_edit = QPushButton("编辑配置")
        btn_edit.clicked.connect(self._edit_from_here)
        btns.addWidget(btn_retry)
        btns.addWidget(btn_log)
        btns.addWidget(btn_edit)
        btns.addStretch(1)
        lay.addLayout(btns)
        lay.addStretch(1)
        self.diag_scroll.setWidget(w)

    def _edit_from_here(self) -> None:
        cur = self.diag_list.currentItem()
        sid = cur.data(Qt.ItemDataRole.UserRole) if cur else None
        rec = store.get(sid) if sid else None
        if not rec:
            return
        if dialogs.ServiceEditDialog(dict(rec), parent=self).exec():
            self.monitor.wake(False)
            self._refresh_registry_table()

    def _retry(self, rec: dict) -> None:
        settings = store.load_settings()
        name = rec.get("name")
        if rec.get("stop_mode") != "none" and rec.get("port"):
            self._run_action(lambda: control.restart_service(rec, settings), "重启", name)
        else:
            self._run_action(lambda: control.start_service(rec, settings), "启动", name)

    # ------------------------------------------------------------ 快速访问
    def _page_quick(self) -> QWidget:
        w, lay = self._page()
        head = self._header("快速访问", "只列出确实提供网页的服务")
        b = QPushButton("刷新")
        b.clicked.connect(self._refresh_quick)
        head.addWidget(b)
        lay.addLayout(head)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        holder = QWidget()
        self.quick_grid = QGridLayout(holder)
        self.quick_grid.setContentsMargins(0, 0, 8, 0)
        self.quick_grid.setSpacing(10)
        scroll.setWidget(holder)
        lay.addWidget(scroll, 1)
        return w

    def _refresh_quick(self) -> None:
        try:
            self.quick_grid
        except AttributeError:
            return
        while self.quick_grid.count():
            it = self.quick_grid.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        entries: list[tuple[str, str, str]] = []
        for s in self.snap.services:
            url = (s.rec.get("web_url") or "").strip()
            if url:
                entries.append((s.rec.get("name") or url, url, "已登记"))
        meta = store.load_meta()
        for l in self.snap.discovered:
            m = meta.get(str(l.port)) or {}
            if m.get("title"):
                host = "127.0.0.1" if l.ip in ("0.0.0.0", "::") else l.ip
                entries.append((m.get("title"), f"http://{host}:{l.port}/", "自动发现"))
        if not entries:
            lab = QLabel("还没有可打开的网页服务。\n在服务配置里填写「网页访问地址」后，这里就会出现。")
            lab.setObjectName("Hint")
            self.quick_grid.addWidget(lab, 0, 0)
            return
        for i, (name, url, tag) in enumerate(entries):
            card, cl = widgets.card(padding=14, spacing=6)
            t = QLabel(name)
            t.setObjectName("SectionTitle")
            t.setWordWrap(True)
            u = QLabel(url)
            u.setObjectName("Hint")
            u.setWordWrap(True)
            row = QHBoxLayout()
            open_btn = QPushButton("打开网页")
            open_btn.setObjectName("Primary")
            open_btn.clicked.connect(lambda _c=False, x=url: QDesktopServices.openUrl(QUrl(x)))
            copy_btn = QPushButton("复制地址")
            copy_btn.setObjectName("Ghost")
            copy_btn.clicked.connect(lambda _c=False, x=url: QApplication.clipboard().setText(x))
            tagl = QLabel(tag)
            tagl.setStyleSheet(f"color:{theme.PURPLE if tag == '自动发现' else theme.TEXT_WEAK};font-size:11px;")
            row.addWidget(open_btn)
            row.addWidget(copy_btn)
            row.addStretch(1)
            row.addWidget(tagl)
            cl.addWidget(t)
            cl.addWidget(u)
            cl.addLayout(row)
            self.quick_grid.addWidget(card, i // 3, i % 3)

    # ------------------------------------------------------------ 设置
    def _page_settings(self) -> QWidget:
        w, lay = self._page()
        lay.addLayout(self._header("设置", "改动立即生效，全部存在本机"))

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 8, 0)
        bl.setSpacing(10)

        # 监控
        c1, l1 = widgets.card(padding=14, spacing=8)
        t = QLabel("监控")
        t.setObjectName("SectionTitle")
        l1.addWidget(t)
        self.set_monitor = QCheckBox("启用后台自动监控")
        self.set_monitor.setChecked(bool(self.settings.get("monitor_enabled")))
        l1.addWidget(self.set_monitor)

        r1 = QHBoxLayout()
        r1.addWidget(QLabel("检查间隔"))
        self.set_interval = QSpinBox()
        self.set_interval.setRange(5, 3600)
        self.set_interval.setValue(int(self.settings.get("interval_seconds") or 15))
        self.set_interval.setSuffix(" 秒")
        r1.addWidget(self.set_interval)
        r1.addStretch(1)
        l1.addLayout(r1)

        self.set_tray = QCheckBox("发现新的异常时弹托盘提醒")
        self.set_tray.setChecked(bool(self.settings.get("tray_notify")))
        l1.addWidget(self.set_tray)
        self.set_sys = QCheckBox("在服务列表里显示系统端口（svchost 等）")
        self.set_sys.setChecked(bool(self.settings.get("show_system_ports")))
        l1.addWidget(self.set_sys)
        bl.addWidget(c1)

        # 操作
        c2, l2 = widgets.card(padding=14, spacing=8)
        t2 = QLabel("操作与安全")
        t2.setObjectName("SectionTitle")
        l2.addWidget(t2)
        self.set_confirm = QCheckBox("停止 / 重启前需要确认（建议保持开启）")
        self.set_confirm.setChecked(bool(self.settings.get("confirm_dangerous", True)))
        l2.addWidget(self.set_confirm)
        r2 = QHBoxLayout()
        r2.addWidget(QLabel("启动后最多等"))
        self.set_startwait = QSpinBox()
        self.set_startwait.setRange(5, 300)
        self.set_startwait.setValue(int(self.settings.get("start_wait_seconds") or 45))
        self.set_startwait.setSuffix(" 秒")
        r2.addWidget(self.set_startwait)
        r2.addWidget(QLabel("停止后最多等"))
        self.set_stopwait = QSpinBox()
        self.set_stopwait.setRange(5, 120)
        self.set_stopwait.setValue(int(self.settings.get("stop_wait_seconds") or 20))
        self.set_stopwait.setSuffix(" 秒")
        r2.addWidget(self.set_stopwait)
        r2.addWidget(QLabel("健康检查超时"))
        self.set_httptimeout = QDoubleSpinBox()
        self.set_httptimeout.setRange(0.5, 30.0)
        self.set_httptimeout.setSingleStep(0.5)
        self.set_httptimeout.setValue(float(self.settings.get("http_timeout") or 2.0))
        self.set_httptimeout.setSuffix(" 秒")
        r2.addWidget(self.set_httptimeout)
        r2.addStretch(1)
        l2.addLayout(r2)
        note = QLabel("自动恢复默认关闭。只有你在单个服务上勾选「异常时尝试自动恢复」才会重启，"
                      "且每小时有限次。")
        note.setObjectName("Hint")
        note.setWordWrap(True)
        l2.addWidget(note)
        bl.addWidget(c2)

        # 数据
        c3, l3 = widgets.card(padding=14, spacing=8)
        t3 = QLabel("数据与备份")
        t3.setObjectName("SectionTitle")
        l3.addWidget(t3)
        paths_lab = QLabel(f"配置：{paths.REGISTRY_FILE}\n日志：{paths.LOG_DIR}\n备份：{paths.BACKUP_DIR}")
        paths_lab.setObjectName("Hint")
        paths_lab.setWordWrap(True)
        l3.addWidget(paths_lab)
        r3 = QHBoxLayout()
        b_open_data = QPushButton("打开数据目录")
        b_open_data.clicked.connect(lambda: os.startfile(str(paths.DATA_DIR)))  # noqa: S606
        b_open_log = QPushButton("打开应用日志")
        b_open_log.clicked.connect(lambda: dialogs.LogDialog("应用日志", str(paths.APPLOG_FILE), self).exec())
        b_export = QPushButton("导出配置")
        b_export.clicked.connect(self._export_config)
        b_import = QPushButton("导入配置")
        b_import.clicked.connect(self._import_config)
        for b in (b_open_data, b_open_log, b_export, b_import):
            r3.addWidget(b)
        r3.addStretch(1)
        l3.addLayout(r3)
        bl.addWidget(c3)

        # 快捷方式
        c4, l4 = widgets.card(padding=14, spacing=8)
        t4 = QLabel("启动方式")
        t4.setObjectName("SectionTitle")
        l4.addWidget(t4)
        tip4 = QLabel("程序默认不会自己加开机启动。需要时点下面按钮，只创建一个快捷方式，随时可删。")
        tip4.setObjectName("Hint")
        tip4.setWordWrap(True)
        l4.addWidget(tip4)
        r4 = QHBoxLayout()
        b_desk = QPushButton("创建桌面快捷方式")
        b_desk.clicked.connect(self._make_desktop_shortcut)
        b_startup = QPushButton("加入开机启动")
        b_startup.clicked.connect(self._make_startup_shortcut)
        b_rmstart = QPushButton("取消开机启动")
        b_rmstart.clicked.connect(self._remove_startup_shortcut)
        for b in (b_desk, b_startup, b_rmstart):
            r4.addWidget(b)
        r4.addStretch(1)
        l4.addLayout(r4)
        bl.addWidget(c4)

        # 关于
        c5, l5 = widgets.card(padding=14, spacing=6)
        t5 = QLabel("关于")
        t5.setObjectName("SectionTitle")
        l5.addWidget(t5)
        info = QLabel(
            f"{paths.APP_NAME} v{paths.APP_VERSION}\n"
            f"Python {os.sys.version.split()[0]}　·　PyQt6　·　psutil\n"
            f"当前权限：{'管理员' if control.is_elevated() else '普通用户（停系统服务可能失败）'}\n"
            "全部数据只在本机，不联网，不上传。"
        )
        info.setObjectName("Hint")
        info.setWordWrap(True)
        l5.addWidget(info)
        bl.addWidget(c5)
        bl.addStretch(1)
        scroll.setWidget(body)
        lay.addWidget(scroll, 1)

        # 变更即保存
        for wdg in (self.set_monitor, self.set_tray, self.set_sys, self.set_confirm):
            wdg.toggled.connect(self._save_settings)
        for wdg in (self.set_interval, self.set_startwait, self.set_stopwait):
            wdg.valueChanged.connect(self._save_settings)
        self.set_httptimeout.valueChanged.connect(self._save_settings)
        return w

    def _save_settings(self, *_a) -> None:
        s = dict(self.settings)
        s["monitor_enabled"] = self.set_monitor.isChecked()
        s["interval_seconds"] = int(self.set_interval.value())
        s["tray_notify"] = self.set_tray.isChecked()
        s["show_system_ports"] = self.set_sys.isChecked()
        s["confirm_dangerous"] = self.set_confirm.isChecked()
        s["start_wait_seconds"] = int(self.set_startwait.value())
        s["stop_wait_seconds"] = int(self.set_stopwait.value())
        s["http_timeout"] = float(self.set_httptimeout.value())
        self.settings = store.save_settings(s)
        if hasattr(self, "monitor"):
            self.monitor.interval = float(self.settings["interval_seconds"])
            self.monitor.set_paused(not self.settings["monitor_enabled"])
        if hasattr(self, "chk_sys") and self.chk_sys.isChecked() != s["show_system_ports"]:
            self.chk_sys.setChecked(s["show_system_ports"])

    # ------------------------------------------------------------ 快捷方式
    def _shortcut_target(self) -> tuple[str, str, str]:
        if paths.is_frozen():
            return os.sys.executable, "", str(paths.APP_DIR)
        pyw = Path(os.sys.executable).with_name("pythonw.exe")
        exe = str(pyw) if pyw.exists() else os.sys.executable
        script = str(paths.APP_DIR / "run.pyw")
        return exe, f'"{script}"', str(paths.APP_DIR)

    def _create_shortcut(self, lnk: Path, desc: str) -> tuple[bool, str]:
        target, args, workdir = self._shortcut_target()
        icon = self.assets.get("ico") or self.assets.get("png") or target
        ps = (
            "$W = New-Object -ComObject WScript.Shell;"
            f"$s = $W.CreateShortcut('{lnk}');"
            f"$s.TargetPath = '{target}';"
            f"$s.Arguments = '{args}';"
            f"$s.WorkingDirectory = '{workdir}';"
            f"$s.IconLocation = '{icon}';"
            f"$s.Description = '{desc}';"
            "$s.Save();"
        )
        rc, out = control._run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps], timeout=30)
        return rc == 0 and lnk.exists(), out

    def _shell_folder(self, csidl: int, fallback: Path) -> Path:
        """取 Windows 真实的重定向目录（桌面/启动可能被重定向到别的盘）。"""
        try:
            import ctypes
            buf = ctypes.create_unicode_buffer(1024)
            # SHGetFolderPathW(hwnd, csidl, token, flags, path)
            if ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf) == 0:
                p = Path(buf.value)
                if p.exists():
                    return p
        except Exception:
            pass
        return fallback

    def _desktop_dir(self) -> Path:
        return self._shell_folder(0x10, Path.home() / "Desktop")  # CSIDL_DESKTOPDIRECTORY

    def _startup_dir(self) -> Path:
        return self._shell_folder(
            0x07,  # CSIDL_STARTUP
            Path(os.environ.get("APPDATA", str(Path.home()))) /
            "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup")

    def _make_desktop_shortcut(self) -> None:
        lnk = self._desktop_dir() / f"{paths.APP_NAME}.lnk"
        ok, out = self._create_shortcut(lnk, "本机服务统一启停与监控")
        if ok:
            QMessageBox.information(self, "已创建", f"桌面快捷方式已创建：\n{lnk}")
        else:
            QMessageBox.warning(self, "创建失败", out or "未知原因")

    def _make_startup_shortcut(self) -> None:
        d = self._startup_dir()
        d.mkdir(parents=True, exist_ok=True)
        lnk = d / f"{paths.APP_NAME}.lnk"
        ok, out = self._create_shortcut(lnk, "登录后自动启动服务控制中心")
        if ok:
            QMessageBox.information(self, "已加入开机启动", f"下次登录会自动启动：\n{lnk}")
        else:
            QMessageBox.warning(self, "创建失败", out or "未知原因")

    def _remove_startup_shortcut(self) -> None:
        lnk = self._startup_dir() / f"{paths.APP_NAME}.lnk"
        try:
            if lnk.exists():
                lnk.unlink()
                QMessageBox.information(self, "已取消", "开机启动项已移除。")
            else:
                QMessageBox.information(self, "本来就没有", "没有找到开机启动快捷方式。")
        except Exception as e:
            QMessageBox.warning(self, "移除失败", str(e))

    # ------------------------------------------------------------ 监控
    def _start_monitor(self) -> None:
        self.monitor = MonitorThread(self)
        self.monitor.interval = float(self.settings.get("interval_seconds") or 15)
        self.monitor.snapshot_ready.connect(self.on_snapshot)
        self.monitor.set_paused(not self.settings.get("monitor_enabled", True))
        self.monitor.start()
        if not self.settings.get("monitor_enabled", True):
            self.btn_pause.setText("继续监控")

    def toggle_pause(self) -> None:
        paused = self.monitor.paused
        self.monitor.set_paused(not paused)
        self.btn_pause.setText("继续监控" if not paused else "暂停监控")
        self.status_label.setText("监控已暂停" if not paused else "监控已恢复")
        s = dict(self.settings)
        s["monitor_enabled"] = bool(paused)
        self.settings = store.save_settings(s)
        if hasattr(self, "set_monitor"):
            self.set_monitor.blockSignals(True)
            self.set_monitor.setChecked(self.settings["monitor_enabled"])
            self.set_monitor.blockSignals(False)

    def on_snapshot(self, snap: scanner.Snapshot) -> None:
        self.snap = snap
        s = snap.summary
        self.card_running.set_value(s.get("running", 0), f"共登记 {s.get('registered', 0)} 个服务")
        self.card_ok.set_value(s.get("healthy", 0), "含未配健康检查的")
        self.card_bad.set_value(s.get("unhealthy", 0), "端口在但健康检查失败")
        self.card_stop.set_value(s.get("stopped", 0), "登记了但没在跑")
        self.card_ports.set_value(s.get("port_count", 0),
                                  f"共 {s.get('listeners', 0)} 条监听记录（含 IPv4/IPv6 双栈）")
        self.card_disc.set_value(s.get("discovered", 0), "在跑但没登记")
        self.card_sys.set_value(s.get("system_ports", 0), "svchost 等系统进程")
        self.card_unmanaged.set_value(s.get("unmanaged", 0), "没有配置启停方式")

        ts = time.strftime("%H:%M:%S", time.localtime(snap.ts or time.time()))
        self.scan_label.setText(f"上次扫描 {ts} · 耗时 {snap.elapsed}s · "
                                f"{'手动' if False else '自动'}")
        self.side_status.setText(f"监听端口 {s.get('port_count', 0)} 个\n"
                                 f"自动发现 {s.get('discovered', 0)} 个\n"
                                 f"上次扫描 {ts}")
        if snap.error:
            self.status_label.setText(f"扫描出错：{snap.error}")

        sig = "|".join(f"{r['id']}:{r['status']}:{r['title']}:{r['pid']}"
                       for r in snap.all_rows())
        if sig != self._signature:
            self._signature = sig
            self._rebuild_list()
            if self.stack.currentWidget() is self.pages["diagnose"]:
                self._refresh_diagnose()
            self._refresh_quick()
        else:
            # 状态没变也要刷新「最后检查」时间
            row = self._current_row()
            if row:
                self._build_detail(row)
        self._fill_recent()
        self._notify_new_problems()
        self._maybe_auto_recover()

    def _notify_new_problems(self) -> None:
        bad = {s.rec["id"] for s in self.snap.services if s.status in ("unhealthy", "exited")}
        new = bad - self._last_bad
        self._last_bad = bad
        if not new or not self.settings.get("tray_notify", True):
            return
        for sid in new:
            st = next((x for x in self.snap.services if x.rec["id"] == sid), None)
            if not st:
                continue
            self.tray.showMessage(
                "服务异常", f"{st.rec.get('name')}（{st.rec.get('ip')}:{st.rec.get('port')}）\n{st.status_text}",
                QSystemTrayIcon.MessageIcon.Warning, 6000)

    def _maybe_auto_recover(self) -> None:
        if self._busy:
            return
        limit = int(self.settings.get("auto_recover_limit_per_hour") or 3)
        now = time.time()
        for s in self.snap.services:
            if not s.rec.get("auto_recover") or not s.rec.get("enabled"):
                continue
            if not _is_problem(s.status, s.rec):
                continue
            if s.rec.get("start_mode") == "none":
                continue
            hist = [t for t in self._recover_times.get(s.rec["id"], []) if now - t < 3600]
            if len(hist) >= limit:
                continue
            self._recover_times[s.rec["id"]] = hist + [now]
            rec = dict(s.rec)
            store.applog(f"自动恢复触发：{rec.get('name')}")
            self._run_action(lambda r=rec: control.restart_service(r), "自动恢复", rec.get("name"))
            break

    # ------------------------------------------------------------ 托盘
    def _init_tray(self) -> None:
        icon = self.windowIcon()
        if icon.isNull():
            icon = QIcon(widgets.icon_pixmap("list", theme.ACCENT, 32))
        self.tray = QSystemTrayIcon(icon, self)
        self.tray.setToolTip(paths.APP_NAME)
        menu = QMenu()
        act_show = QAction("显示主窗口", self)
        act_show.triggered.connect(lambda: (self.showNormal(), self.raise_(), self.activateWindow()))
        act_pause = QAction("暂停 / 恢复监控", self)
        act_pause.triggered.connect(self.toggle_pause)
        act_scan = QAction("立即刷新", self)
        act_scan.triggered.connect(lambda: self.monitor.wake(False))
        act_quit = QAction("退出", self)
        act_quit.triggered.connect(self.close)
        for a in (act_show, act_pause, act_scan):
            menu.addAction(a)
        menu.addSeparator()
        menu.addAction(act_quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _on_tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.showNormal()
            self.raise_()
            self.activateWindow()

    # ------------------------------------------------------------ 关闭
    def closeEvent(self, event):  # noqa: N802
        try:
            s = dict(self.settings)
            s["window_geometry"] = self.saveGeometry().toBase64().data().decode()
            self.settings = store.save_settings(s)
        except Exception:
            pass
        try:
            self.monitor.shutdown()
            self.monitor.wait(2500)
        except Exception:
            pass
        for w in list(self._workers):
            try:
                w.wait(500)
            except Exception:
                pass
        try:
            self.tray.hide()
        except Exception:
            pass
        event.accept()
