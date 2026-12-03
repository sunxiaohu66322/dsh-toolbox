"""应用图标：运行时用绘图生成，不依赖外部图片文件。"""
from __future__ import annotations

import struct
from pathlib import Path

from PyQt6.QtCore import QBuffer, QIODevice, QRectF, Qt
from PyQt6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPixmap

from .. import paths


def build_pixmap(size: int = 256) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(Qt.PenStyle.NoPen)

    grad = QLinearGradient(0, 0, size, size)
    grad.setColorAt(0.0, QColor("#13d271"))
    grad.setColorAt(1.0, QColor("#03a24c"))
    p.setBrush(QBrush(grad))
    pad = size * 0.04
    p.drawRoundedRect(QRectF(pad, pad, size - 2 * pad, size - 2 * pad), size * 0.23, size * 0.23)

    # 三条高度递增的白色状态条 + 一个圆点：代表「服务在跑」
    p.setBrush(QColor("#ffffff"))
    bar_w = size * 0.085
    gap = size * 0.055
    heights = (0.16, 0.30, 0.44)
    base_y = size * 0.70
    total = len(heights) * bar_w + (len(heights) - 1) * gap
    x0 = (size - total) / 2
    for i, h in enumerate(heights):
        hh = size * h
        p.drawRoundedRect(QRectF(x0 + i * (bar_w + gap), base_y - hh, bar_w, hh), bar_w / 2, bar_w / 2)
    p.setBrush(QColor(255, 255, 255, 66))
    p.drawEllipse(QRectF(size * 0.36, size * 0.26, size * 0.28, size * 0.28))
    p.setBrush(QColor("#ffffff"))
    p.drawEllipse(QRectF(size * 0.425, size * 0.325, size * 0.15, size * 0.15))
    p.end()
    return pm


def _png_bytes(pm: QPixmap) -> bytes:
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    pm.save(buf, "PNG")
    data = bytes(buf.data())
    buf.close()
    return data


def save_ico(pm: QPixmap, target: Path) -> bool:
    """写一个 PNG 载荷的 .ico（Windows Vista 以上原生支持）。"""
    try:
        png = _png_bytes(pm)
        w = h = pm.width()
        header = struct.pack("<HHH", 0, 1, 1)
        entry = struct.pack("<BBBBHHII", 0 if w >= 256 else w, 0 if h >= 256 else h, 0, 0,
                            1, 32, len(png), 22)
        target.write_bytes(header + entry + png)
        return True
    except Exception:
        return False


def ensure_assets() -> dict[str, str]:
    """生成 PNG / ICO 并返回路径；失败返回空字典（界面仍可用默认图标）。"""
    out: dict[str, str] = {}
    try:
        big = build_pixmap(256)
        png = paths.DATA_DIR / "app.png"
        big.save(str(png), "PNG")
        out["png"] = str(png)
        ico = paths.DATA_DIR / "app.ico"
        if save_ico(big, ico):
            out["ico"] = str(ico)
    except Exception:
        pass
    return out
