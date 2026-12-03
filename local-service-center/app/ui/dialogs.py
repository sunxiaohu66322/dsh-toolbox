"""对话框：服务登记/编辑、日志、进程信息、诊断结果。"""
from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFont, QGuiApplication
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                             QFileDialog, QFormLayout, QFrame, QHBoxLayout,
                             QLabel, QLineEdit, QMessageBox, QPlainTextEdit,
                             QPushButton, QScrollArea, QSpinBox, QTableWidget,
                             QTableWidgetItem, QVBoxLayout, QWidget)

from .. import control, paths, scanner, store
from . import theme, widgets


# ---------------------------------------------------------------- 服务编辑
class ServiceEditDialog(QDialog):
    """新增 / 编辑一条服务登记。字段按启动方式、停止方式动态显隐。"""

    def __init__(self, rec: dict | None = None, port: int | None = None,
                 prefill: dict | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("编辑服务配置" if rec and rec.get("id") else "登记新服务")
        self.setMinimumWidth(660)
        self.setMinimumHeight(680)
        self._rec = store._normalize(rec or {})
        if port and not self._rec["port"]:
            self._rec["port"] = int(port)
        if prefill:
            for k, v in prefill.items():
                if k in self._rec and v:
                    self._rec[k] = v
        self._rows: dict[str, int] = {}
        self._build()

    # -- helpers
    def _line(self, key: str, placeholder: str = "", browse: str = "") -> QWidget:
        box = QWidget()
        lay = QHBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        edit = QLineEdit(str(self._rec.get(key) or ""))
        edit.setPlaceholderText(placeholder)
        lay.addWidget(edit, 1)
        if browse:
            btn = QPushButton("浏览…")
            btn.setObjectName("Ghost")
            btn.clicked.connect(lambda: self._browse(edit, browse))
            lay.addWidget(btn, 0)
        setattr(self, f"w_{key}", edit)
        return box

    def _browse(self, edit: QLineEdit, kind: str) -> None:
        if kind == "file":
            f, _ = QFileDialog.getOpenFileName(self, "选择程序或脚本", "",
                                              "程序 (*.exe *.cmd *.bat *.ps1 *.py *.pyw);;所有文件 (*.*)")
        else:
            f = QFileDialog.getExistingDirectory(self, "选择目录")
        if f:
            edit.setText(f)

    def _add(self, form: QFormLayout, key: str, label: str, widget: QWidget) -> None:
        form.addRow(label, widget)
        self._rows[key] = form.rowCount() - 1

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 12)
        outer.setSpacing(10)

        tip = QLabel("带 * 的是必填。启动方式 / 停止方式决定「启动、停止、重启」按钮会真正执行什么。\n"
                     "不确定怎么填？先填端口保存，程序会把它当「仅监控」，只观察不操作。")
        tip.setObjectName("Hint")
        tip.setWordWrap(True)
        outer.addWidget(tip)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        form = QFormLayout(body)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(9)
        form.setContentsMargins(2, 2, 10, 2)

        self.w_name = QLineEdit(self._rec["name"])
        self.w_name.setPlaceholderText("例如：拆书看板")
        self._add(form, "name", "服务显示名称 *", self.w_name)

        ipbox = QWidget()
        iplay = QHBoxLayout(ipbox)
        iplay.setContentsMargins(0, 0, 0, 0)
        iplay.setSpacing(8)
        self.w_ip = QLineEdit(self._rec["ip"])
        self.w_ip.setPlaceholderText("127.0.0.1")
        self.w_port = QSpinBox()
        self.w_port.setRange(1, 65535)
        self.w_port.setValue(int(self._rec["port"]) or 0)
        iplay.addWidget(self.w_ip, 1)
        iplay.addWidget(QLabel("端口"))
        iplay.addWidget(self.w_port, 0)
        self._add(form, "addr", "本地地址 *", ipbox)

        self.w_kind = QComboBox()
        for k, v in store.KINDS.items():
            self.w_kind.addItem(v, k)
        self.w_kind.setCurrentIndex(max(0, self.w_kind.findData(self._rec["kind"])))
        self._add(form, "kind", "服务类型", self.w_kind)

        self._add(form, "health_url", "健康检查 URL（可选）",
                  self._line("health_url", "例如 http://127.0.0.1:9100/api/state"))

        form.addRow(widgets.hline())
        form.addRow(QLabel("<b>启动方式</b>"))
        self.w_start_mode = QComboBox()
        for k, v in store.START_MODES.items():
            self.w_start_mode.addItem(v, k)
        self.w_start_mode.setCurrentIndex(max(0, self.w_start_mode.findData(self._rec["start_mode"])))
        self._add(form, "start_mode", "启动方式", self.w_start_mode)
        self._add(form, "start_exe", "程序路径", self._line("start_exe", "例如 …\\pythonw.exe", "file"))
        self._add(form, "start_args", "启动参数", self._line("start_args", "例如 服务器.py --port 9100"))
        self._add(form, "start_cwd", "工作目录", self._line("start_cwd", "程序所在目录", "dir"))

        task_row = QWidget()
        tlay = QHBoxLayout(task_row)
        tlay.setContentsMargins(0, 0, 0, 0)
        tlay.setSpacing(6)
        self.w_task_name = QComboBox()
        self.w_task_name.setEditable(True)
        self.w_task_name.addItems(control.schedulable_tasks())
        self.w_task_name.setCurrentText(self._rec["task_name"])
        btn_task = QPushButton("刷新列表")
        btn_task.setObjectName("Ghost")
        btn_task.clicked.connect(self._reload_tasks)
        tlay.addWidget(self.w_task_name, 1)
        tlay.addWidget(btn_task, 0)
        self._add(form, "task_name", "计划任务名称", task_row)

        svc_row = QWidget()
        slay = QHBoxLayout(svc_row)
        slay.setContentsMargins(0, 0, 0, 0)
        slay.setSpacing(6)
        self.w_service_name = QComboBox()
        self.w_service_name.setEditable(True)
        self.w_service_name.addItems(control.windows_services())
        self.w_service_name.setCurrentText(self._rec["service_name"])
        btn_svc = QPushButton("刷新列表")
        btn_svc.setObjectName("Ghost")
        btn_svc.clicked.connect(self._reload_services)
        slay.addWidget(self.w_service_name, 1)
        slay.addWidget(btn_svc, 0)
        self._add(form, "service_name", "Windows 服务名", svc_row)

        self._add(form, "start_url", "启动接口地址", self._line("start_url", "例如 http://127.0.0.1:9100/api/start"))

        form.addRow(widgets.hline())
        form.addRow(QLabel("<b>停止方式</b>"))
        self.w_stop_mode = QComboBox()
        for k, v in store.STOP_MODES.items():
            self.w_stop_mode.addItem(v, k)
        self.w_stop_mode.setCurrentIndex(max(0, self.w_stop_mode.findData(self._rec["stop_mode"])))
        self._add(form, "stop_mode", "停止方式", self.w_stop_mode)
        self._add(form, "stop_exe", "停止命令路径", self._line("stop_exe", "留空表示不使用命令停止", "file"))
        self._add(form, "stop_args", "停止参数", self._line("stop_args", ""))
        self._add(form, "stop_cwd", "停止命令工作目录", self._line("stop_cwd", "", "dir"))

        form.addRow(widgets.hline())
        self._add(form, "log_path", "日志路径（可选）", self._line("log_path", "例如 …\\logs\\server.log", "file"))
        self._add(form, "web_url", "网页访问地址（可选）", self._line("web_url", "例如 http://127.0.0.1:9100/"))
        self.w_interval = QSpinBox()
        self.w_interval.setRange(5, 3600)
        self.w_interval.setValue(int(self._rec["interval"]) or 30)
        self.w_interval.setSuffix(" 秒")
        self._add(form, "interval", "检查间隔", self.w_interval)

        flags = QWidget()
        flay = QHBoxLayout(flags)
        flay.setContentsMargins(0, 0, 0, 0)
        flay.setSpacing(16)
        self.w_enabled = QCheckBox("启用监控")
        self.w_enabled.setChecked(bool(self._rec["enabled"]))
        self.w_auto = QCheckBox("异常时尝试自动恢复")
        self.w_auto.setChecked(bool(self._rec["auto_recover"]))
        self.w_auto.setToolTip("默认关闭。开启后，发现异常会尝试重启，并限制每小时次数。")
        self.w_expect = QCheckBox("期望常驻（没在跑就算故障）")
        self.w_expect.setChecked(bool(self._rec.get("expect_running", True)))
        self.w_expect.setToolTip(
            "勾选＝常驻服务，退出了就是故障，会排到列表最前面并在总览报异常。\n"
            "不勾＝按需启动（调试台、工具类），没在跑是正常状态，不算异常、不抢排位。"
        )
        flay.addWidget(self.w_enabled)
        flay.addWidget(self.w_auto)
        flay.addWidget(self.w_expect)
        flay.addStretch(1)
        self._add(form, "flags", "选项", flags)

        self.w_notes = QPlainTextEdit(self._rec["notes"])
        self.w_notes.setFixedHeight(58)
        self.w_notes.setPlaceholderText("备注：谁启动的、有没有守护进程、注意事项…")
        self._add(form, "notes", "备注", self.w_notes)

        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

        # 底部按钮
        bottom = QHBoxLayout()
        self.btn_learn = QPushButton("从当前端口进程学习启动命令")
        self.btn_learn.setObjectName("Ghost")
        self.btn_learn.setToolTip("读取正在监听该端口的真实进程，自动填入程序路径、参数和工作目录")
        self.btn_learn.clicked.connect(self._learn)
        self.btn_test = QPushButton("测试健康检查")
        self.btn_test.setObjectName("Ghost")
        self.btn_test.clicked.connect(self._test_health)
        bottom.addWidget(self.btn_learn)
        bottom.addWidget(self.btn_test)
        bottom.addStretch(1)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Save).setText("保存")
        bb.button(QDialogButtonBox.StandardButton.Save).setObjectName("Primary")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        bottom.addWidget(bb)
        outer.addLayout(bottom)

        self.w_start_mode.currentIndexChanged.connect(self._sync)
        self.w_stop_mode.currentIndexChanged.connect(self._sync)
        self._sync()

    def _reload_tasks(self) -> None:
        self.w_task_name.clear()
        self.w_task_name.addItems(control.schedulable_tasks())

    def _reload_services(self) -> None:
        self.w_service_name.clear()
        self.w_service_name.addItems(control.windows_services())

    def _sync(self) -> None:
        sm = self.w_start_mode.currentData()
        show = {
            "start_exe": sm == "command",
            "start_args": sm == "command",
            "start_cwd": sm == "command",
            "task_name": sm in ("scheduled_task",),
            "service_name": sm == "windows_service",
            "start_url": sm == "http_api",
        }
        stm = self.w_stop_mode.currentData()
        show["stop_exe"] = stm == "command"
        show["stop_args"] = stm == "command"
        show["stop_cwd"] = stm == "command"
        if stm in ("scheduled_task", "windows_service"):
            show["task_name"] = show.get("task_name") or stm == "scheduled_task"
            show["service_name"] = show.get("service_name") or stm == "windows_service"
            show["start_url"] = show.get("start_url") or stm == "http_api"
        for key, visible in show.items():
            idx = self._rows.get(key)
            if idx is not None:
                self.form_set_row_visible(idx, visible)

    def form_set_row_visible(self, idx: int, visible: bool) -> None:
        try:
            form: QFormLayout = self.findChild(QScrollArea).widget().layout()
            form.setRowVisible(idx, visible)
        except Exception:
            pass

    def _learn(self) -> None:
        port = self.w_port.value()
        try:
            info = control.learn_from_port(port)
        except control.SafetyError as e:
            QMessageBox.information(self, "学不到启动命令", str(e))
            return
        except Exception as e:
            QMessageBox.warning(self, "读取失败", str(e))
            return
        self.w_start_mode.setCurrentIndex(max(0, self.w_start_mode.findData("command")))
        self.w_start_exe.setText(info.get("start_exe") or info.get("exe") or "")
        self.w_start_args.setText(info.get("start_args") or "")
        self.w_start_cwd.setText(info.get("cwd") or "")
        if not self.w_name.text().strip():
            self.w_name.setText(info.get("name", "").replace(".exe", ""))
        self._sync()
        QMessageBox.information(
            self, "已填入启动方式",
            f"从 PID {info['pid']} 读取到：\n\n程序：{info.get('exe')}\n"
            f"命令：{info.get('cmdline')}\n目录：{info.get('cwd')}\n\n"
            "请核对后再保存。"
        )

    def _test_health(self) -> None:
        url = self.w_health_url.text().strip()
        if not url:
            QMessageBox.information(self, "没有健康检查地址", "这个字段是空的，测试不了。\n"
                                                            "只按端口是否监听来判断也可以。")
            return
        r = scanner.http_probe(url, 4.0)
        if r.get("ok"):
            QMessageBox.information(self, "健康检查通过",
                                    f"HTTP {r.get('status')}，耗时 {r.get('elapsed')} 秒"
                                    f"\n页面标题：{r.get('title') or '（无）'}")
        else:
            QMessageBox.warning(self, "健康检查失败",
                                f"{r.get('error') or r.get('status')}\n\n"
                                "可能原因：地址写错、服务没起、该地址需要登录。")

    def _save(self) -> None:
        name = self.w_name.text().strip()
        if not name:
            QMessageBox.warning(self, "需要名称", "请填写服务显示名称。")
            return
        rec = dict(self._rec)
        rec.update({
            "name": name,
            "ip": self.w_ip.text().strip() or "127.0.0.1",
            "port": int(self.w_port.value()),
            "kind": self.w_kind.currentData(),
            "health_url": self.w_health_url.text().strip(),
            "start_mode": self.w_start_mode.currentData(),
            "start_exe": self.w_start_exe.text().strip(),
            "start_args": self.w_start_args.text().strip(),
            "start_cwd": self.w_start_cwd.text().strip(),
            "task_name": self.w_task_name.currentText().strip(),
            "service_name": self.w_service_name.currentText().strip(),
            "start_url": self.w_start_url.text().strip(),
            "stop_mode": self.w_stop_mode.currentData(),
            "stop_exe": self.w_stop_exe.text().strip(),
            "stop_args": self.w_stop_args.text().strip(),
            "stop_cwd": self.w_stop_cwd.text().strip(),
            "log_path": self.w_log_path.text().strip(),
            "web_url": self.w_web_url.text().strip(),
            "interval": int(self.w_interval.value()),
            "enabled": self.w_enabled.isChecked(),
            "auto_recover": self.w_auto.isChecked(),
            "expect_running": self.w_expect.isChecked(),
            "notes": self.w_notes.toPlainText().strip(),
        })
        if rec["start_mode"] == "command" and not rec["start_exe"]:
            QMessageBox.warning(self, "缺少程序路径", "启动方式选了「执行程序 / 脚本」，但没有填程序路径。")
            return
        if rec["start_mode"] == "scheduled_task" and not rec["task_name"]:
            QMessageBox.warning(self, "缺少计划任务名", "启动方式选了「运行计划任务」，但没有填任务名称。")
            return
        if rec["start_mode"] == "windows_service" and not rec["service_name"]:
            QMessageBox.warning(self, "缺少服务名", "启动方式选了「启动 Windows 服务」，但没有填服务名。")
            return
        self.saved = store.upsert(rec)
        self.accept()


# ---------------------------------------------------------------- 日志
# ---------------------------------------------------------------- 域名登记
class DomainDialog(QDialog):
    """新增 / 编辑一条关联域名。

    只登记「控制中心这边的关联关系」——不写 DNS、不改隧道、不碰服务器配置。
    """

    def __init__(self, rec: dict | None = None, port: int = 0, service_id: str = "",
                 service_name: str = "", parent=None):
        super().__init__(parent)
        self._rec = dict(rec or {})
        self.setWindowTitle("编辑关联域名" if rec and rec.get("id") else "登记关联域名")
        self.setMinimumWidth(620)
        self._svc_id = service_id or self._rec.get("service_id") or ""
        self._svc_name = service_name or self._rec.get("service_name") or ""
        self._build(port)

    def _build(self, port: int) -> None:
        from .. import domains as _dm
        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        tip = QLabel("这里登记的是「控制中心里的关联关系」。移除或修改都不会动 DNS、隧道或服务器配置。")
        tip.setWordWrap(True)
        tip.setObjectName("Hint")
        lay.addWidget(tip)

        form = QFormLayout()
        form.setSpacing(8)

        self.w_host = QLineEdit(self._rec.get("host") or "")
        self.w_host.setPlaceholderText("nav.example.com（完整域名，不含 https://）")
        form.addRow("完整域名", self.w_host)

        self.w_self = ""
        self.w_path = QLineEdit(self._rec.get("url_path") or "/")
        self.w_path.setPlaceholderText("/ 或 /p/xxx")
        form.addRow("URL 路径", self.w_path)

        self.w_root = QLineEdit(self._rec.get("root_domain") or "")
        self.w_root.setPlaceholderText("留空自动从完整域名推断")
        form.addRow("根域名", self.w_root)

        self.w_purpose = QLineEdit(self._rec.get("purpose") or "")
        self.w_purpose.setPlaceholderText("一句话：这个域名对外提供什么")
        form.addRow("业务用途", self.w_purpose)

        self.w_desc = QPlainTextEdit(self._rec.get("description") or "")
        self.w_desc.setPlaceholderText("更细的说明：谁在用、为什么暴露、有什么前提")
        self.w_desc.setFixedHeight(64)
        form.addRow("说明", self.w_desc)

        self.w_port = QSpinBox()
        self.w_port.setRange(0, 65535)
        self.w_port.setValue(int(self._rec.get("port") or port or 0))
        form.addRow("关联端口", self.w_port)

        svc_txt = f"{self._svc_name}（{self._svc_id}）" if self._svc_name else \
                  (self._rec.get("service_name") or "（未关联）")
        self.w_svc = QLabel(svc_txt)
        self.w_svc.setWordWrap(True)
        form.addRow("关联服务", self.w_svc)

        self.w_proj = QLineEdit(self._rec.get("project_id") or "")
        self.w_proj.setPlaceholderText("正式项目 ID，如 p-b0e5dcc0；留空表示未归属项目")
        form.addRow("项目 ID", self.w_proj)

        self.w_projname = QLineEdit(self._rec.get("project_name") or "")
        self.w_projname.setPlaceholderText("项目显示名（可留空）")
        form.addRow("项目名称", self.w_projname)

        self.w_link = QComboBox()
        for k, v in _dm.LINK_TYPES.items():
            self.w_link.addItem(f"{v}（{k}）", k)
        self._select(self.w_link, self._rec.get("link_type") or "unknown")
        form.addRow("映射类型", self.w_link)

        self.w_upstream = QLineEdit(self._rec.get("upstream") or "")
        self.w_upstream.setPlaceholderText("http://127.0.0.1:9180")
        form.addRow("上游地址", self.w_upstream)

        self.w_access = QComboBox()
        for k, v in _dm.ACCESS_TYPES.items():
            self.w_access.addItem(f"{v}（{k}）", k)
        self._select(self.w_access, self._rec.get("access_type") or "unknown")
        form.addRow("访问权限", self.w_access)

        self.w_evidence = QPlainTextEdit(self._rec.get("evidence") or "")
        self.w_evidence.setPlaceholderText("证据：配置出处、截图路径、命令输出……"
                                          "没有证据的域名，可信状态请选「待确认」")
        self.w_evidence.setFixedHeight(64)
        form.addRow("证据", self.w_evidence)

        lay.addLayout(form)

        self.w_note = QLabel("保存后这条记录标记为「人工编辑」，自动发现不会再覆盖它。")
        self.w_note.setObjectName("Hint")
        self.w_note.setWordWrap(True)
        lay.addWidget(self.w_note)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                              | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("保存")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        bb.accepted.connect(self._on_ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    @staticmethod
    def _select(box: QComboBox, key: str) -> None:
        for i in range(box.count()):
            if box.itemData(i) == key:
                box.setCurrentIndex(i)
                return

    def _on_ok(self) -> None:
        host = (self.w_host.text() or "").strip()
        if not host:
            QMessageBox.warning(self, "缺少域名", "完整域名不能为空。")
            return
        if "://" in host or "/" in host:
            QMessageBox.warning(self, "格式不对",
                                "这里只填主机名（如 nav.example.com），"
                                "不要带 https:// 或路径；路径请填在「URL 路径」里。")
            return
        self.accept()

    def values(self) -> dict:
        path = (self.w_path.text() or "/").strip()
        if not path.startswith("/"):
            path = "/" + path
        return {
            "host": (self.w_host.text() or "").strip().lower(),
            "url_path": path,
            "root_domain": (self.w_root.text() or "").strip().lower(),
            "purpose": (self.w_purpose.text() or "").strip(),
            "description": (self.w_desc.toPlainText() or "").strip(),
            "port": int(self.w_port.value()),
            "service_id": self._svc_id,
            "service_name": self._svc_name,
            "project_id": (self.w_proj.text() or "").strip(),
            "project_name": (self.w_projname.text() or "").strip(),
            "link_type": self.w_link.currentData(),
            "upstream": (self.w_upstream.text() or "").strip(),
            "access_type": self.w_access.currentData(),
            "evidence": (self.w_evidence.toPlainText() or "").strip(),
        }


class LogDialog(QDialog):
    def __init__(self, title: str, path: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"查看日志 · {title}")
        self.resize(900, 620)
        self.path = path
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)

        head = QHBoxLayout()
        lab = QLabel(path or "（未配置日志路径）")
        lab.setObjectName("Hint")
        lab.setWordWrap(True)
        head.addWidget(lab, 1)
        btn_ref = QPushButton("刷新")
        btn_ref.clicked.connect(self.reload)
        btn_dir = QPushButton("打开所在文件夹")
        btn_dir.setObjectName("Ghost")
        btn_dir.clicked.connect(self._open_dir)
        head.addWidget(btn_ref)
        head.addWidget(btn_dir)
        lay.addLayout(head)

        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        f = QFont("Consolas")
        f.setPointSize(9)
        self.view.setFont(f)
        lay.addWidget(self.view, 1)
        self.reload()

    def reload(self) -> None:
        if not self.path:
            self.view.setPlainText("该服务没有配置日志路径。\n\n"
                                   "可以在「编辑服务配置」里填写日志文件路径，之后这里就能看最后 300 行。")
            return
        try:
            self.view.setPlainText(store.read_text_tail(self.path, max_lines=300))
        except FileNotFoundError as e:
            self.view.setPlainText(f"{e}\n\n提示：日志路径可能写错，或服务还没有产生日志。")
        except Exception as e:
            self.view.setPlainText(f"读取失败：{e}")

    def _open_dir(self) -> None:
        if not self.path:
            return
        import os
        p = Path(self.path)
        folder = p.parent if p.parent.exists() else Path.home()
        os.startfile(str(folder))  # noqa: S606


# ---------------------------------------------------------------- 进程信息
class ProcessDialog(QDialog):
    def __init__(self, title: str, pid: int | None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"进程信息 · {title}")
        self.resize(760, 460)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        rows = control.process_rows(pid)
        table = QTableWidget(len(rows), 2)
        table.setHorizontalHeaderLabels(["项目", "值"])
        table.verticalHeader().setVisible(False)
        table.horizontalHeader().setStretchLastSection(True)
        table.setColumnWidth(0, 130)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        for i, (k, v) in enumerate(rows):
            table.setItem(i, 0, QTableWidgetItem(k))
            table.setItem(i, 1, QTableWidgetItem(str(v)))
        table.resizeRowsToContents()
        lay.addWidget(table, 1)
        btns = QHBoxLayout()
        btns.addStretch(1)
        copy_btn = QPushButton("复制全部")
        copy_btn.setObjectName("Ghost")

        def _copy():
            text = "\n".join(f"{k}: {v}" for k, v in rows)
            QGuiApplication.clipboard().setText(text)

        copy_btn.clicked.connect(_copy)
        close = QPushButton("关闭")
        close.setObjectName("Primary")
        close.clicked.connect(self.accept)
        btns.addWidget(copy_btn)
        btns.addWidget(close)
        lay.addLayout(btns)


# ---------------------------------------------------------------- 诊断
class DiagnosisDialog(QDialog):
    def __init__(self, rec: dict, parent=None, allow_retry: bool = True):
        super().__init__(parent)
        self.rec = rec
        self.retry_requested = False
        self.setWindowTitle(f"诊断 · {rec.get('name')}")
        self.resize(820, 640)
        d = control.diagnose(rec)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 12)
        lay.setSpacing(10)

        color = {"ok": theme.ACCENT, "warn": theme.WARN, "error": theme.DANGER}.get(d.level, theme.INFO)
        head = QFrame()
        head.setObjectName("Card")
        hl = QVBoxLayout(head)
        hl.setContentsMargins(14, 12, 14, 12)
        title = QLabel(d.headline)
        title.setStyleSheet(f"font-size:15px;font-weight:600;color:{color};")
        title.setWordWrap(True)
        hl.addWidget(title)
        if d.port_owner:
            sub = QLabel(f"端口属主：{d.port_owner}")
            sub.setObjectName("Hint")
            hl.addWidget(sub)
        lay.addWidget(head)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 8, 0)
        bl.setSpacing(10)

        def section(name: str, items: list[str]) -> None:
            if not items:
                return
            card, cl = widgets.card(padding=12, spacing=4)
            t = QLabel(name)
            t.setObjectName("SectionTitle")
            cl.addWidget(t)
            for it in items:
                l = QLabel("· " + it)
                l.setWordWrap(True)
                l.setObjectName("KVVal")
                cl.addWidget(l)
            bl.addWidget(card)

        section("观察到的现象", d.findings)
        section("可能的原因", d.causes)
        section("可以做的事", d.actions)
        if d.log_tail:
            card, cl = widgets.card(padding=12, spacing=6)
            t = QLabel("最近的日志")
            t.setObjectName("SectionTitle")
            cl.addWidget(t)
            view = QPlainTextEdit()
            view.setReadOnly(True)
            view.setFixedHeight(190)
            f = QFont("Consolas")
            f.setPointSize(9)
            view.setFont(f)
            view.setPlainText(d.log_tail)
            cl.addWidget(view)
            bl.addWidget(card)
        bl.addStretch(1)
        scroll.setWidget(body)
        lay.addWidget(scroll, 1)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        if allow_retry and (d.can_retry or rec.get("start_mode") != "none"):
            btn = QPushButton("一键重试（重启该服务）")
            btn.setObjectName("Primary")
            btn.clicked.connect(self._retry)
            bottom.addWidget(btn)
        close = QPushButton("关闭")
        close.clicked.connect(self.accept)
        bottom.addWidget(close)
        lay.addLayout(bottom)

    def _retry(self) -> None:
        self.retry_requested = True
        self.accept()
