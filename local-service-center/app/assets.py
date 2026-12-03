"""资产台账：记录本机（与 101 服务器）上有哪些东西 —— 项目、服务、配置、文档、工具…

来源：原 101 服务器上的「资产管理器」（8090）265 条资产 + 505 篇详情文档，
已由 `_迁移数据/导入资产台账.py` 一次性迁入本机 `data/assets/`。迁移后本程序
不再依赖那台服务器，也不再需要那个网页。

设计要点：
  · 数据只落在本机 data/assets/，不联网；
  · 只读展示：不改、不删被记录的东西，最多替你打开它在资源管理器里的位置；
  · 「关注」是这里的新格式：把 坏了 / 过期 / 有更新 三件事抽出来单列，
    而不是让人在 265 行里自己找。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any, Iterable

from . import paths

ASSETS_DIR = paths.DATA_DIR / "assets"
DOCS_DIR = ASSETS_DIR / "docs"
ASSETS_FILE = ASSETS_DIR / "assets.json"

for _d in (ASSETS_DIR, DOCS_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# 展示顺序（分类下拉框按这个排，没列到的排最后）
CATEGORY_ORDER = ["项目", "服务", "配置", "工具", "数据", "知识库",
                  "文档", "硬件", "技能归档", "项目存档", "未分类"]

STATUS_TEXT = {
    "active": "在用",
    "running": "运行中",
    "archived": "已归档",
    "migrated": "已迁移",
    "stopped": "已停止",
}
HEALTH_TEXT = {"healthy": "正常", "broken": "异常", "unknown": "未检查"}
BACKUP_TEXT = {"none": "未备份", "ok": "已备份", "done": "已备份",
               "stale": "备份过期", "unknown": "未检查"}
UPDATE_TEXT = {"unknown": "未检查", "current": "已是最新", "outdated": "有更新",
               "behind": "有更新", "error": "检查失败"}


# ---------------------------------------------------------------- 读写
def _load_json(path: Path, default: Any) -> Any:
    try:
        if not path.exists():
            return default
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def load() -> dict:
    """返回 {"assets": [...], "meta": {...}}；文件不存在时返回空台账。"""
    data = _load_json(ASSETS_FILE, {})
    if not isinstance(data, dict):
        return {"assets": [], "meta": {}}
    assets = data.get("assets")
    if not isinstance(assets, list):
        assets = []
    meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
    return {"assets": [a for a in assets if isinstance(a, dict)], "meta": meta}


def save(assets: Iterable[dict], meta: dict | None = None) -> None:
    payload = {
        "meta": meta or {},
        "assets": list(assets),
    }
    tmp = ASSETS_FILE.with_name(ASSETS_FILE.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, ASSETS_FILE)


# ---------------------------------------------------------------- 查询
def categories(assets: list[dict]) -> list[tuple[str, int]]:
    counts: dict[str, int] = {}
    for a in assets:
        c = (a.get("category") or "未分类").strip() or "未分类"
        counts[c] = counts.get(c, 0) + 1
    order = {c: i for i, c in enumerate(CATEGORY_ORDER)}
    return sorted(counts.items(), key=lambda kv: (order.get(kv[0], 99), -kv[1]))


def needs_attention(a: dict) -> bool:
    """需关注：健康异常 / 备份过期 / 有更新。"""
    return (a.get("health") == "broken"
            or a.get("backup") == "stale"
            or (a.get("update") or "").lower() in ("outdated", "behind"))


def attention_reasons(a: dict) -> list[str]:
    out: list[str] = []
    if a.get("health") == "broken":
        out.append("健康检查异常")
    if a.get("backup") == "stale":
        out.append("备份过期")
    if (a.get("update") or "").lower() in ("outdated", "behind"):
        out.append("有更新")
    return out


def stats(assets: list[dict]) -> dict:
    tags: dict[str, int] = {}
    for a in assets:
        for t in a.get("tags") or []:
            tags[t] = tags.get(t, 0) + 1
    hosts: dict[str, int] = {}
    for a in assets:
        h = (a.get("host") or "未知").strip() or "未知"
        hosts[h] = hosts.get(h, 0) + 1
    return {
        "total": len(assets),
        "attention": sum(1 for a in assets if needs_attention(a)),
        "with_doc": sum(1 for a in assets if a.get("doc")),
        "categories": len(categories(assets)),
        "hosts": hosts,
        "top_tags": sorted(tags.items(), key=lambda kv: -kv[1])[:12],
    }


def search(assets: list[dict], q: str = "", category: str = "全部",
           only_attention: bool = False) -> list[dict]:
    """搜索名称 / 中文名 / 路径 / 描述 / 标签 / ID。"""
    rows = assets
    if category and category not in ("全部", "所有分类"):
        rows = [a for a in rows if (a.get("category") or "未分类") == category]
    if only_attention:
        rows = [a for a in rows if needs_attention(a)]
    q = (q or "").strip().lower()
    if q:
        def hit(a: dict) -> bool:
            hay = " ".join([
                str(a.get("id") or ""), str(a.get("name") or ""),
                str(a.get("cn_name") or ""), str(a.get("path") or ""),
                str(a.get("desc") or ""), " ".join(a.get("tags") or []),
            ]).lower()
            return q in hay
        rows = [a for a in rows if hit(a)]
    return sort_rows(rows)


def sort_rows(rows: list[dict]) -> list[dict]:
    """需关注的排前面，其次按分类顺序，最后按名称。"""
    order = {c: i for i, c in enumerate(CATEGORY_ORDER)}

    def key(a: dict):
        return (0 if needs_attention(a) else 1,
                order.get((a.get("category") or "未分类"), 99),
                str(a.get("name") or a.get("cn_name") or ""))
    return sorted(rows, key=key)


def find(assets: list[dict], asset_id: str) -> dict | None:
    for a in assets:
        if a.get("id") == asset_id:
            return a
    return None


# ---------------------------------------------------------------- 详情文档
def read_doc(asset: dict, limit: int = 40000) -> str:
    name = (asset.get("doc") or "").strip()
    if not name:
        return ""
    p = DOCS_DIR / name
    if not p.exists():
        return ""
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""
    if len(text) > limit:
        text = text[:limit] + "\n\n… （文档较长，已截断显示）"
    return text


def has_doc_file(asset: dict) -> bool:
    name = (asset.get("doc") or "").strip()
    return bool(name) and (DOCS_DIR / name).exists()


# ---------------------------------------------------------------- 本机路径
def local_state(asset: dict) -> tuple[str, str]:
    """返回 (状态, 说明)：local / missing / remote / empty。

    资产可能记录的是 101 服务器上的 Linux 路径，本机打不开 —— 这种情况如实说明，
    不假装能打开。
    """
    raw = (asset.get("path") or "").strip()
    host = (asset.get("host") or "").strip().lower()
    if not raw:
        return "empty", "该资产没有记录路径"
    if raw.startswith("/"):
        return "remote", "这是 101 服务器上的路径（Linux），本机打不开"
    try:
        p = Path(raw)
        if p.exists():
            return "local", "路径存在，可直接打开"
        return "missing", "本机没有这个路径（可能已移动或删除）"
    except Exception:
        return "missing", "路径格式无法识别"


# ---------------------------------------------------------------- 路径状态缓存
# 为什么要有缓存：265 条路径每次点进页面都现场 exists()，碰上慢盘 / 已拔掉的移动盘
# 就会卡住整个界面（用户原话「每次点到资产台账，它还要扫描半天」）。路径会不会变，
# 是「一天一变」的事，不是「一秒钟一变」的事 —— 所以扫一次存下来，页面直接用缓存。
PATH_CACHE = ASSETS_DIR / "pathstate.json"
PATH_TTL = 24 * 3600  # 超过一天自动重扫一次


def load_path_cache() -> dict:
    """{"ts": 上次扫描时间戳, "states": {资产ID: [状态, 说明]}}"""
    data = _load_json(PATH_CACHE, {})
    if not isinstance(data, dict):
        return {"ts": 0, "states": {}}
    states = data.get("states")
    return {"ts": int(data.get("ts") or 0),
            "states": states if isinstance(states, dict) else {}}


def save_path_cache(states: dict) -> int:
    ts = int(time.time())
    tmp = PATH_CACHE.with_name(PATH_CACHE.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"ts": ts, "states": states}, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, PATH_CACHE)
    return ts


def scan_paths(assets: list[dict]) -> dict:
    """真的去盘上问一遍。**只能在后台线程调**，不要放在界面线程里。"""
    out: dict[str, list[str]] = {}
    for a in assets:
        try:
            st, why = local_state(a)
        except Exception:
            st, why = "missing", "路径格式无法识别"
        out[a.get("id") or ""] = [st, why]
    return out


def state_of(asset: dict, cache: dict | None = None) -> tuple[str, str]:
    """优先用缓存；没缓存就给「未扫描」，不现场探测（不阻塞界面）。"""
    if cache:
        hit = (cache.get("states") or {}).get(asset.get("id") or "")
        if isinstance(hit, list) and hit:
            return str(hit[0]), (str(hit[1]) if len(hit) > 1 else "")
    return "unknown", "路径状态还没扫描过"


def cache_age_text(cache: dict) -> str:
    ts = int((cache or {}).get("ts") or 0)
    if not ts:
        return "路径状态：还没扫描过"
    delta = max(0, int(time.time()) - ts)
    when = time.strftime("%m-%d %H:%M", time.localtime(ts))
    if delta < 120:
        return f"路径状态：{when} 刚扫描 · 一天自动扫一次"
    if delta < 3600:
        return f"路径状态：{when}（{delta // 60} 分钟前）· 一天自动扫一次"
    return f"路径状态：{when}（{delta // 3600} 小时前）· 一天自动扫一次"


# ---------------------------------------------------------------- 与「本机服务」的关系
# 资产 = 目录 / 文件（项目、配置、文档）—— 静态资料，不会自己跑起来。
# 服务 = 端口 + 进程（能启停、能看健康）—— 会跑起来的东西。
# 同一个项目可能两页都有：这里按路径把它们对上，而不是让同一条记录出现两次。
def _norm_path(p: str) -> str:
    return (p or "").strip().replace("/", "\\").rstrip("\\").lower()


def related_services(asset: dict, services: list[dict]) -> list[dict]:
    """按「路径」和「文字里写着的本机端口」两条硬证据找对应的服务。

    不做名称模糊匹配：试过，`codex` 会撞上 `codex-watchdog`、`node` 会撞上
    `node.exe`，那种「看起来对上了」比不显示更误导人。
    """
    raw = (asset.get("path") or "").strip()
    target = _norm_path(raw) if raw and not raw.startswith("/") else ""
    ports = {int(x) for x in re.findall(
        r"127\.0\.0\.1:(\d+)",
        " ".join(str(asset.get(k) or "") for k in ("name", "cn_name", "desc", "path", "tags")))}
    hits: dict[str, dict] = {}
    for s in services:
        try:
            sport = int(s.get("port") or 0)
        except Exception:
            sport = 0
        if sport and sport in ports:
            hits[str(s.get("id") or sport)] = s
            continue
        if not target:
            continue
        for key in ("start_cwd", "start_exe", "log_path"):
            v = _norm_path(s.get(key) or "")
            if not v:
                continue
            if v == target or v.startswith(target + "\\") or target.startswith(v + "\\"):
                hits[str(s.get("id") or s.get("port"))] = s
                break
    return list(hits.values())


def open_folder(asset: dict) -> tuple[bool, str]:
    """在资源管理器里打开该资产所在目录；打不开就说清原因。"""
    state, why = local_state(asset)
    if state != "local":
        return False, why
    p = Path((asset.get("path") or "").strip())
    target = p if p.is_dir() else p.parent
    try:
        subprocess.Popen(["explorer", str(target)])
        return True, f"已打开：{target}"
    except Exception as exc:  # pragma: no cover
        return False, f"打开失败：{exc}"
