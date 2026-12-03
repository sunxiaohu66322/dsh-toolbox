"""GitHub 上传管理页 —— 把 DSH 里上传过的项目在桌面软件里统一列出来。

真源：I:\\DSHHome\\skills\\github-project-push\\registry.json（跨会话落盘的版本化登记表）。
上传动作：复用同 skill 的 scripts/sync.ps1，走本机 gh keyring 登录态，
软件本身不读取、不存储、不显示任何令牌明文。

设计要点（与既有 *_page.py 同构）：
- 只读登记表，不改动 DSH 侧的 registry.json（sync.ps1 成功后自己回写）。
- 上传在 QThread 里跑，界面不卡；期间按钮禁用、状态栏给进度。
- 历史表格直接读 registry.json 的 history 数组，按版本倒序。
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import QThread, Qt, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtCore import QUrl
from PyQt6.QtWidgets import (QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                             QPlainTextEdit, QPushButton, QTableWidget,
                             QTableWidgetItem, QVBoxLayout, QWidget)

from .. import paths
from . import theme, widgets

# 登记表真源（skill 落盘位置，跨会话持久）
REGISTRY = Path(r"I:\DSHHome\skills\github-project-push\registry.json")
SKILL_DIR = REGISTRY.parent
SYNC_SCRIPT = SKILL_DIR / "scripts" / "sync.ps1"


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _load_registry() -> dict:
    """读登记表。缺文件 / 坏 JSON 一律返回空结构，界面给提示而不是崩。"""
    try:
        if not REGISTRY.exists():
            return {"_error": f"找不到登记表：{REGISTRY}", "projects": {}}
        data = json.loads(REGISTRY.read_text(encoding="utf-8"))
        if not isinstance(data.get("projects"), dict):
            return {"_error": "登记表里没有 projects 段", "projects": {}}
        return data
    except Exception as e:
        return {"_error": f"{type(e).__name__}: {e}", "projects": {}}


def _pwsh_exe() -> str:
    """优先 pwsh 7；没有就退回 powershell 5.1。"""
    import shutil
    return shutil.which("pwsh") or shutil.which("powershell") or "powershell.exe"


AUTO_TASK = "GitHub每日自动同步"          # 计划任务名（daily_sync.vbs 由它拉起）
DAILY_STATE = SKILL_DIR / "logs" / "daily-state.json"


def _gh_auth_state(timeout: int = 20) -> tuple[bool, str]:
    """实测 gh 登录态。**这是上传失败的头号原因**（令牌过期），必须在上传前先问一次。

    2026-11-28 现场：keyring 里的 classic PAT 于 11-22 到期，gh auth status 报
    "The token in keyring is invalid"，而 sync.ps1 只回一句「gh 未登录」→ 界面看不出是令牌过期。
    """
    try:
        p = subprocess.run(["gh", "auth", "status"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout,
                           **_no_window_flags())
        txt = (p.stdout or "") + (p.stderr or "")
    except FileNotFoundError:
        return False, "本机找不到 gh 命令（GitHub CLI 未安装或不在 PATH）"
    except Exception as e:
        return False, f"调用 gh 失败：{type(e).__name__}: {e}"
    if "Logged in" in txt and "invalid" not in txt.lower():
        m = re.search(r"account\s+([\w.-]+)", txt)
        who = m.group(1) if m else ""
        return True, f"gh 已登录{('（' + who + '）') if who else ''}"
    m = re.search(r"invalid|expired|Failed to log in", txt, re.I)
    why = m.group(0) if m else "未登录"
    return False, f"GitHub 令牌失效（{why}）—— 去知识库《GitHub Token 总表.md》取有效 token，再跑 gh auth login --with-token"


def _auto_state() -> str:
    """一行「自动同步」状态：计划任务在不在、上次同步到哪天。"""
    parts = []
    try:
        p = subprocess.run(["schtasks", "/Query", "/TN", AUTO_TASK, "/FO", "LIST"],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=15, **_no_window_flags())
        parts.append("已开启（每天 06:30）" if p.returncode == 0 else "未开启")
    except Exception:
        parts.append("状态未知")
    try:
        st = json.loads(DAILY_STATE.read_text(encoding="utf-8-sig"))
        if isinstance(st, dict) and st:
            newest = sorted(str(v) for v in st.values() if v)[-1:]
            if newest:
                d = newest[0]
                parts.append(f"上次成功 {d[0:4]}-{d[4:6]}-{d[6:8]}")
    except Exception:
        pass
    return "自动同步：" + " · ".join(parts)


def _no_window_flags() -> dict:
    """Windows 上打包成无控制台窗口的程序再起子进程，必须显式要「不弹黑框」。"""
    if sys.platform != "win32":
        return {}
    return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}


def last_json_object(text: str) -> dict | None:
    """从混合输出里取最后一段完整 JSON 对象。

    sync.ps1 的回执是 ConvertTo-Json 的**多行美化输出**，不是单行；
    用括号平衡逐字符扫，忽略字符串里的括号，取最后一个能 json.loads 的对象。
    """
    found = None
    depth = 0
    start = -1
    in_str = False
    esc = False
    for i, ch in enumerate(text):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}":
            if depth > 0:
                depth -= 1
                if depth == 0 and start >= 0:
                    try:
                        obj = json.loads(text[start:i + 1])
                        if isinstance(obj, dict):
                            found = obj
                    except Exception:
                        pass
                    start = -1
    return found


class UploadThread(QThread):
    """后台跑 sync.ps1，界面只收信号。"""
    log = pyqtSignal(str)
    finished_ok = pyqtSignal(dict)
    finished_fail = pyqtSignal(str)

    def __init__(self, project: str, note: str, dry: bool = False, parent=None):
        super().__init__(parent)
        self.project = project
        self.note = note or f"{'预检' if dry else '本地服务控制中心一键上传'} · {_now()}"
        self._dry = dry
        self._buf: list[str] = []

    def run(self) -> None:
        try:
            if not SYNC_SCRIPT.exists():
                self.finished_fail.emit(f"找不到上传脚本：{SYNC_SCRIPT}")
                return
            # 上传前先实测登录态：令牌过期是上传失败的头号原因，
            # 不先问一次就只会拿到 sync.ps1 的一句「gh 未登录」，用户看不出该怎么办。
            ok_auth, why_auth = _gh_auth_state()
            self.log.emit(("凭据：" if ok_auth else "凭据 ✖ ") + why_auth)
            if not ok_auth:
                self.finished_fail.emit(why_auth)
                return
            cmd = [
                _pwsh_exe(), "-NoProfile", "-ExecutionPolicy", "Bypass",
                "-File", str(SYNC_SCRIPT),
                "-Project", self.project,
            ]
            if self._dry:
                cmd += ["-DryRun"]
            else:
                cmd += ["-Note", self.note]
            self.log.emit(("命令（预检）：" if self._dry else "命令：") +
                          " ".join(f'"{c}"' if " " in c else c for c in cmd))
            proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                **_no_window_flags(),
            )
            receipt = ""
            assert proc.stdout is not None
            for line in proc.stdout:
                line = line.rstrip("\r\n")
                if not line:
                    continue
                self._buf.append(line)
                self.log.emit(line)
            parsed = last_json_object("\n".join(self._buf))
            if parsed is not None:
                receipt = json.dumps(parsed, ensure_ascii=False)
            rc = proc.wait()
            if self._dry:
                if rc == 0 and receipt:
                    try:
                        d = json.loads(receipt)
                    except Exception as e:
                        self.finished_fail.emit(f"预检回执解析失败：{e}")
                        return
                    self.log.emit(f"预检结论：会出 {d.get('would_be_tag')} · "
                                  f"纳入 {d.get('included_files')} · secret_hits={d.get('secret_hits')}")
                    self.finished_ok.emit({"dry_run": True})
                else:
                    self.finished_fail.emit(f"预检退出码 {rc}" + ("" if receipt else "（没拿到 JSON 回执）"))
                return
            if rc != 0:
                self.finished_fail.emit(f"sync.ps1 退出码 {rc}（详见上面日志）")
                return
            if not receipt:
                self.finished_fail.emit("没拿到 sync.ps1 的 JSON 回执（可能无改动被跳过）")
                return
            try:
                data = json.loads(receipt)
            except Exception as e:
                self.finished_fail.emit(f"回执不是合法 JSON：{e}")
                return
            if data.get("skipped"):
                self.finished_ok.emit(data)  # 无实质改动，UI 会显示「没有新改动」
                return
            if not data.get("ok") or not data.get("head_match"):
                self.finished_fail.emit(data.get("reason") or "上传回执未通过（head_match 非 true）")
                return
            self.finished_ok.emit(data)
        except Exception as e:
            self.finished_fail.emit(f"{type(e).__name__}: {e}")


class GithubPage(QWidget):
    """「GitHub 上传」页：项目列表 / 一键上传新版本 / 上传历史 / 打开仓库。"""

    def __init__(self, win, parent=None):
        super().__init__(parent)
        self.win = win
        self._worker = None
        self._projects: dict = {}

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.setSpacing(12)

        head = QHBoxLayout()
        box = QVBoxLayout()
        box.setSpacing(1)
        t = QLabel("GitHub 上传")
        t.setObjectName("PageTitle")
        box.addWidget(t)
        s = QLabel("DSH 里上传过的项目都在这里 · 点一下自动传新版本 · 凭据只用本机登录态")
        s.setObjectName("PageSub")
        box.addWidget(s)
        head.addLayout(box, 1)
        btn_reload = QPushButton("刷新列表")
        btn_reload.clicked.connect(self.reload)
        head.addWidget(btn_reload)
        btn_open_reg = QPushButton("打开登记表")
        btn_open_reg.setToolTip(str(REGISTRY))
        btn_open_reg.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(REGISTRY))))
        head.addWidget(btn_open_reg)
        self.btn_auth = QPushButton("🔍 凭据体检")
        self.btn_auth.setToolTip("实测 gh 登录态（令牌过期时给出处理办法）")
        self.btn_auth.clicked.connect(self._check_auth)
        head.addWidget(self.btn_auth)
        lay.addLayout(head)

        # 自动同步状态条：让「每天扫一次」这件事在界面上看得见
        self.lbl_auto = QLabel("自动同步：读取中…")
        self.lbl_auto.setObjectName("Hint")
        lay.addWidget(self.lbl_auto)

        # 状态条
        self.lbl_state = QLabel("正在读取登记表…")
        self.lbl_state.setObjectName("Hint")
        self.lbl_state.setWordWrap(True)
        lay.addWidget(self.lbl_state)

        # 项目表格
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["项目", "仓库", "当前版本", "最近同步", "历史条数", "可见性"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 210)
        self.table.setColumnWidth(1, 250)
        self.table.setColumnWidth(2, 90)
        self.table.setColumnWidth(3, 150)
        self.table.setColumnWidth(4, 80)
        self.table.currentCellChanged.connect(lambda *_a: self._on_select())
        lay.addWidget(self.table, 2)

        # 上传区
        up_card, up = widgets.card(padding=14, spacing=8)
        up_title = QLabel("上传新版本")
        up_title.setObjectName("SectionTitle")
        up.addWidget(up_title)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(QLabel("说明："))
        self.note = QLineEdit()
        self.note.setPlaceholderText("这一版改了什么（可留空，默认写时间）")
        row.addWidget(self.note, 1)
        up.addLayout(row)

        brow = QHBoxLayout()
        brow.setSpacing(8)
        self.btn_upload = QPushButton("⬆ 上传选中的项目")
        self.btn_upload.setObjectName("Primary")
        self.btn_upload.clicked.connect(self._upload)
        self.btn_dry = QPushButton("预检（不真传）")
        self.btn_dry.setToolTip("跑 sync.ps1 -DryRun，只看会生成什么版本、有没有密钥命中")
        self.btn_dry.clicked.connect(self._dry_run)
        self.btn_repo = QPushButton("打开仓库")
        self.btn_repo.clicked.connect(self._open_repo)
        self.btn_chg = QPushButton("看改动记录")
        self.btn_chg.setToolTip("打开仓库根 CHANGELOG.md")
        self.btn_chg.clicked.connect(self._open_changelog)
        for b in (self.btn_upload, self.btn_dry, self.btn_repo, self.btn_chg):
            brow.addWidget(b)
        brow.addStretch(1)
        up.addLayout(brow)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setPlaceholderText("上传过程会显示在这里（只显示命令与回执，不显示任何密钥）")
        self.log.setFixedHeight(120)
        from PyQt6.QtGui import QFont
        f = QFont("Consolas")
        f.setPointSize(9)
        self.log.setFont(f)
        up.addWidget(self.log)
        lay.addWidget(up_card, 1)

        # 历史表格
        h_card, hl = widgets.card(padding=12, spacing=6)
        h_title = QLabel("上传历史（选中项目）")
        h_title.setObjectName("SectionTitle")
        hl.addWidget(h_title)
        self.hist = QTableWidget(0, 5)
        self.hist.setHorizontalHeaderLabels(["版本", "时间", "说明", "改动数", "提交 SHA"])
        self.hist.verticalHeader().setVisible(False)
        self.hist.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.hist.horizontalHeader().setStretchLastSection(True)
        self.hist.setColumnWidth(0, 60)
        self.hist.setColumnWidth(1, 155)
        self.hist.setColumnWidth(2, 460)
        self.hist.setColumnWidth(3, 70)
        hl.addWidget(self.hist, 1)
        lay.addWidget(h_card, 2)

        self.reload()

    # ---------------------------------------------------------------- 数据
    def _check_auth(self) -> None:
        """界面上的凭据体检：令牌过期时直接给出处理办法，而不是让上传静默失败。"""
        ok, why = _gh_auth_state()
        self.lbl_state.setText(("✔ 凭据正常 · " if ok else "✖ ") + why)
        if not ok:
            QMessageBox.warning(self, "GitHub 凭据不可用", why)

    def reload(self) -> None:
        data = _load_registry()
        try:
            self.lbl_auto.setText(_auto_state())
        except Exception:
            self.lbl_auto.setText("自动同步：状态未知")
        if data.get("_error"):
            self.lbl_state.setText("✖ " + data["_error"])
            self.table.setRowCount(0)
            self.hist.setRowCount(0)
            return
        self._projects = data.get("projects") or {}
        self.table.setRowCount(len(self._projects))
        for i, (key, p) in enumerate(self._projects.items()):
            hist = list(p.get("history") or [])
            vals = [
                key,
                str(p.get("repo") or ""),
                f"v{p.get('last_version') or 0}",
                str(p.get("last_sync") or "")[:19].replace("T", " "),
                str(len(hist)),
                str(p.get("visibility") or "").upper(),
            ]
            for j, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if j == 0:
                    it.setData(Qt.ItemDataRole.UserRole, key)
                self.table.setItem(i, j, it)
        self.lbl_state.setText(
            f"✔ 登记表里有 {len(self._projects)} 个项目 · 读取于 {_now()} · "
            "上传走本机 gh 登录态，软件不保存令牌")
        if self.table.rowCount():
            self.table.selectRow(0)
        else:
            self.hist.setRowCount(0)

    def _selected(self) -> tuple[str, dict] | tuple[None, None]:
        row = self.table.currentRow()
        if row < 0:
            return None, None
        it = self.table.item(row, 0)
        key = it.data(Qt.ItemDataRole.UserRole) if it else None
        if not key or key not in self._projects:
            return None, None
        return key, self._projects[key]

    def _on_select(self) -> None:
        key, p = self._selected()
        self.hist.setRowCount(0)
        if not p:
            return
        hist = list(p.get("history") or [])
        hist.sort(key=lambda h: int(h.get("version") or 0), reverse=True)
        self.hist.setRowCount(len(hist))
        for i, h in enumerate(hist):
            vals = [
                f"v{h.get('version') or ''}",
                str(h.get("time") or ""),
                str(h.get("note") or ""),
                str(h.get("changed") if h.get("changed") is not None else ""),
                str(h.get("sha") or "")[:12],
            ]
            for j, v in enumerate(vals):
                self.hist.setItem(i, j, QTableWidgetItem(v))

    # ---------------------------------------------------------------- 动作
    def _busy(self, on: bool, text: str = "") -> None:
        for b in (self.btn_upload, self.btn_dry, self.btn_repo, self.btn_chg):
            b.setEnabled(not on)
        if text:
            self.lbl_state.setText(text)
        try:
            self.win.status_label.setText(text or "就绪")
        except Exception:
            pass

    def _run_sync(self, project: str, note: str, dry: bool = False) -> None:
        if self._worker is not None and self._worker.isRunning():
            QMessageBox.information(self, "正在上传", "上一次上传还没结束，请等它跑完。")
            return
        self.log.clear()
        self._busy(True, ("正在预检：" if dry else "正在上传：") + project + " …")
        w = UploadThread(project, note, dry, self)
        w.log.connect(self._append_log)
        w.finished_ok.connect(self._on_ok)
        w.finished_fail.connect(self._on_fail)
        self._worker = w
        w.start()

    def _upload(self) -> None:
        key, _p = self._selected()
        if not key:
            QMessageBox.information(self, "先选一个项目", "在上面的列表里点一行再上传。")
            return
        if not QMessageBox.question(
                self, "确认上传",
                f"把「{key}」的本轮改动作为一个新版本传到 GitHub？\n\n"
                "没有实质改动时会自动跳过，不会制造空版本。",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            return
        self._run_sync(key, self.note.text().strip())

    def _dry_run(self) -> None:
        key, _p = self._selected()
        if not key:
            QMessageBox.information(self, "先选一个项目", "在上面的列表里点一行再预检。")
            return
        self._run_sync(key, self.note.text().strip(), dry=True)

    def _append_log(self, line: str) -> None:
        self.log.appendPlainText(line)

    def _on_ok(self, data: dict) -> None:
        if data.get("dry_run"):
            self._busy(False, "✔ 预检完成（没有真传，见日志）")
        elif data.get("skipped"):
            self._busy(False, "✔ 没有新改动，已跳过（不会制造空版本）")
        else:
            self._busy(False, f"✔ 已上传 {data.get('tag')} · HEAD 校验通过 · secret_hits=0")
            QMessageBox.information(
                self, "上传成功",
                f"{data.get('tag')} 已推送。\n仓库：{data.get('repo')}\n"
                f"改动 {data.get('changed_files')} 项 · 远端与本地一致。")
        self.reload()

    def _on_fail(self, msg: str) -> None:
        self._busy(False, "✖ " + msg)
        QMessageBox.warning(self, "上传没完成", msg + "\n\n详细过程见页面下方日志。")
        self.reload()

    def _repo_url(self) -> str:
        _key, p = self._selected()
        return "https://github.com/" + str((p or {}).get("repo") or "")

    def _open_repo(self) -> None:
        u = self._repo_url()
        if u.endswith("/"):
            return
        QDesktopServices.openUrl(QUrl(u))

    def _open_changelog(self) -> None:
        u = self._repo_url()
        if u.endswith("/"):
            return
        QDesktopServices.openUrl(QUrl(u + "/blob/main/CHANGELOG.md"))
