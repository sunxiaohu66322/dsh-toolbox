"""通知开关页 —— 两条出站邮件链路的总开关。

链路是实测出来的，不是猜的（2026-10-28）：

  ① DSH 会话完成 → 通知中继\\中继.py（计划任务 DSH通知中继，127.0.0.1:8899）
       → 邮件 + 微信，受 中继配置.json 的「通道顺序」控制
  ② InkOS 每写完一章 → InkOS-Test\\_章节邮件守护.py（计划任务 DSH-邮件守护看门 每10分钟拉起）
       → _章节发邮件.py 把正文转 TXT 发邮箱（带附件）

两边共用的开关文件：通知中继\\通知开关.json。
**发送那一刻才判定**，所以这里点「暂停」：
  · 不用重启中继、不用停守护、不用卸载计划任务、不删任何代码
  · 章节那边暂停期间不写 _已发邮件.json，恢复后积压的章自动补发，一封不丢
  · 入站「回你邮件就干活」那条链不受影响（那是 邮件指令.py，另一个开关）
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QMessageBox,
                             QPushButton, QScrollArea, QSizePolicy,
                             QVBoxLayout, QWidget)

from . import theme, widgets

SWITCH_FILE = Path(r"G:\Users\Administrator\Documents\deepseek-harness"
                   r"\default-workspace\通知中继\通知开关.json")

# 与 通知开关.py 的 CHANNELS 保持同一份口径（那边改了这里要跟着改）。
CHANNELS = [
    {
        "key": "dsh_session",
        "title": "DSH 会话完成 → 邮件 / 微信",
        "desc": "每个对话跑完（含失败、待审批）发一条通知。走 中继.py。",
        "log": r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\通知中继\中继.log",
        "task": "DSH通知中继",
    },
    {
        "key": "inkos_chapter",
        "title": "InkOS 章节写完 → 邮件",
        "desc": "每写完一章把正文转 TXT 发到邮箱（带附件）。走 _章节邮件守护.py。",
        "log": r"J:\SimonApp\AI-Workspace\InkOS-Test\_logs\邮件守护.log",
        "task": "DSH-邮件守护看门",
    },
]

_DEFAULT = {"enabled": True, "note": "", "updated": ""}


def _读盘() -> dict:
    """读开关文件。文件不存在 / 坏了 → 全开（与 通知开关.py 同口径：宁可多发不可漏发）。"""
    try:
        值 = json.loads(SWITCH_FILE.read_text(encoding="utf-8"))
        return 值 if isinstance(值, dict) else {}
    except Exception:
        return {}


def 读开关(键: str) -> dict:
    项 = _读盘().get(键)
    项 = 项 if isinstance(项, dict) else {}
    return {"enabled": bool(项.get("enabled", True)),
            "note": str(项.get("note") or ""),
            "updated": str(项.get("updated") or "")}


def 写开关(键: str, 启用: bool, 原因: str = "") -> None:
    """原子写：临时文件 + replace，另一半进程不会读到半截 JSON。"""
    盘 = _读盘()
    项 = dict(盘.get(键) or {})
    项.update({"enabled": bool(启用), "note": str(原因 or ""),
               "updated": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
    盘[键] = 项
    SWITCH_FILE.parent.mkdir(parents=True, exist_ok=True)
    临时 = Path(str(SWITCH_FILE) + ".tmp")
    临时.write_text(json.dumps(盘, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(临时, SWITCH_FILE)


def _末行(路径: str, 特征: str) -> str:
    """日志里最后一条含特征的整行（拿不到就空）。只读尾部 200KB，不整文件吞进内存。"""
    try:
        p = Path(路径)
        if not p.exists():
            return ""
        size = p.stat().st_size
        with p.open("rb") as f:
            if size > 200_000:
                f.seek(size - 200_000)
            raw = f.read()
        for 行 in reversed(raw.decode("utf-8", errors="replace").splitlines()):
            if 特征 and 特征 in 行:
                return 行.strip()
        return ""
    except Exception:
        return ""


class NotifyPage(QWidget):
    """通知开关页：每条链路一张卡，卡里一个开关按钮 + 状态与最近一次发送。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: dict[str, dict] = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        head = QWidget()
        hb = QVBoxLayout(head)
        hb.setContentsMargins(20, 16, 20, 10)
        hb.setSpacing(6)
        t = QLabel("通知开关")
        t.setObjectName("PageTitle")
        hb.addWidget(t)
        sub = QLabel("暂停 ≠ 删除：代码、守护进程、计划任务全保留，随时可恢复。"
                     "开关在**发送那一刻**才判定，所以改完立即生效，不用重启任何服务。")
        sub.setObjectName("PageSub")
        sub.setWordWrap(True)
        hb.addWidget(sub)
        lay.addWidget(head)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(20, 4, 20, 16)
        bl.setSpacing(10)

        for ch in CHANNELS:
            bl.addWidget(self._卡片(ch))
        bl.addWidget(self._说明卡())
        bl.addStretch(1)
        scroll.setWidget(body)
        lay.addWidget(scroll, 1)

        self._timer = QTimer(self)
        self._timer.setInterval(5000)
        self._timer.timeout.connect(lambda: self.refresh() if self.isVisible() else None)
        self._timer.start()

    # ---------------------------------------------------------------- 卡片
    def _卡片(self, ch: dict) -> QFrame:
        card, cl = widgets.card(padding=14, spacing=8)
        key = ch["key"]

        row = QHBoxLayout()
        row.setSpacing(10)
        dot = widgets.Dot(theme.GRAY, 14)
        row.addWidget(dot, 0, Qt.AlignmentFlag.AlignVCenter)
        box = QVBoxLayout()
        box.setSpacing(1)
        name = QLabel(ch["title"])
        name.setObjectName("SectionTitle")
        box.addWidget(name)
        state = QLabel("读取中…")
        state.setObjectName("Hint")
        state.setWordWrap(True)
        box.addWidget(state)
        row.addLayout(box, 1)

        btn = QPushButton("—")
        btn.setMinimumHeight(38)
        btn.setMinimumWidth(120)
        btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        btn.clicked.connect(lambda _c=False, k=key: self._toggle(k))
        row.addWidget(btn, 0)
        cl.addLayout(row)

        desc = QLabel(ch["desc"])
        desc.setObjectName("Hint")
        desc.setWordWrap(True)
        cl.addWidget(desc)

        last = QLabel("")
        last.setObjectName("Tiny")
        last.setWordWrap(True)
        last.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        cl.addWidget(last)

        # 附：打开日志 / 看进程在不在
        brow = QHBoxLayout()
        brow.setSpacing(8)
        b_log = QPushButton("打开日志")
        b_log.setObjectName("Ghost")
        b_log.clicked.connect(lambda _c=False, p=ch["log"]: self._open_log(p))
        b_dir = QPushButton("打开所在目录")
        b_dir.setObjectName("Ghost")
        b_dir.clicked.connect(lambda _c=False, p=ch["log"]: self._open_dir(p))
        brow.addWidget(b_log)
        brow.addWidget(b_dir)
        brow.addStretch(1)
        cl.addLayout(brow)

        self.rows[key] = {"dot": dot, "state": state, "btn": btn,
                          "last": last, "ch": ch}
        return card

    def _说明卡(self) -> QFrame:
        card, cl = widgets.card(padding=14, spacing=6)
        t = QLabel("这三件事要说清楚")
        t.setObjectName("SectionTitle")
        cl.addWidget(t)
        for 行 in (
            "· 暂停期间**没有任何东西被删**：中继、章节守护、计划任务都照常在跑，"
            "只是发送前被开关拦下。想彻底停某个服务，去「本机服务」页停它。",
            "· 章节邮件暂停时**不会记为已发**，所以恢复开关后积压的章会自动一封封补发；"
            "补发时也只发那期间新写的章，已经发过的不重发。",
            "· 这里只管**往外发**。你回一封信让它干活那条链（邮件指令）没在这里，"
            "那是另一个开关：通知中继\\中继配置.json 的 指令.启用。",
        ):
            lab = QLabel(行)
            lab.setObjectName("Hint")
            lab.setWordWrap(True)
            cl.addWidget(lab)
        path = QLabel(f"开关文件：{SWITCH_FILE}")
        path.setObjectName("Tiny")
        path.setWordWrap(True)
        path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        cl.addWidget(path)
        return card

    # ---------------------------------------------------------------- 交互
    def _toggle(self, key: str) -> None:
        现 = 读开关(key)
        要开 = not 现["enabled"]
        原因 = ""
        if not 要开:
            名字 = next(c["title"] for c in CHANNELS if c["key"] == key)
            ret = QMessageBox.question(
                self, "暂停通知",
                f"暂停「{名字}」？\n\n"
                "· 代码 / 守护进程 / 计划任务都不动，随时可恢复\n"
                "· 立即生效，不用重启任何服务\n"
                "· 期间产生的章节不会被记为已发，恢复后自动补发",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes)
            if ret != QMessageBox.StandardButton.Yes:
                return
        写开关(key, 要开, 原因)
        self.refresh()
        try:
            mw = self.window()          # 顶层就是 MainWindow，比 parent() 可靠
            if hasattr(mw, "status_label"):
                mw.status_label.setText(("已恢复：" if 要开 else "已暂停：") + key)
        except Exception:
            pass

    def _open_log(self, 路径: str) -> None:
        try:
            if Path(路径).exists():
                os.startfile(路径)  # noqa: S606
            else:
                QMessageBox.information(self, "没有日志", f"这个日志还不存在：\n{路径}")
        except Exception as e:
            QMessageBox.warning(self, "打不开", str(e))

    def _open_dir(self, 路径: str) -> None:
        try:
            d = str(Path(路径).parent)
            Path(d).mkdir(parents=True, exist_ok=True)
            os.startfile(d)  # noqa: S606
        except Exception as e:
            QMessageBox.warning(self, "打不开", str(e))

    # ---------------------------------------------------------------- 刷新
    def refresh(self) -> None:
        for key, r in self.rows.items():
            项 = 读开关(key)
            ch = r["ch"]
            on = 项["enabled"]
            r["dot"].set_color(theme.ACCENT if on else theme.WARN)
            文字 = "🟢 正在发送" if on else "🔴 已暂停"
            if 项["updated"]:
                文字 += f"　｜　最后改动 {项['updated']}"
            if 项["note"]:
                文字 += f"　｜　{项['note']}"
            r["state"].setText(文字)
            r["state"].setStyleSheet(f"color:{theme.ACCENT if on else theme.WARN};")
            r["btn"].setText("暂停" if on else "恢复发送")
            r["btn"].setObjectName("Danger" if on else "Primary")
            r["btn"].style().unpolish(r["btn"])
            r["btn"].style().polish(r["btn"])

            特征 = "已投递" if key == "dsh_session" else "已发出"
            末 = _末行(ch["log"], 特征)
            拦 = ""
            if not on:
                拦 = _末行(ch["log"], "暂停" if key != "dsh_session" else "已暂停")
            片段 = []
            if 拦:
                片段.append(f"最近被拦：{拦}")
            if 末:
                片段.append(f"上次发送：{末}")
            r["last"].setText("　\n".join(片段) if 片段 else "（日志里还没有发送记录）")
