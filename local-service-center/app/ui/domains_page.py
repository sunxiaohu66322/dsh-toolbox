"""公网域名管理页 —— 「哪个域名 → 哪个端口 → 哪个项目」，一页看全。

为什么单独一页，而不只留在「本机服务」的中间栏：
  · 中间栏回答的是「选中这个服务，它挂了哪些域名」——得先知道选哪个服务；
  · 这一页回答的是「我一共有哪些域名、它们分别通不通、各自指向谁的哪个口」——
    是全局盘点，不需要先选中任何东西。两件事，两种看法。

数据全部来自 app/domains.py（台账 + 自动发现 + 实测核验），本页不自己造数据。
"""
from __future__ import annotations

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QColor, QGuiApplication, QDesktopServices
from PyQt6.QtCore import QUrl
from PyQt6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView,
                             QLabel, QLineEdit, QMenu, QMessageBox, QPushButton,
                             QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import domains as D
from . import theme, widgets


class _Worker(QThread):
    """把一个慢动作（批量核验 / 自动发现）放到后台，别冻界面。"""

    done = pyqtSignal(object)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:
        try:
            res = self._fn()
        except Exception as e:                     # 失败也要有回执，不许静默
            res = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        self.done.emit(res)


def _state_of(r: dict) -> tuple[str, str, str]:
    """返回 (文字, 颜色, 排序键)。判断只看实测结果，不猜。"""
    if (r.get("status") or "active") == "retired":
        return "已下架", theme.GRAY, "9"
    ok = r.get("public_ok")
    code = r.get("http_status") or 0
    if ok is True:
        return (f"通 · {code}" if code else "通", theme.ACCENT, "2")
    if ok is False:
        # 没有状态码 ⇒ 连 DNS 都没解析，别让它显示成一长串说明占满整列
        return (f"不通 · {code}" if code else "不通 · DNS", theme.DANGER, "0")
    return "未测", theme.TEXT_WEAK, "1"


def _multi_keys(rows: list[dict]) -> dict[tuple[str, int], int]:
    """同一域名下同一个端口出现多条 → 一个服务挂了多个入口，需要人确认哪个是主入口。

    注意：这不是「撞车」。撞车是同一个 host+path 被登记两次（那种在录入时就拦住了）。
    这里指的是一套系统在同一个域名下开了好几个门，时间一长就没人记得哪个还能用。
    返回 {(host, port): 入口条数}。
    """
    from collections import Counter
    c: Counter = Counter()
    for r in rows:
        if (r.get("status") or "active") != "active":
            continue
        if r.get("port"):
            c[(r.get("host") or "", int(r["port"]))] += 1
    return {k: n for k, n in c.items() if n > 1}


class DomainsPage(QWidget):
    """公网域名管理：域名台账 + 一键核验 + 复制给别的 AI。"""

    COLS = ["状态", "域名", "路径", "端口", "项目 / 服务", "链路", "最近核验"]

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: list[dict] = []
        self._multi: dict[tuple[str, int], int] = {}
        self._workers: list[_Worker] = []
        self._show_retired = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.setSpacing(10)

        # ---------------- 标题行
        head = QHBoxLayout()
        box = QVBoxLayout()
        box.setSpacing(1)
        t = QLabel("公网域名管理")
        t.setObjectName("PageTitle")
        self.sub = QLabel("每个域名指向哪个端口、哪个项目，以及现在通不通")
        self.sub.setObjectName("PageSub")
        box.addWidget(t)
        box.addWidget(self.sub)
        head.addLayout(box, 1)

        self.b_disc = QPushButton("自动发现")
        self.b_disc.setToolTip("只读 Cloudflare 隧道运行态、项目导航配置、服务登记；\n"
                               "不扫公网、不按名字猜，结果带来源与证据")
        self.b_disc.clicked.connect(self._discover)
        head.addWidget(self.b_disc)

        self.b_ver_fail = QPushButton("只核失败的")
        self.b_ver_fail.setToolTip("对不通的和还没测过的做 DNS / TLS / 公网可达检查")
        self.b_ver_fail.clicked.connect(lambda: self._verify(True))
        head.addWidget(self.b_ver_fail)

        self.b_ver_all = QPushButton("全部核验")
        self.b_ver_all.setObjectName("Primary")
        self.b_ver_all.clicked.connect(lambda: self._verify(False))
        head.addWidget(self.b_ver_all)

        self.b_ref = QPushButton("刷新")
        self.b_ref.clicked.connect(self.reload)
        head.addWidget(self.b_ref)
        lay.addLayout(head)

        # ---------------- 统计卡
        srow = QHBoxLayout()
        srow.setSpacing(10)
        self.c_all = widgets.StatCard("在用域名", "—", theme.INFO)
        self.c_ok = widgets.StatCard("公网通", "—", theme.ACCENT)
        self.c_fail = widgets.StatCard("公网不通", "—", theme.DANGER, "隧道在、端口没起，最常见")
        self.c_unk = widgets.StatCard("还没测过", "—", theme.TEXT_WEAK)
        self.c_multi = widgets.StatCard("同域多入口", "—", theme.WARN,
                                        "一套系统开了好几个门，容易记混")
        for c in (self.c_all, self.c_ok, self.c_fail, self.c_unk, self.c_multi):
            srow.addWidget(c, 1)
        lay.addLayout(srow)

        # ---------------- 过滤行
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.filter = QComboBox()
        self.filter.addItems(["全部", "只看连通", "只看不通", "只看未测", "只看有端口",
                              "只看没端口", "只看多入口"])
        self.filter.currentTextChanged.connect(lambda _t: self._fill())
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜域名 / 项目 / 服务名 / 端口…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t: self._fill())
        self.count_label = QLabel("")
        self.count_label.setObjectName("Tiny")
        bar.addWidget(self.filter, 0)
        bar.addWidget(self.search, 1)
        bar.addWidget(self.count_label, 0)
        lay.addLayout(bar)

        # ---------------- 表
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(False)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        self.table.itemDoubleClicked.connect(lambda it: self._open(it.data(Qt.ItemDataRole.UserRole)))
        hh = self.table.horizontalHeader()
        for i, mode in enumerate((
                QHeaderView.ResizeMode.Fixed,      # 状态
                QHeaderView.ResizeMode.Fixed,      # 域名
                QHeaderView.ResizeMode.Fixed,      # 路径
                QHeaderView.ResizeMode.Fixed,      # 端口
                QHeaderView.ResizeMode.Stretch,    # 项目/服务
                QHeaderView.ResizeMode.Fixed,      # 链路
                QHeaderView.ResizeMode.Fixed)):    # 最近核验
            hh.setSectionResizeMode(i, mode)
        self.table.setColumnWidth(0, 96)
        self.table.setColumnWidth(1, 296)
        self.table.setColumnWidth(2, 76)
        self.table.setColumnWidth(3, 58)
        self.table.setColumnWidth(5, 92)
        self.table.setColumnWidth(6, 116)
        lay.addWidget(self.table, 1)

        # ---------------- 底部
        brow = QHBoxLayout()
        brow.setSpacing(8)
        self.b_copy = QPushButton("复制说明给别的 AI")
        self.b_copy.setToolTip("把选中域名的完整说明复制成纯文本：域名、用途、端口、项目、证据")
        self.b_copy.clicked.connect(self._copy)
        self.b_open = QPushButton("浏览器打开")
        self.b_open.clicked.connect(self._open_current)
        self.b_retire = QPushButton("下架 / 恢复")
        self.b_retire.setObjectName("Ghost")
        self.b_retire.setToolTip("下架＝保留证据与历史，只是不再出现在列表里（不碰 DNS / 隧道）")
        self.b_retire.clicked.connect(self._toggle_retire)
        for b in (self.b_copy, self.b_open, self.b_retire):
            brow.addWidget(b)
        brow.addStretch(1)
        lay.addLayout(brow)

        self.hint = QLabel("")
        self.hint.setObjectName("Tiny")
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)

    # ------------------------------------------------------------ 数据
    def reload(self) -> None:
        try:
            self._rows = D.all_domains(include_retired=self._show_retired)
        except Exception as e:
            self._rows = []
            self.hint.setText(f"读台账失败：{type(e).__name__}: {e}")
        try:
            st = D.summary()
        except Exception:
            st = {}
        self.c_all.set_value(st.get("total", len(self._rows)),
                             f"已下架 {st.get('retired', 0)} 条不在列表里")
        self.c_ok.set_value(st.get("public_ok", 0))
        self.c_fail.set_value(st.get("public_fail", 0))
        self.c_unk.set_value(st.get("unverified", 0))
        self._multi = _multi_keys(self._rows)
        self.c_multi.set_value(len(self._multi),
                               "端口数：" + ("、".join(str(k[1]) for k in sorted(self._multi, key=lambda x: x[1]))
                                          if self._multi else "无"))
        self._fill()

    def _visible(self) -> list[dict]:
        mode = self.filter.currentText()
        q = (self.search.text() or "").strip().lower()
        out = []
        for r in self._rows:
            ok = r.get("public_ok")
            if mode == "只看连通" and ok is not True:
                continue
            if mode == "只看不通" and ok is not False:
                continue
            if mode == "只看未测" and ok is not None:
                continue
            if mode == "只看有端口" and not r.get("port"):
                continue
            if mode == "只看没端口" and r.get("port"):
                continue
            if mode == "只看多入口" and (r.get("host") or "", int(r.get("port") or 0)) not in self._multi:
                continue
            if q:
                hay = " ".join(str(r.get(k) or "") for k in
                               ("host", "url_path", "project_name", "service_name",
                                "purpose", "port", "upstream")).lower()
                if q not in hay:
                    continue
            out.append(r)
        out.sort(key=lambda r: (_state_of(r)[2], (r.get("host") or "")))
        return out

    def _fill(self) -> None:
        rows = self._visible()
        self.table.setRowCount(0)
        for r in rows:
            i = self.table.rowCount()
            self.table.insertRow(i)
            text, color, _k = _state_of(r)
            owner = r.get("project_name") or r.get("service_name") or "—"
            n_entry = self._multi.get((r.get("host") or "", int(r.get("port") or 0)))
            if n_entry:
                owner = f"{owner}（同域 {n_entry} 个入口）"
            cells = [
                text,
                r.get("host") or "（无域名）",
                r.get("url_path") or "/",
                str(r.get("port") or "—"),
                owner,
                D.LINK_TYPES.get(r.get("link_type") or "unknown", "未知"),
                (r.get("last_checked_at") or "—")[5:16] if r.get("last_checked_at") else "—",
            ]
            for c, val in enumerate(cells):
                it = QTableWidgetItem(val)
                if c in (0, 3):
                    it.setForeground(QColor(color))
                if c == 0:
                    it.setToolTip(r.get("biz_note") or "")
                if c == 4:
                    it.setToolTip(f"项目：{r.get('project_name') or '—'}\n"
                                  f"服务：{r.get('service_name') or '—'}\n"
                                  f"上游：{r.get('upstream') or '—'}\n"
                                  f"用途：{r.get('purpose') or '—'}")
                it.setData(Qt.ItemDataRole.UserRole, r.get("id"))
                self.table.setItem(i, c, it)
            self.table.setRowHeight(i, 26)
        self.count_label.setText(f"显示 {len(rows)} / {len(self._rows)} 条")
        if not rows:
            self.hint.setText("这一页没有可显示的域名。点「自动发现」从隧道与项目配置里读一遍，"
                              "或在「本机服务」里手工登记。" if not self._rows
                              else "当前筛选下没有条目，换个条件看看。")

    def _current(self) -> dict | None:
        row = self.table.currentRow()
        if row < 0:
            return None
        it = self.table.item(row, 0)
        if not it:
            return None
        return D.get(it.data(Qt.ItemDataRole.UserRole) or "") or None

    # ------------------------------------------------------------ 动作
    def _run(self, fn, label: str, after) -> None:
        """统一的后台执行：跑完自动回填，界面不卡。"""
        self.hint.setText(f"{label}…")
        for b in (self.b_disc, self.b_ver_all, self.b_ver_fail):
            b.setEnabled(False)
        w = _Worker(fn, self)

        def _done(res):
            for b in (self.b_disc, self.b_ver_all, self.b_ver_fail):
                b.setEnabled(True)
            try:
                after(res or {})
            finally:
                try:
                    self._workers.remove(w)
                except ValueError:
                    pass

        w.done.connect(_done)
        self._workers.append(w)
        w.start()

    def _verify(self, only_failed: bool) -> None:
        def _after(res: dict):
            if not res.get("ok"):
                self.hint.setText(f"核验失败：{res.get('error') or '未知原因'}")
                return
            self.reload()
            self.hint.setText(f"核验完成：检查 {res.get('checked', 0)} 条，"
                              f"通 {res.get('passed', 0)}，不通 {res.get('failed', 0)}")
        self._run(lambda: D.verify_all(only_failed=only_failed), "正在核验域名", _after)

    def _discover(self) -> None:
        def _after(res: dict):
            if not res.get("ok"):
                self.hint.setText(f"自动发现失败：{res.get('error') or '未知原因'}")
                return
            self.reload()
            m = res.get("merge") or {}
            add, upd, skip = m.get("added", 0), m.get("updated", 0), m.get("skipped", 0)
            self.hint.setText(
                f"自动发现完成：新增 {add} 条，更新 {upd} 条，跳过 {skip} 条"
                "（人工编辑过或已下架的不覆盖、不复活）")
        self._run(D.discover_and_merge, "正在从隧道与项目配置里发现域名", _after)

    def _copy(self) -> None:
        r = self._current()
        if not r:
            self.hint.setText("先在表里选一行。")
            return
        try:
            txt = D.copy_text(r["id"])
        except Exception as e:
            self.hint.setText(f"生成说明失败：{e}")
            return
        QGuiApplication.clipboard().setText(txt)
        self.hint.setText("已复制该域名的完整说明（可直接粘给别的 AI）")

    def _open(self, dom_id) -> None:
        r = D.get(dom_id or "")
        if not r:
            return
        url = D.url_of(r)
        if url:
            QDesktopServices.openUrl(QUrl(url))

    def _open_current(self) -> None:
        r = self._current()
        if not r:
            self.hint.setText("先在表里选一行。")
            return
        self._open(r["id"])

    def _toggle_retire(self) -> None:
        r = self._current()
        if not r:
            self.hint.setText("先在表里选一行。")
            return
        if (r.get("status") or "active") == "retired":
            res = D.restore(r["id"])
            self.hint.setText("已恢复这一条。" if res.get("ok") else "恢复失败。")
        else:
            ret = QMessageBox.question(
                self, "下架这个域名？",
                f"{D.url_of(r)}\n\n"
                "下架只动台账：保留证据与历史，不再出现在列表、不再参与自动发现与核验。\n"
                "不会碰 DNS、隧道或服务器配置。",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if ret != QMessageBox.StandardButton.Yes:
                return
            res = D.retire(r["id"], reason="人工在公网域名管理页下架")
            self.hint.setText("已下架（可以在「只看已下架」里找回来）。" if res.get("ok") else "下架失败。")
        self.reload()

    def _menu(self, pos) -> None:
        r = self._current()
        if not r:
            return
        m = QMenu(self)
        m.addAction("浏览器打开", self._open_current)
        m.addAction("复制说明给别的 AI", self._copy)
        m.addAction("只核验这一条", lambda: self._verify_one(r["id"]))

        def _tog():
            self._show_retired = not self._show_retired
            self.filter.setItemText(0, "全部（含已下架）" if self._show_retired else "全部")
            self.reload()
        m.addSeparator()
        m.addAction("隐藏已下架" if self._show_retired else "显示已下架", _tog)
        m.exec(self.table.viewport().mapToGlobal(pos))

    def _verify_one(self, dom_id: str) -> None:
        def _after(res: dict):
            if not res.get("ok"):
                self.hint.setText(f"核验失败：{res.get('error') or '未知原因'}")
                return
            self.reload()
            self.hint.setText(
                f"{res.get('host')}：DNS {'通' if res.get('dns_ok') else '不通'} · "
                f"TLS {'通' if res.get('tls_ok') else '不通'} · "
                f"HTTP {res.get('http_status') or '—'}")
        self._run(lambda: D.verify(dom_id), "正在核验这一条", _after)
