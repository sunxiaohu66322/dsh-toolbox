"""界面配色与全局样式（浅色内容区 + 深色侧栏，仿微信电脑版的结构）。"""
from __future__ import annotations

ACCENT = "#07c160"        # 微信绿
ACCENT_DARK = "#06ad56"
SIDEBAR_BG = "#2b2f36"
SIDEBAR_HOVER = "#3a3f47"
SIDEBAR_ACTIVE = "#3f454e"
PAGE_BG = "#f2f3f5"
CARD_BG = "#ffffff"
BORDER = "#e4e6eb"
TEXT = "#1f2328"
TEXT_SUB = "#7d848c"
TEXT_WEAK = "#a4abb3"
DANGER = "#e5484d"
WARN = "#f5a524"
INFO = "#0a84ff"
PURPLE = "#7c5cff"
GRAY = "#8a8f99"

STYLE = f"""
QWidget {{
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI";
    font-size: 13px;
    color: {TEXT};
}}
QMainWindow, QDialog {{ background: {PAGE_BG}; }}

/* ---------- 左侧导航 ---------- */
#Sidebar {{ background: {SIDEBAR_BG}; }}
#Brand {{ color: #ffffff; font-size: 15px; font-weight: 600; }}
#BrandSub {{ color: #8b929c; font-size: 11px; }}
#NavBtn {{
    background: transparent; border: none; border-radius: 8px;
    color: #b7bdc6; text-align: left; padding: 9px 10px; font-size: 13px;
}}
#NavBtn:hover {{ background: {SIDEBAR_HOVER}; color: #ffffff; }}
#NavBtn:checked {{ background: {SIDEBAR_ACTIVE}; color: #ffffff; font-weight: 600; }}
#SideFoot {{ color: #767d87; font-size: 11px; }}

/* ---------- 卡片与面板 ---------- */
#Card {{ background: {CARD_BG}; border: 1px solid {BORDER}; border-radius: 10px; }}
#CardFlat {{ background: {CARD_BG}; border: 1px solid {BORDER}; border-radius: 10px; }}
#PageTitle {{ font-size: 19px; font-weight: 600; }}
#PageSub {{ color: {TEXT_SUB}; font-size: 12px; }}
#SectionTitle {{ font-size: 14px; font-weight: 600; }}
#Hint {{ color: {TEXT_SUB}; font-size: 12px; }}
#Tiny {{ color: {TEXT_WEAK}; font-size: 11px; }}
#StatValue {{ font-size: 26px; font-weight: 700; }}
#StatLabel {{ color: {TEXT_SUB}; font-size: 12px; }}
#ListPane {{ background: #fafbfc; border-right: 1px solid {BORDER}; }}
#RowName {{ font-size: 13.5px; font-weight: 600; }}
#RowAddr {{ color: {TEXT_SUB}; font-size: 11.5px; }}
#RowMeta {{ color: {TEXT_WEAK}; font-size: 11px; }}
#ServiceRow {{ background: transparent; border-radius: 8px; }}
#ServiceRow:hover {{ background: #eef1f4; }}
#KVKey {{ color: {TEXT_SUB}; font-size: 12px; }}
#KVVal {{ font-size: 12.5px; }}
#MiniTitle {{ color: {TEXT_SUB}; font-size: 12px; font-weight: 600; }}

/* ---------- 按钮 ---------- */
QPushButton {{
    background: #ffffff; border: 1px solid {BORDER}; border-radius: 7px;
    padding: 6px 14px; color: {TEXT};
}}
QPushButton:hover {{ background: #f4f6f8; border-color: #d3d7dd; }}
QPushButton:pressed {{ background: #e9ecf0; }}
QPushButton:disabled {{ color: {TEXT_WEAK}; background: #f7f8fa; }}
QPushButton#Primary {{ background: {ACCENT}; border: 1px solid {ACCENT}; color: #ffffff; font-weight: 600; }}
QPushButton#Primary:hover {{ background: {ACCENT_DARK}; border-color: {ACCENT_DARK}; }}
QPushButton#Primary:disabled {{ background: #b7e6c9; border-color: #b7e6c9; color: #ffffff; }}
QPushButton#Danger {{ color: {DANGER}; border-color: #f2c7c8; background: #fff7f7; }}
QPushButton#Danger:hover {{ background: #ffecec; }}
QPushButton#Ghost {{ background: transparent; border: 1px solid transparent; color: {TEXT_SUB}; }}
QPushButton#Ghost:hover {{ background: #eef1f4; color: {TEXT}; }}

/* ---------- 输入控件 ---------- */
QLineEdit, QPlainTextEdit, QSpinBox, QComboBox, QTableWidget, QTextEdit, QListWidget {{
    background: #ffffff; border: 1px solid {BORDER}; border-radius: 7px; padding: 5px 8px;
    selection-background-color: {ACCENT}; selection-color: #ffffff;
}}
QLineEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QComboBox:focus, QTextEdit:focus {{
    border-color: {ACCENT};
}}
QComboBox::drop-down {{ border: none; width: 20px; }}
QComboBox QAbstractItemView {{ background: #ffffff; border: 1px solid {BORDER}; selection-background-color: #e8f7ee; selection-color: {TEXT}; }}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled {{ background: #f5f6f7; color: {TEXT_WEAK}; }}

QListWidget {{ background: #fafbfc; border: none; padding: 4px; }}
QListWidget::item {{ border: none; margin: 1px 0; }}
QListWidget::item:selected {{ background: transparent; }}

QTableWidget {{ background: #ffffff; gridline-color: #f0f1f3; }}
QHeaderView::section {{ background: #fafbfc; border: none; border-bottom: 1px solid {BORDER}; padding: 7px 8px; color: {TEXT_SUB}; font-weight: 600; }}
QTableWidget::item {{ padding: 4px 6px; }}

QScrollArea {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #cfd4da; border-radius: 5px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: #b6bcc4; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: #cfd4da; border-radius: 5px; min-width: 30px; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}

QCheckBox {{ spacing: 7px; }}
QCheckBox::indicator {{ width: 15px; height: 15px; border: 1px solid #c6ccd3; border-radius: 4px; background: #ffffff; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}

QSplitter::handle {{ background: transparent; }}

QMessageBox {{ background: #ffffff; }}
QToolTip {{ background: #333a42; color: #ffffff; border: none; padding: 5px 8px; }}
"""
