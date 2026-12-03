"""可复用小部件：绘制图标、状态点、服务行、统计卡。"""
from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt
from PyQt6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QPolygonF
from PyQt6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout,
                             QWidget)

from . import theme


def rgba(hex_color: str, alpha: float) -> str:
    c = QColor(hex_color)
    return f"rgba({c.red()},{c.green()},{c.blue()},{alpha})"


def icon_pixmap(kind: str, color: str = "#c9cdd4", size: int = 20) -> QPixmap:
    """用绘图生成简单线性图标，不依赖任何图片资源。"""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(QColor(color))
    pen.setWidthF(1.7)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    s = float(size)
    m = s * 0.19
    inner = s - 2 * m

    if kind == "home":
        for dx in (0, 1):
            for dy in (0, 1):
                w = inner / 2 - s * 0.07
                r = QRectF(m + dx * (inner / 2 + s * 0.02), m + dy * (inner / 2 + s * 0.02), w, w)
                p.drawRoundedRect(r, s * 0.09, s * 0.09)
    elif kind == "list":
        step = inner / 2
        for i in range(3):
            y = m + i * step
            p.drawEllipse(QPointF(m + s * 0.05, y + s * 0.01), s * 0.055, s * 0.055)
            p.drawLine(QPointF(m + s * 0.22, y + s * 0.01), QPointF(s - m, y + s * 0.01))
    elif kind == "sliders":
        step = inner / 2
        for i, x in enumerate((0.32, 0.62, 0.45)):
            y = m + i * step
            p.drawLine(QPointF(m, y + s * 0.01), QPointF(s - m, y + s * 0.01))
            p.drawEllipse(QPointF(s * x, y + s * 0.01), s * 0.075, s * 0.075)
    elif kind == "plus":
        p.drawRoundedRect(QRectF(m, m, inner, inner), s * 0.14, s * 0.14)
        p.drawLine(QPointF(s / 2, m + inner * 0.28), QPointF(s / 2, m + inner * 0.72))
        p.drawLine(QPointF(m + inner * 0.28, s / 2), QPointF(m + inner * 0.72, s / 2))
    elif kind == "archive":
        # 抽屉：上面一条盖子线 + 下面一个框 + 中间一个把手
        p.drawRect(QRectF(m, m + inner * 0.30, inner, inner * 0.70))
        p.drawLine(QPointF(m - s * 0.02, m + inner * 0.30),
                   QPointF(s - m + s * 0.02, m + inner * 0.30))
        p.drawLine(QPointF(s * 0.40, s * 0.55), QPointF(s * 0.60, s * 0.55))
    elif kind == "warn":
        path = [QPointF(s / 2, m), QPointF(s - m * 0.8, s - m * 0.9), QPointF(m * 0.8, s - m * 0.9)]
        p.drawPolygon(QPolygonF(path))
        p.drawLine(QPointF(s / 2, s * 0.38), QPointF(s / 2, s * 0.6))
        p.drawEllipse(QPointF(s / 2, s * 0.72), s * 0.035, s * 0.035)
    elif kind == "globe":
        p.drawEllipse(QRectF(m, m, inner, inner))
        p.drawLine(QPointF(m, s / 2), QPointF(s - m, s / 2))
        p.drawEllipse(QRectF(s * 0.33, m, s * 0.34, inner))
    elif kind == "link":
        # 链条：两段弧 + 中间一小段直线，表示「域名 ←→ 端口」的关联
        r1 = QRectF(m, m + inner * 0.26, inner * 0.62, inner * 0.48)
        r2 = QRectF(m + inner * 0.38, m + inner * 0.26, inner * 0.62, inner * 0.48)
        for r in (r1, r2):
            p.drawArc(r, 120 * 16, 300 * 16)
        p.drawLine(QPointF(s * 0.40, s / 2), QPointF(s * 0.60, s / 2))
    elif kind == "gear":
        p.drawEllipse(QRectF(m + inner * 0.18, m + inner * 0.18, inner * 0.64, inner * 0.64))
        for i in range(8):
            import math
            a = i * math.pi / 4
            cxx, cyy = s / 2, s / 2
            r1 = inner * 0.42
            r2 = inner * 0.52
            p.drawLine(QPointF(cxx + r1 * math.cos(a), cyy + r1 * math.sin(a)),
                       QPointF(cxx + r2 * math.cos(a), cyy + r2 * math.sin(a)))
    elif kind == "mail":
        # 信封：一个框 + 上面一个 V 形封口
        p.drawRoundedRect(QRectF(m, m + inner * 0.12, inner, inner * 0.72),
                          s * 0.08, s * 0.08)
        p.drawLine(QPointF(m, m + inner * 0.16), QPointF(s / 2, m + inner * 0.52))
        p.drawLine(QPointF(s / 2, m + inner * 0.52), QPointF(s - m, m + inner * 0.16))
    elif kind == "play":
        p.drawPolygon(QPolygonF([QPointF(m + inner * 0.15, m), QPointF(s - m, s / 2),
                                 QPointF(m + inner * 0.15, s - m)]))
    else:
        p.drawEllipse(QRectF(m, m, inner, inner))
    p.end()
    return pm


def icon(kind: str, color: str = "#c9cdd4", size: int = 20) -> QIcon:
    return QIcon(icon_pixmap(kind, color, size))


class Dot(QWidget):
    """一个纯色小圆点（状态灯）。"""

    def __init__(self, color: str = theme.GRAY, size: int = 9, parent=None):
        super().__init__(parent)
        self._color = color
        self._size = size
        self.setFixedSize(QSize(size, size))

    def set_color(self, color: str) -> None:
        self._color = color
        self.update()

    def paintEvent(self, _e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(self._color))
        p.drawEllipse(1, 1, self._size - 2, self._size - 2)
        p.end()


class Pill(QLabel):
    """圆角状态标签。"""

    def __init__(self, text: str = "", color: str = theme.GRAY, parent=None):
        super().__init__(text, parent)
        self.set_color(color)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

    def set_color(self, color: str) -> None:
        self.setStyleSheet(
            f"background:{rgba(color, 0.13)}; color:{color}; border-radius:9px;"
            f"padding:1px 8px; font-size:11px; font-weight:600;"
        )


class ServiceRow(QWidget):
    """服务列表里的一行。标题过长时自动省略，鼠标悬停看全名。"""

    def __init__(self, row: dict, parent=None):
        super().__init__(parent)
        self.row_data = row
        self._full_title = row.get("title") or "未命名"
        self.setObjectName("ServiceRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setToolTip(f"{self._full_title}\n{row.get('addr', '')}　{row.get('status_text', '')}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(11, 8, 11, 8)
        lay.setSpacing(3)

        top = QHBoxLayout()
        top.setSpacing(6)
        self.dot = Dot(row.get("color", theme.GRAY), 9)
        pinned = bool((row.get("rec") or {}).get("pinned"))
        self._star = "★ " if pinned else ""
        tags = list((row.get("rec") or {}).get("tags") or [])
        if tags:
            self.setToolTip(f"{self._full_title}\n{row.get('addr', '')}　{row.get('status_text', '')}"
                            f"\n标签：{' · '.join(tags)}")
        self.name = QLabel(("★ " if pinned else "") + self._full_title)
        self.name.setObjectName("RowName" if not pinned else "RowName")
        self.name.setMinimumWidth(40)
        self.name.setWordWrap(False)
        self.pill = Pill(row.get("status_short") or row.get("status_text", ""),
                         row.get("color", theme.GRAY))
        self.pill.setToolTip(row.get("status_text", ""))
        top.addWidget(self.dot, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self.name, 1)
        top.addWidget(self.pill, 0)
        lay.addLayout(top)

        bottom = QHBoxLayout()
        bottom.setSpacing(6)
        self.addr = QLabel(row.get("addr") or "")
        self.addr.setObjectName("RowAddr")
        pid = row.get("pid")
        meta = f"PID {pid}" if pid else ""
        if not row.get("managed"):
            meta = (meta + " · 仅监控") if meta else "仅监控"
        self.meta = QLabel(meta)
        self.meta.setObjectName("RowMeta")
        bottom.addWidget(self.addr, 0)
        bottom.addStretch(1)
        bottom.addWidget(self.meta, 0)
        lay.addLayout(bottom)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._elide()

    def _elide(self) -> None:
        fm = self.name.fontMetrics()
        star_w = fm.horizontalAdvance(self._star) if self._star else 0
        avail = max(40, self.width() - self.pill.sizeHint().width() - 42 - star_w)
        self.name.setText(self._star + fm.elidedText(
            self._full_title, Qt.TextElideMode.ElideRight, avail))


class StatCard(QFrame):
    """总览页的数字卡。"""

    def __init__(self, label: str, value: str = "—", color: str = theme.ACCENT,
                 hint: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("Card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(2)
        self.value = QLabel(value)
        self.value.setObjectName("StatValue")
        self.value.setStyleSheet(f"color:{color};")
        self.label = QLabel(label)
        self.label.setObjectName("StatLabel")
        self.hint = QLabel(hint)
        self.hint.setObjectName("Tiny")
        self.hint.setWordWrap(True)
        lay.addWidget(self.value)
        lay.addWidget(self.label)
        if hint:
            lay.addWidget(self.hint)
        self.setMinimumHeight(88)

    def set_value(self, value, hint: str | None = None) -> None:
        self.value.setText(str(value))
        if hint is not None:
            self.hint.setText(hint)


class DomainRow(QWidget):
    """关联域名栏里的一行：主机 + 路径 + 状态点 + 可信度标签。

    状态色只看「公网可达」的实测结果：通=绿、不通=红、未测=灰。
    """

    def __init__(self, rec: dict, parent=None):
        super().__init__(parent)
        self.rec = rec or {}
        self.setObjectName("DomainRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        host = self.rec.get("host") or "（无域名）"
        path = self.rec.get("url_path") or "/"
        port = self.rec.get("port") or 0
        purpose = self.rec.get("purpose") or ""
        ok = self.rec.get("public_ok")
        color = theme.GRAY
        if ok is True:
            color = getattr(theme, "SUCCESS", getattr(theme, "OK", theme.ACCENT))
        elif ok is False:
            color = getattr(theme, "DANGER", theme.PURPLE)
        self._ok_color = color
        self._conf = self.rec.get("confidence") or "draft"
        self.setToolTip(
            f"{host}{path}\n用途：{purpose or '—'}\n"
            f"端口：{port or '—'}　关联：{self.rec.get('link_type') or '—'}\n"
            f"可信：{self._conf}\n来源：{self.rec.get('source') or '—'}\n"
            f"证据：{(self.rec.get('evidence') or '—')[:300]}")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(9, 7, 9, 7)
        lay.setSpacing(2)

        top = QHBoxLayout()
        top.setSpacing(6)
        top.addWidget(Dot(color, 9), 0, Qt.AlignmentFlag.AlignVCenter)
        self.name = QLabel(host)
        self.name.setObjectName("RowName")
        top.addWidget(self.name, 1)
        skill = {"verified": "已核实", "inferred": "推断", "draft": "待确认"}.get(
            self._conf, self._conf)
        pcolor = {"verified": color, "inferred": getattr(theme, "WARN", theme.ACCENT),
                  "draft": theme.GRAY}.get(self._conf, theme.GRAY)
        top.addWidget(Pill(skill, pcolor), 0)
        lay.addLayout(top)

        bottom = QHBoxLayout()
        bottom.setSpacing(6)
        self.path = QLabel(path if path != "/" else "／")
        self.path.setObjectName("RowAddr")
        meta = f":{port}" if port else ""
        self.meta = QLabel(meta)
        self.meta.setObjectName("RowMeta")
        bottom.addWidget(self.path, 0)
        bottom.addStretch(1)
        bottom.addWidget(self.meta, 0)
        lay.addLayout(bottom)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        fm = self.name.fontMetrics()
        avail = max(40, self.width() - 100)
        self.name.setText(fm.elidedText(self.rec.get("host") or "（无域名）",
                                        Qt.TextElideMode.ElideRight, avail))


def card(*, padding: int = 14, spacing: int = 10) -> tuple[QFrame, QVBoxLayout]:
    """建一个白卡片，返回 (卡片, 布局)。"""
    f = QFrame()
    f.setObjectName("Card")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(padding, padding, padding, padding)
    lay.setSpacing(spacing)
    return f, lay


def hline() -> QFrame:
    f = QFrame()
    f.setFixedHeight(1)
    f.setStyleSheet(f"background:{theme.BORDER};")
    return f


def kv_row(key: str, value: str) -> QWidget:
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 1, 0, 1)
    lay.setSpacing(8)
    k = QLabel(key)
    k.setObjectName("KVKey")
    k.setFixedWidth(88)
    k.setAlignment(Qt.AlignmentFlag.AlignTop)
    v = QLabel(value if value else "—")
    v.setObjectName("KVVal")
    v.setWordWrap(True)
    v.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    lay.addWidget(k, 0)
    lay.addWidget(v, 1)
    return w
