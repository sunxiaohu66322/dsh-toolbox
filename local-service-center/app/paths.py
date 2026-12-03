"""本地服务控制中心 · 路径与全局常量

所有落盘位置集中在这里，方便整体搬迁。
"""
from __future__ import annotations

import getpass
import os
import sys
from datetime import datetime
from pathlib import Path

APP_NAME = "本地服务控制中心"
APP_VERSION = "1.6.0"   # GitHub 页加「自动同步状态 + 凭据体检」，上传前实测登录态（1.5.0 → 1.6.0）

def _project_root(start: Path) -> Path | None:
    """从给定目录往上找「含 run.pyw 与 app/paths.py」的目录。"""
    for p in [start, *start.parents]:
        if (p / "run.pyw").exists() and (p / "app" / "paths.py").exists():
            return p
    return None


# 代码目录：源码运行时是 app/ 的上一级；打包成 exe 后是 exe 所在目录。
# 但 exe 就在 <项目>\dist\ 里面 —— 如果各用各的 data/，源码改一份、exe 看另一份，
# 台账/登记立刻变成两套。所以打包后先往上找项目根，找到就共用那一份 data/。
if bool(getattr(sys, "frozen", False)):
    _exe_dir = Path(sys.executable).resolve().parent
    APP_DIR = _project_root(_exe_dir) or _exe_dir
else:
    APP_DIR = Path(__file__).resolve().parent.parent

DATA_DIR = APP_DIR / "data"
LOG_DIR = DATA_DIR / "logs"
BACKUP_DIR = DATA_DIR / "backups"

REGISTRY_FILE = DATA_DIR / "services.json"
SETTINGS_FILE = DATA_DIR / "settings.json"
RUNTIME_FILE = DATA_DIR / "runtime.json"
META_FILE = DATA_DIR / "discovered_meta.json"
OPLOG_FILE = LOG_DIR / "operations.jsonl"
APPLOG_FILE = LOG_DIR / "app.log"

for _d in (DATA_DIR, LOG_DIR, BACKUP_DIR):
    _d.mkdir(parents=True, exist_ok=True)


def now_str(fmt: str = "%Y-%m-%d %H:%M:%S") -> str:
    return datetime.now().strftime(fmt)


def stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def is_frozen() -> bool:
    """是否由打包后的 exe 运行。"""
    return bool(getattr(sys, "frozen", False))


def current_user() -> str:
    try:
        return getpass.getuser()
    except Exception:
        return os.environ.get("USERNAME", "")
