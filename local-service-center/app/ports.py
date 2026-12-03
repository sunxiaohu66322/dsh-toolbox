"""端口台账 —— 把原 18801「端口管理器」的用处搬进来，并补上它查不出来的东西。

它原来的用处只有一句话：**新建服务之前，先看看这个端口有没有人用。**
搬进来后是这样一组对照（三张表对一遍，一行一条）：

    登记（services.json）  ×  预留（ports_reserved.json）  ×  实监听（psutil）

于是能分出五种情况 —— 这是原系统做不到的：

    ok            登记了，也真在监听           —— 正常
    down          登记了，但没人在听           —— 服务没起（不是端口问题）
    auto          有人在听，但没登记           —— 野端口，最需要留意的就是它
    reserved      预留了，还没人用             —— 摆着的坑位
    busy          预留了，却被别的程序占了     —— 撞车（原系统查不出来）
    conflict      同一个端口被两个登记服务占着 —— 配置写重了（原系统查不出来）

「预留」是为了真的防撞：新服务还没建，先把端口占在台账上，下次一眼就能看出
哪些口是「留着给谁的」，而不是「看起来空着就随便用」。
"""
from __future__ import annotations

import json
import os
import time

from . import paths

RESERVED_FILE = paths.DATA_DIR / "ports_reserved.json"

STATE_TEXT = {
    "ok": "登记 + 在听",
    "down": "登记了但没在听",
    "auto": "在听但没登记",
    "reserved": "已预留，还没用",
    "busy": "预留的口被别的程序占了",
    "conflict": "同一个口被两条登记占用",
}
STATE_COLOR = {
    "ok": "ACCENT", "down": "GRAY", "auto": "PURPLE",
    "reserved": "INFO", "busy": "DANGER", "conflict": "DANGER",
}


# ---------------------------------------------------------------- 预留
def load_reserved() -> list[dict]:
    try:
        if not RESERVED_FILE.exists():
            return []
        data = json.loads(RESERVED_FILE.read_text(encoding="utf-8"))
    except Exception:
        return []
    rows = data.get("reserved") if isinstance(data, dict) else data
    out: list[dict] = []
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        try:
            p = int(r.get("port") or 0)
        except Exception:
            continue
        if p > 0:
            out.append({"port": p, "name": str(r.get("name") or ""),
                        "note": str(r.get("note") or ""), "ts": str(r.get("ts") or "")})
    return sorted(out, key=lambda r: r["port"])


def save_reserved(rows: list[dict]) -> None:
    tmp = RESERVED_FILE.with_name(RESERVED_FILE.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"reserved": rows}, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, RESERVED_FILE)


def reserve(port: int, name: str = "", note: str = "") -> tuple[bool, str]:
    if not (1 <= int(port) <= 65535):
        return False, "端口要在 1–65535 之间"
    rows = load_reserved()
    if any(r["port"] == int(port) for r in rows):
        return False, f"{port} 已经在预留清单里了"
    rows.append({"port": int(port), "name": name.strip() or "（未命名）",
                 "note": note.strip(), "ts": time.strftime("%Y-%m-%d %H:%M")})
    save_reserved(rows)
    return True, f"已预留 {port}"


def release(port: int) -> tuple[bool, str]:
    rows = [r for r in load_reserved() if r["port"] != int(port)]
    save_reserved(rows)
    return True, f"已取消 {port} 的预留"


# ---------------------------------------------------------------- 对账
def _as_port(rec: dict) -> int:
    try:
        return int(rec.get("port") or 0)
    except Exception:
        return 0


def conflicts(registry: list[dict]) -> dict[int, list[str]]:
    """同一个端口被两条以上登记服务占用 —— 配置写重的硬错误。"""
    seen: dict[int, list[str]] = {}
    for s in registry:
        p = _as_port(s)
        if p:
            seen.setdefault(p, []).append(str(s.get("name") or s.get("id") or "?"))
    return {p: v for p, v in seen.items() if len(v) > 1}


def table(registry: list[dict], listeners: list, reserved: list[dict]) -> list[dict]:
    """三张表对成一行一条。listeners 是 scanner.Listener 列表。"""
    reg: dict[int, list[dict]] = {}
    for s in registry:
        p = _as_port(s)
        if p:
            reg.setdefault(p, []).append(s)
    lis = {int(getattr(l, "port", 0) or 0): l for l in listeners}
    res = {int(r["port"]): r for r in reserved}

    portset = set(reg) | set(lis) | set(res)
    rows: list[dict] = []
    for p in sorted(portset):
        regs = reg.get(p, [])
        l = lis.get(p)
        r = res.get(p)
        if len(regs) > 1:
            state = "conflict"
        elif r and l and not regs:
            state = "busy"
        elif regs and l:
            state = "ok"
        elif regs and not l:
            state = "down"
        elif l:
            state = "auto"
        else:
            state = "reserved"
        if regs:
            owner = " / ".join(str(s.get("name") or s.get("id")) for s in regs)
        elif r:
            owner = f"预留：{r['name']}"
        else:
            owner = "（无登记）"
        rows.append({
            "port": p,
            "state": state,
            "state_text": STATE_TEXT[state],
            "color_key": STATE_COLOR[state],
            "owner": owner,
            "proc": (getattr(l, "display_name", "") or "") if l else "",
            "pid": int(getattr(l, "pid", 0) or 0) if l else 0,
            "reserved_name": r["name"] if r else "",
            "note": (r.get("note") if r else "") or "",
        })
    return rows


def summary(rows: list[dict]) -> dict:
    out = {"total": len(rows), "ok": 0, "down": 0, "auto": 0,
           "reserved": 0, "busy": 0, "conflict": 0}
    for r in rows:
        out[r["state"]] = out.get(r["state"], 0) + 1
    return out
