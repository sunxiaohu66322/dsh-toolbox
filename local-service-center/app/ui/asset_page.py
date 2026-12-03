"""资产台账页 —— 把原 101「资产管理器」(8090) 的 265 条资产重排成一页。

和原来那个网页的区别（这就是「重新设计格式」）：
  · 原来：一张大表 + 六种筛选堆在顶上，看不出哪条能用、哪条只是历史记录；
  · 现在：左边一列按「需关注 → 分类」排，右边一栏把路径、状态、标签、依赖、
    详情文档放在同一屏；并且明确标出「这条路径在本机是不是真的在」——
    原系统是 7 月做的健康检查，那只是历史快照，不是现在的结论。
"""
from __future__ import annotations

import threading
import time

from PyQt6.QtCore import QSize, Qt, QTimer
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QFrame, QHBoxLayout,
                             QLabel, QLineEdit, QListWidget, QListWidgetItem,
                             QPushButton, QScrollArea, QSizePolicy, QSplitter,
                             QTextBrowser, QVBoxLayout, QWidget)

from .. import assets as A
from .. import store
from . import theme, widgets


def _state_color(state: str) -> str:
    return {"local": theme.ACCENT, "missing": theme.WARN,
            "remote": theme.INFO, "empty": theme.GRAY,
            "unknown": theme.TEXT_WEAK}.get(state, theme.GRAY)


class AssetRow(QWidget):
    """资产列表的一行：名称 + 分类/主机 + 状态徽标。"""

    def __init__(self, asset: dict, state: str, parent=None):
        super().__init__(parent)
        self.asset = asset
        self.setObjectName("ServiceRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        title = asset.get("cn_name") or asset.get("name") or asset.get("id") or "未命名"
        self._full = title
        self.setToolTip(f"{title}\n{asset.get('path') or ''}")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(11, 7, 11, 7)
        lay.setSpacing(3)

        top = QHBoxLayout()
        top.setSpacing(6)
        top.addWidget(widgets.Dot(_state_color(state), 9), 0,
                      Qt.AlignmentFlag.AlignVCenter)
        self.name = QLabel(title)
        self.name.setObjectName("RowName")
        self.name.setMinimumWidth(40)
        att = A.attention_reasons(asset)
        pill = widgets.Pill("需关注" if att else "", theme.WARN)
        pill.setVisible(bool(att))
        pill.setToolTip("、".join(att))
        top.addWidget(self.name, 1)
        top.addWidget(pill, 0)
        lay.addLayout(top)

        bottom = QHBoxLayout()
        bottom.setSpacing(6)
        cat = QLabel(f"{asset.get('category') or '未分类'} · {asset.get('id') or ''}")
        cat.setObjectName("RowAddr")
        host = QLabel({"local": "本机", "missing": "路径缺失",
                       "remote": "101 上", "empty": "无路径"}.get(state, ""))
        host.setObjectName("RowMeta")
        bottom.addWidget(cat, 0)
        bottom.addStretch(1)
        bottom.addWidget(host, 0)
        lay.addLayout(bottom)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        fm = self.name.fontMetrics()
        avail = max(60, self.width() - 100)
        self.name.setText(fm.elidedText(self._full, Qt.TextElideMode.ElideRight, avail))


class AssetPage(QWidget):
    """资产台账整页。`reload()` 重新读盘并刷新。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: dict[str, dict] = {}
        self._current: str = ""
        self._data: dict = {"assets": [], "meta": {}}
        # 路径状态走缓存：不再每次点进来就现场问一遍盘（慢盘会卡住界面）
        self._cache: dict = A.load_path_cache()
        self._services: list[dict] = []
        self._scan_running = False
        self.on_open_service = None  # 主窗口注入：跳到「本机服务」并按它搜索
        self._timer = QTimer(self)
        self._timer.setInterval(700)
        self._timer.timeout.connect(self._poll_scan)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.setSpacing(10)

        # ---- 标题
        head = QHBoxLayout()
        head.setSpacing(10)
        box = QVBoxLayout()
        box.setSpacing(1)
        t = QLabel("资产台账")
        t.setObjectName("PageTitle")
        self.sub = QLabel("静态资料台账：项目目录、配置、文档、工具 —— 会跑起来的进程和端口在「本机服务」")
        self.sub.setObjectName("PageSub")
        box.addWidget(t)
        box.addWidget(self.sub)
        head.addLayout(box, 1)
        b_scan = QPushButton("重新扫描路径")
        b_scan.setToolTip("去盘上重新确认这 265 条路径还在不在（后台跑，不卡界面）")
        b_scan.clicked.connect(lambda: self._start_scan(force=True))
        self.b_scan = b_scan
        head.addWidget(b_scan)
        b_reload = QPushButton("刷新列表")
        b_reload.setObjectName("Primary")
        b_reload.setToolTip("只重读台账文件，不去扫盘")
        b_reload.clicked.connect(self.reload)
        head.addWidget(b_reload)
        lay.addLayout(head)

        self.scan_info = QLabel("")
        self.scan_info.setObjectName("Tiny")
        lay.addWidget(self.scan_info)

        # ---- 统计条
        srow = QHBoxLayout()
        srow.setSpacing(10)
        self.stat_total = widgets.StatCard("资产总数", "—", theme.ACCENT)
        self.stat_local = widgets.StatCard("本机路径可用", "—", theme.ACCENT_DARK,
                                           "能直接打开文件夹的")
        self.stat_att = widgets.StatCard("需关注", "—", theme.WARN, "异常 / 备份过期 / 有更新")
        self.stat_doc = widgets.StatCard("有详情文档", "—", theme.INFO)
        for c in (self.stat_total, self.stat_local, self.stat_att, self.stat_doc):
            srow.addWidget(c, 1)
        lay.addLayout(srow)

        # ---- 工具条
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索名称、路径、描述或标签…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t: self._rebuild())
        self.cat = QComboBox()
        self.cat.addItem("全部分类", "全部")
        self.cat.currentIndexChanged.connect(lambda _i: self._rebuild())
        self.only_att = QCheckBox("仅看需关注")
        self.only_att.stateChanged.connect(lambda _s: self._rebuild())
        self.count_label = QLabel("")
        self.count_label.setObjectName("Tiny")
        bar.addWidget(self.search, 1)
        bar.addWidget(self.cat, 0)
        bar.addWidget(self.only_att, 0)
        bar.addWidget(self.count_label, 0)
        lay.addLayout(bar)

        # ---- 左列表 + 右详情
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        self.list = QListWidget()
        self.list.setObjectName("ListPane")
        self.list.setUniformItemSizes(True)
        self.list.setSpacing(2)
        self.list.currentItemChanged.connect(self._on_select)
        ll.addWidget(self.list, 1)
        split.addWidget(left)

        self.detail_scroll = QScrollArea()
        self.detail_scroll.setWidgetResizable(True)
        self.detail_scroll.setFrameShape(QFrame.Shape.NoFrame)
        split.addWidget(self.detail_scroll)
        split.setSizes([330, 760])
        lay.addWidget(split, 1)

    # ------------------------------------------------------------ 数据
    def reload(self) -> None:
        self._data = A.load()
        rows = self._data["assets"]
        self._cache = A.load_path_cache()

        # 台账文件没变、路径缓存也没变 → 不重建这 265 行。
        # 重建一次约 0.2~2 秒（265 个自绘行对象），来回点几次就是白等几秒。
        try:
            stt = A.ASSETS_FILE.stat()
            sig = (stt.st_mtime_ns, stt.st_size, int(self._cache.get("ts") or 0))
        except Exception:
            sig = None
        if (sig and sig == getattr(self, "_sig", None)
                and rows and self.list.count() == len(rows)):
            self._update_scan_info()
            return
        self._sig = sig

        st = A.stats(rows)
        local = sum(1 for a in rows if A.state_of(a, self._cache)[0] == "local")
        try:
            self._services = store.load_registry()
        except Exception:
            self._services = []

        cur = self.cat.currentData()
        self.cat.blockSignals(True)
        self.cat.clear()
        self.cat.addItem(f"全部分类（{st['total']}）", "全部")
        for name, n in A.categories(rows):
            self.cat.addItem(f"{name}（{n}）", name)
        idx = self.cat.findData(cur) if cur else 0
        self.cat.setCurrentIndex(idx if idx >= 0 else 0)
        self.cat.blockSignals(False)

        self.stat_total.set_value(st["total"])
        self.stat_local.set_value(local, f"共 {st['total']} 条，占 {local * 100 // max(1, st['total'])}%")
        self.stat_att.set_value(st["attention"], "原系统 2026-05 的健康快照")
        self.stat_doc.set_value(st["with_doc"])

        meta = self._data.get("meta") or {}
        when = meta.get("migrated_at") or "—"
        self.sub.setText(
            f"静态资料台账 · 从 101 迁入（{when}）· 原系统最后扫描 "
            f"{(meta.get('last_scan') or '未知')[:10]} · 会跑起来的东西在「本机服务」页")
        # 缓存空 / 过期一天 → 后台扫一次；扫的过程中界面照常可用
        if not self._cache.get("ts") or time.time() - int(self._cache["ts"]) > A.PATH_TTL:
            self._start_scan()
        self._update_scan_info()
        self._rebuild()

    # ------------------------------------------------------------ 路径扫描（后台）
    def _start_scan(self, force: bool = False) -> None:
        if self._scan_running:
            return
        rows = list(self._data.get("assets") or [])
        if not rows:
            return
        self._scan_running = True
        self.b_scan.setEnabled(False)
        self._update_scan_info()
        self._timer.start()

        def work() -> None:
            try:
                A.save_path_cache(A.scan_paths(rows))
            except Exception:
                pass
            self._scan_running = False

        threading.Thread(target=work, name="asset-pathscan", daemon=True).start()

    def _poll_scan(self) -> None:
        if self._scan_running:
            return
        self._timer.stop()
        self._cache = A.load_path_cache()
        self.b_scan.setEnabled(True)
        local = sum(1 for a in self._data["assets"] if A.state_of(a, self._cache)[0] == "local")
        self.stat_local.set_value(
            local, f"共 {len(self._data['assets'])} 条，占 {local * 100 // max(1, len(self._data['assets']))}%")
        self._update_scan_info()
        self._rebuild()

    def _update_scan_info(self) -> None:
        text = A.cache_age_text(self._cache)
        if self._scan_running:
            text += "　·　正在后台重新扫描…"
        self.scan_info.setText(text)

    def _rebuild(self) -> None:
        rows = A.search(self._data["assets"],
                        q=self.search.text(),
                        category=self.cat.currentData() or "全部",
                        only_attention=self.only_att.isChecked())
        self._rows = {a.get("id") or "": a for a in rows}
        keep = self._current
        self.list.blockSignals(True)
        self.list.clear()
        for a in rows:
            aid = a.get("id") or ""
            state, _why = A.state_of(a, self._cache)
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, aid)
            item.setSizeHint(QSize(10, 52))
            self.list.addItem(item)
            self.list.setItemWidget(item, AssetRow(a, state))
        self.list.blockSignals(False)
        self.count_label.setText(f"显示 {len(rows)} / {len(self._data['assets'])} 条")

        if keep and keep in self._rows:
            self._select(keep)
        elif rows:
            self._select(rows[0].get("id") or "")
        else:
            self._show_empty("没有符合条件的资产")

    def _select(self, aid: str) -> None:
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.data(Qt.ItemDataRole.UserRole) == aid:
                self.list.setCurrentItem(it)
                return

    def _on_select(self, cur, _prev) -> None:
        if cur is None:
            return
        aid = cur.data(Qt.ItemDataRole.UserRole)
        self._current = aid
        a = self._rows.get(aid)
        if a:
            self._build_detail(a)

    def _show_empty(self, text: str) -> None:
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
    def _build_detail(self, a: dict) -> None:
        w = QWidget()
        w.setStyleSheet("background:#ffffff;")
        lay = QVBoxLayout(w)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(10)

        title = a.get("cn_name") or a.get("name") or a.get("id") or "未命名"
        h = QLabel(title)
        h.setObjectName("SectionTitle")
        h.setWordWrap(True)
        lay.addWidget(h)

        head2 = QHBoxLayout()
        head2.setSpacing(6)
        head2.addWidget(widgets.Pill(a.get("category") or "未分类", theme.INFO))
        head2.addWidget(widgets.Pill(
            A.STATUS_TEXT.get(a.get("status") or "", a.get("status") or "—"), theme.ACCENT))
        head2.addWidget(widgets.Pill(a.get("host") or "未知主机", theme.GRAY))
        for r in A.attention_reasons(a):
            head2.addWidget(widgets.Pill(r, theme.WARN))
        head2.addStretch(1)
        lay.addLayout(head2)

        # 路径 + 本机可用性（这是本页最要紧的一块）
        state, why = A.state_of(a, self._cache)
        path_card, pl = widgets.card(padding=12, spacing=6)
        pl.addWidget(widgets.kv_row("路径", a.get("path") or "—"))
        tip = QLabel(why)
        tip.setStyleSheet(f"color:{_state_color(state)}; font-size:12px;")
        tip.setWordWrap(True)
        pl.addWidget(tip)
        prow = QHBoxLayout()
        b_open = QPushButton("打开文件夹")
        b_open.setObjectName("Primary" if state == "local" else "Ghost")
        b_open.setEnabled(state == "local")
        b_open.clicked.connect(lambda _c=False, x=a: self._open(x))
        b_copy = QPushButton("复制路径")
        b_copy.clicked.connect(lambda _c=False, x=a: self._copy(x.get("path") or ""))
        b_cid = QPushButton("复制 ID")
        b_cid.clicked.connect(lambda _c=False, x=a: self._copy(x.get("id") or ""))
        for b in (b_open, b_copy, b_cid):
            prow.addWidget(b)
        prow.addStretch(1)
        pl.addLayout(prow)
        lay.addWidget(path_card)

        # 状态明细
        info_card, il = widgets.card(padding=12, spacing=2)
        checked = (a.get("checked") or "").strip()
        il.addWidget(widgets.kv_row(
            "健康", f"{A.HEALTH_TEXT.get(a.get('health') or '', a.get('health') or '—')}"
                    + (f"（{checked} 检查）" if checked else "")))
        il.addWidget(widgets.kv_row("备份", A.BACKUP_TEXT.get(a.get("backup") or "", a.get("backup") or "—")))
        il.addWidget(widgets.kv_row("更新", A.UPDATE_TEXT.get((a.get("update") or "").lower(),
                                                             a.get("update") or "—")))
        il.addWidget(widgets.kv_row("自启动", "是" if a.get("auto_start") else "否"))
        il.addWidget(widgets.kv_row("标签", " · ".join(a.get("tags") or []) or "—"))
        il.addWidget(widgets.kv_row("创建 / 更新",
                                    f"{a.get('created') or '—'} / {a.get('updated') or '—'}"))
        il.addWidget(widgets.kv_row("来源", a.get("source") or "—"))
        if a.get("desc"):
            il.addWidget(widgets.kv_row("说明", a.get("desc")))
        lay.addWidget(info_card)

        # 依赖关系
        dep = list(a.get("depends_on") or [])
        back = list(a.get("depended_by") or [])
        if dep or back:
            dcard, dl = widgets.card(padding=12, spacing=4)
            t = QLabel("依赖关系")
            t.setObjectName("MiniTitle")
            dl.addWidget(t)
            if dep:
                dl.addWidget(widgets.kv_row("依赖", " · ".join(dep)))
            if back:
                dl.addWidget(widgets.kv_row("被依赖", " · ".join(back)))
            lay.addWidget(dcard)

        # 和「本机服务」的关系：这里是目录，那边是进程+端口，别让人看两遍还不知道是不是同一个东西
        rel = A.related_services(a, self._services)
        rcard, rl = widgets.card(padding=12, spacing=4)
        t2 = QLabel("和「本机服务」的关系" + (f"（对上 {len(rel)} 条）" if rel else "（没有对应的服务）"))
        t2.setObjectName("MiniTitle")
        rl.addWidget(t2)
        hint2 = QLabel("资产 = 目录 / 文件（静态资料）；服务 = 端口 + 进程（会跑起来的东西）。"
                       "这两页按「路径」和「文字里写着的 127.0.0.1:端口」对账，不做名称猜测。")
        hint2.setObjectName("Hint")
        hint2.setWordWrap(True)
        rl.addWidget(hint2)
        for s in rel[:6]:
            row = QHBoxLayout()
            lab = QLabel(f"{s.get('name') or '未命名'} · 端口 {s.get('port') or '—'}")
            lab.setWordWrap(True)
            row.addWidget(lab, 1)
            b_go = QPushButton("去服务页看")
            b_go.setObjectName("Ghost")
            b_go.clicked.connect(lambda _c=False, x=s: self._jump_service(x))
            row.addWidget(b_go)
            rl.addLayout(row)
        if not rel:
            row = QHBoxLayout()
            tip3 = QLabel("这条本身只是一份资料目录，没有进程、没有端口。")
            tip3.setObjectName("Hint")
            row.addWidget(tip3, 1)
            b_find = QPushButton("按名称去服务页搜")
            b_find.setObjectName("Ghost")
            b_find.clicked.connect(lambda _c=False, x=a: self._jump_service({"name": x.get("name") or ""}))
            row.addWidget(b_find)
            rl.addLayout(row)
        lay.addWidget(rcard)

        # 详情文档
        text = A.read_doc(a)
        dcard, dl = widgets.card(padding=12, spacing=6)
        trow = QHBoxLayout()
        t = QLabel(f"详情文档（{a.get('doc') or '无'}）")
        t.setObjectName("MiniTitle")
        trow.addWidget(t, 1)
        if text:
            b_toggle = QPushButton("展开")
            b_toggle.setCheckable(True)
            trow.addWidget(b_toggle)
        dl.addLayout(trow)
        if text:
            view = QTextBrowser()
            view.setMinimumHeight(220)
            view.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
            try:
                view.setMarkdown(text)
            except Exception:
                view.setPlainText(text)
            view.setVisible(False)

            def _toggle(on: bool, v=view, b=b_toggle) -> None:
                v.setVisible(on)
                b.setText("收起" if on else "展开")
            b_toggle.toggled.connect(_toggle)
            dl.addWidget(view)
        else:
            hint = QLabel("这条资产没有详情文档（原系统的详情目录里没有对应 md）。")
            hint.setObjectName("Hint")
            hint.setWordWrap(True)
            dl.addWidget(hint)
        lay.addWidget(dcard)
        lay.addStretch(1)

        self.detail_scroll.setWidget(w)

    # ------------------------------------------------------------ 动作
    def _jump_service(self, s: dict) -> None:
        if callable(self.on_open_service):
            self.on_open_service(s)

    def _open(self, a: dict) -> None:
        ok, msg = A.open_folder(a)
        if not ok:
            self.sub.setText(f"打开失败：{msg}")

    def _copy(self, text: str) -> None:
        if not text:
            return
        QGuiApplication.clipboard().setText(text)
