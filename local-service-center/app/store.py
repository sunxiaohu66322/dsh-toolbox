"""服务登记的持久化：配置、设置、运行态、操作日志、配置备份/恢复。

设计原则：
  · 所有写入先备份（保留最近 30 份），再原子替换，避免半截文件。
  · 配置只落在本机 data/ 下，不联网。
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Iterable

from . import paths

_LOCK = threading.RLock()

# 服务登记的可选枚举（界面下拉框直接读这里）
KINDS = {
    "dev_server": "开发服务（Python / Node 等）",
    "app_process": "普通应用进程",
    "windows_service": "Windows 系统服务",
    "scheduled_task": "计划任务拉起",
    "http_api": "HTTP 接口",
    "monitor_only": "仅监控（未配置启停）",
}

START_MODES = {
    "none": "不提供启动（仅监控）",
    "command": "执行程序 / 脚本",
    "scheduled_task": "运行计划任务",
    "windows_service": "启动 Windows 服务",
    "http_api": "调用 HTTP 接口",
}

STOP_MODES = {
    "none": "不提供停止（仅监控）",
    "pid": "结束监听该端口的进程",
    "command": "执行停止命令 / 脚本",
    "scheduled_task": "结束计划任务",
    "windows_service": "停止 Windows 服务",
    "http_api": "调用 HTTP 接口",
}

SERVICE_TEMPLATE: dict[str, Any] = {
    "id": "",
    "name": "",
    "ip": "127.0.0.1",
    "port": 0,
    "health_url": "",
    "kind": "dev_server",
    # 启动
    "start_mode": "none",
    "start_exe": "",
    "start_args": "",
    "start_cwd": "",
    "task_name": "",
    "service_name": "",
    "start_url": "",
    # 停止
    "stop_mode": "none",
    "stop_exe": "",
    "stop_args": "",
    "stop_cwd": "",
    # 其它
    "log_path": "",
    "web_url": "",
    "interval": 30,
    "enabled": True,
    "auto_recover": False,
    # 期望常驻：True=退出即视为故障（默认，适合常驻服务）
    # False=按需启动（调试台/工具类），没在跑是正常状态，不算异常、不抢列表排位
    "expect_running": True,
    # 台账视角：置顶（从旧端口管理器迁入，置顶的排在列表最前）
    "pinned": False,
    # 标签（从旧端口管理器迁入，供搜索与分组）
    "tags": [],
    "notes": "",
    "created_at": "",
    "updated_at": "",
}

DEFAULT_SETTINGS: dict[str, Any] = {
    "monitor_enabled": True,
    "interval_seconds": 15,
    "show_system_ports": False,
    "tray_notify": True,
    "confirm_dangerous": True,
    "start_wait_seconds": 45,
    "stop_wait_seconds": 20,
    "http_timeout": 2.0,
    "auto_recover_limit_per_hour": 3,
    "window_geometry": "",
}


# ---------------------------------------------------------------- 基础读写
def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _load_json(path: Path, default: Any) -> Any:
    try:
        if not path.exists():
            return default
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _backup(path: Path, tag: str = "services") -> Path | None:
    """把当前文件复制到 backups/，保留最近 30 份。"""
    try:
        if not path.exists():
            return None
        dst = paths.BACKUP_DIR / f"{tag}-{paths.stamp()}.json"
        shutil.copy2(path, dst)
        backups = sorted(paths.BACKUP_DIR.glob(f"{tag}-*.json"))
        for old in backups[:-30]:
            old.unlink(missing_ok=True)
        return dst
    except Exception:
        return None


def list_backups() -> list[Path]:
    return sorted(paths.BACKUP_DIR.glob("services-*.json"), reverse=True)


def restore_backup(path: str | Path) -> list[dict]:
    """从备份恢复服务登记（先备份当前，再覆盖）。"""
    src = Path(path)
    data = _load_json(src, None)
    if not isinstance(data, list):
        raise ValueError("备份文件格式不正确")
    save_registry([_normalize(r) for r in data])
    return load_registry()


# ---------------------------------------------------------------- 服务登记
def _normalize(rec: dict) -> dict:
    out = dict(SERVICE_TEMPLATE)
    out.update({k: v for k, v in (rec or {}).items() if k in SERVICE_TEMPLATE or k == "id"})
    try:
        out["port"] = int(out.get("port") or 0)
    except Exception:
        out["port"] = 0
    try:
        out["interval"] = max(5, int(out.get("interval") or 30))
    except Exception:
        out["interval"] = 30
    for k in ("enabled", "auto_recover", "pinned"):
        out[k] = bool(out.get(k))
    # tags 一律规范成去空、去重、保序的字符串列表
    _tags = out.get("tags")
    if isinstance(_tags, str):
        _tags = [_tags]
    if not isinstance(_tags, (list, tuple)):
        _tags = []
    _seen: list[str] = []
    for t in _tags:
        t = str(t or "").strip()
        if t and t not in _seen:
            _seen.append(t)
    out["tags"] = _seen
    # expect_running 默认 True；只有明确写了 false/"false"/0 才算按需启动
    _er = out.get("expect_running", True)
    if isinstance(_er, str):
        _er = _er.strip().lower() not in ("false", "0", "no", "off", "")
    out["expect_running"] = bool(_er)
    for k in ("name", "ip", "health_url", "start_exe", "start_args", "start_cwd",
              "task_name", "service_name", "start_url", "stop_exe", "stop_args",
              "stop_cwd", "log_path", "web_url", "notes"):
        out[k] = str(out.get(k) or "").strip()
    if not out["ip"]:
        out["ip"] = "127.0.0.1"
    return out


def load_registry() -> list[dict]:
    with _LOCK:
        data = _load_json(paths.REGISTRY_FILE, [])
        if not isinstance(data, list):
            data = []
        return [_normalize(r) for r in data]


def save_registry(records: Iterable[dict]) -> None:
    with _LOCK:
        records = [_normalize(r) for r in records]
        _backup(paths.REGISTRY_FILE)
        _atomic_write(paths.REGISTRY_FILE, json.dumps(records, ensure_ascii=False, indent=2))


def upsert(rec: dict) -> dict:
    """新增或更新一条登记（按 id 判断）。"""
    with _LOCK:
        rec = _normalize(rec)
        now = paths.now_str()
        records = load_registry()
        if not rec["id"]:
            rec["id"] = "svc-" + uuid.uuid4().hex[:8]
            rec["created_at"] = now
            rec["updated_at"] = now
            records.append(rec)
        else:
            rec["updated_at"] = now
            for i, old in enumerate(records):
                if old["id"] == rec["id"]:
                    rec["created_at"] = old.get("created_at") or now
                    records[i] = rec
                    break
            else:
                records.append(rec)
        save_registry(records)
        return rec


def delete(service_id: str) -> bool:
    with _LOCK:
        records = load_registry()
        left = [r for r in records if r["id"] != service_id]
        if len(left) == len(records):
            return False
        save_registry(left)
        rt = load_runtime()
        rt.pop(service_id, None)
        save_runtime(rt)
        return True


def get(service_id: str) -> dict | None:
    for r in load_registry():
        if r["id"] == service_id:
            return r
    return None


def find_by_port(port: int) -> dict | None:
    for r in load_registry():
        if r["port"] == port:
            return r
    return None


# ---------------------------------------------------------------- 设置
def load_settings() -> dict:
    with _LOCK:
        data = _load_json(paths.SETTINGS_FILE, {})
        if not isinstance(data, dict):
            data = {}
        out = dict(DEFAULT_SETTINGS)
        out.update({k: v for k, v in data.items() if k in DEFAULT_SETTINGS})
        return out


def save_settings(settings: dict) -> dict:
    with _LOCK:
        out = dict(DEFAULT_SETTINGS)
        out.update({k: v for k, v in (settings or {}).items() if k in DEFAULT_SETTINGS})
        _atomic_write(paths.SETTINGS_FILE, json.dumps(out, ensure_ascii=False, indent=2))
        return out


# ---------------------------------------------------------------- 运行态（记录上次看到的 PID，用于区分「已停止」与「进程已退出」）
def load_runtime() -> dict:
    with _LOCK:
        data = _load_json(paths.RUNTIME_FILE, {})
        return data if isinstance(data, dict) else {}


def save_runtime(rt: dict) -> None:
    with _LOCK:
        try:
            _atomic_write(paths.RUNTIME_FILE, json.dumps(rt, ensure_ascii=False, indent=2))
        except Exception:
            pass


# ---------------------------------------------------------------- 自动发现缓存（网页标题）
def load_meta() -> dict:
    with _LOCK:
        data = _load_json(paths.META_FILE, {})
        return data if isinstance(data, dict) else {}


def save_meta(meta: dict) -> None:
    with _LOCK:
        try:
            _atomic_write(paths.META_FILE, json.dumps(meta, ensure_ascii=False, indent=2))
        except Exception:
            pass


# ---------------------------------------------------------------- 日志
def applog(message: str) -> None:
    """应用日志：data/logs/app.log（超过 1MB 自动轮转一份 .1）。"""
    try:
        if paths.APPLOG_FILE.exists() and paths.APPLOG_FILE.stat().st_size > 1024 * 1024:
            old = paths.APPLOG_FILE.with_suffix(".log.1")
            try:
                old.unlink(missing_ok=True)
            except Exception:
                pass
            os.replace(paths.APPLOG_FILE, old)
        with open(paths.APPLOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"{paths.now_str()}  {message}\n")
    except Exception:
        pass


def oplog(service: str, action: str, ok: bool, detail: str = "", error: str = "") -> None:
    """操作日志：一行一条 JSON，供「最近操作」与报告使用。"""
    row = {
        "ts": paths.now_str(),
        "epoch": time.time(),
        "service": service,
        "action": action,
        "ok": bool(ok),
        "detail": detail,
        "error": error,
    }
    try:
        with open(paths.OPLOG_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:
        pass


def read_oplog(limit: int = 200) -> list[dict]:
    if not paths.OPLOG_FILE.exists():
        return []
    try:
        lines = paths.OPLOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return []
    rows = []
    for line in lines[-limit:]:
        try:
            rows.append(json.loads(line))
        except Exception:
            continue
    return list(reversed(rows))


def read_text_tail(path: str, max_lines: int = 200, max_bytes: int = 512 * 1024) -> str:
    """安全读取文件尾部若干行，自动尝试 utf-8 / gbk。"""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"日志文件不存在：{path}")
    size = p.stat().st_size
    with open(p, "rb") as f:
        if size > max_bytes:
            f.seek(size - max_bytes)
            f.readline()  # 丢掉半行
        raw = f.read()
    for enc in ("utf-8", "gbk", "utf-16", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except Exception:
            continue
    else:
        text = raw.decode("utf-8", errors="replace")
    lines = text.splitlines()
    if len(lines) > max_lines:
        lines = lines[-max_lines:]
    return "\n".join(lines)


def export_config(target: str) -> str:
    """把 services.json + settings.json 打包成一个可备份的 JSON。"""
    payload = {
        "exported_at": paths.now_str(),
        "app_version": paths.APP_VERSION,
        "services": load_registry(),
        "settings": load_settings(),
    }
    Path(target).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def import_config(source: str) -> tuple[int, int]:
    """导入配置，返回 (服务数, 是否也导入了设置)。先备份当前配置。"""
    data = _load_json(Path(source), None)
    if isinstance(data, list):
        services, settings = data, None
    elif isinstance(data, dict):
        services = data.get("services") or []
        settings = data.get("settings")
    else:
        raise ValueError("配置文件格式不正确")
    save_registry([_normalize(r) for r in services])
    done = 0
    if isinstance(settings, dict):
        save_settings(settings)
        done = 1
    return len(services), done
