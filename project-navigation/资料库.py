"""项目资料库（docs）—— 让外部模型/ChatGPT 通过域名读到项目文档正文与原文件。

设计要点（2026-10-25 落地）：
  1. 存储全部落在服务器侧 data/public/docs/ 下，**路径由 doc_id 推导，绝不采用客户端给的路径**；
     doc_id = sha1(project_id + "\x00" + rel_path)[:16]，同一路径稳定 → 更新只增版本不换身份。
  2. 去重：内容 sha256 与最新版本相同 → 返回 unchanged，不产生新版本。
  3. 版本历史：每份资料保留 VERSIONS_MAX 个版本，旧版本仍可直接下载（可追溯旧结论）。
  4. 正文（text）只对可解码的文本类提取；图片/PDF/二进制**不伪造文本**，
     只标 kind 并提供 /raw 与 /download 两个地址。
  5. 公开读取无需认证；写入必须 Bearer token 且拒绝经隧道/代理的来源（由 服务器.py 把关）。

目录结构：
  data/public/docs/<doc_id>/meta.json     元数据（含 versions 列表）
  data/public/docs/<doc_id>/v<n>.bin      原文件（字节原样）
  data/public/docs/<doc_id>/v<n>.txt      正文（仅文本类；二进制不生成）
  data/public/<pid>.docs.json             该项目资料索引
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
PUB = os.path.join(DATA, "public")
DOCS = os.path.join(PUB, "docs")

DOC_ID_RE = re.compile(r"^[0-9a-f]{16}$")
PID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

MAX_DOC_BYTES = 8 * 1024 * 1024      # 单份资料 8MB（图片/PDF 够用）
MAX_DOCS_PER_PROJECT = 400           # 单项目资料数上限（防配额失控）
VERSIONS_MAX = 10                    # 每份资料保留版本数
TEXT_HEAD_BYTES = 4 * 1024 * 1024    # 正文提取上限（超出截断并标注）
TEXT_SAMPLE_CHARS = 4000             # 索引里的摘要长度

# ── 类型判定 ──────────────────────────────────────────────────────────
CODE_EXT = {
    ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".html", ".htm",
    ".css", ".scss", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg",
    ".ps1", ".cmd", ".bat", ".sh", ".sql", ".xml", ".vue", ".mermaid",
}
TEXT_EXT = {
    ".md", ".markdown", ".txt", ".log", ".csv", ".tsv", ".rst", ".env",
    ".gitignore", ".conf", ".properties", ".diff", ".patch",
}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".ico", ".avif"}
PDF_EXT = {".pdf"}
ARCHIVE_EXT = {".zip", ".7z", ".tar", ".gz", ".rar"}
OFFICE_EXT = {".docx", ".xlsx", ".pptx", ".doc", ".xls", ".ppt"}

MIME = {
    ".md": "text/markdown; charset=utf-8",
    ".markdown": "text/markdown; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".log": "text/plain; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
    ".tsv": "text/tab-separated-values; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".xml": "application/xml; charset=utf-8",
    ".yaml": "text/yaml; charset=utf-8",
    ".yml": "text/yaml; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
    ".ico": "image/x-icon",
    ".pdf": "application/pdf",
    ".py": "text/plain; charset=utf-8",
    ".js": "text/plain; charset=utf-8",
    ".ts": "text/plain; charset=utf-8",
    ".css": "text/plain; charset=utf-8",
}


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def kind_of(ext: str) -> str:
    e = (ext or "").lower()
    if e in IMAGE_EXT or e == ".svg":
        return "image"
    if e in PDF_EXT:
        return "pdf"
    if e in ARCHIVE_EXT:
        return "archive"
    if e in OFFICE_EXT:
        return "office"
    if e in CODE_EXT:
        return "code"
    if e in TEXT_EXT:
        return "text"
    return "binary"


def mime_of(ext: str) -> str:
    return MIME.get((ext or "").lower(), "application/octet-stream")


def doc_id_of(pid: str, rel_path: str) -> str:
    h = hashlib.sha1((pid + "\x00" + rel_path).encode("utf-8")).hexdigest()
    return h[:16]


def _safe_rel(rel_path: str) -> str:
    """规范化相对路径：只允许前进相对路径，挡掉 ../ 与绝对路径。"""
    s = str(rel_path or "").replace("\\", "/").strip()
    s = re.sub(r"^[A-Za-z]:", "", s)           # 去掉盘符
    s = s.lstrip("/")
    parts = []
    for seg in s.split("/"):
        seg = seg.strip()
        if not seg or seg == ".":
            continue
        if seg == "..":
            raise ValueError("rel_path 不允许包含 ..")
        parts.append(seg)
    if not parts:
        raise ValueError("rel_path 为空")
    return "/".join(parts)


def _doc_dir(doc_id: str) -> str:
    if not DOC_ID_RE.match(doc_id or ""):
        raise ValueError("doc_id 不合法")
    return os.path.join(DOCS, doc_id)


def _index_path(pid: str) -> str:
    if not PID_RE.match(pid or ""):
        raise ValueError("project_id 不合法")
    return os.path.join(PUB, pid + ".docs.json")


# ── 读写元数据 ────────────────────────────────────────────────────────

def load_meta(doc_id: str) -> dict | None:
    try:
        p = os.path.join(_doc_dir(doc_id), "meta.json")
    except ValueError:
        return None
    if not os.path.exists(p):
        return None
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


def _save_meta(meta: dict) -> None:
    d = _doc_dir(meta["document_id"])
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, "meta.json")
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, p)


def load_index(pid: str) -> dict:
    p = _index_path(pid)
    if not os.path.exists(p):
        return {"project_id": pid, "count": 0, "updated_at": "", "documents": []}
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {"project_id": pid, "count": 0, "updated_at": "", "documents": []}


def rebuild_index(pid: str) -> dict:
    """按磁盘上的 meta.json 重建某项目的资料索引（幂等，可随时重算）。"""
    docs: list[dict] = []
    if os.path.isdir(DOCS):
        for name in sorted(os.listdir(DOCS)):
            if not DOC_ID_RE.match(name):
                continue
            m = load_meta(name)
            if not m or m.get("project_id") != pid:
                continue
            docs.append(index_entry(m))
    docs.sort(key=lambda x: (x.get("category", ""), x.get("name", "")))
    idx = {
        "project_id": pid,
        "count": len(docs),
        "updated_at": now_iso(),
        "documents": docs,
    }
    os.makedirs(PUB, exist_ok=True)
    p = _index_path(pid)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(idx, f, ensure_ascii=False, indent=2)
    os.replace(tmp, p)
    return idx


def index_entry(meta: dict) -> dict:
    """索引里的一条：给模型看的最小可用信息 + 三条可点开的地址。"""
    latest = (meta.get("versions") or [{}])[-1]
    doc_id = meta["document_id"]
    pid = meta["project_id"]
    return {
        "document_id": doc_id,
        "project_id": pid,
        "name": meta.get("name", ""),
        "path": meta.get("path", ""),
        "kind": meta.get("kind", "binary"),
        "ext": meta.get("ext", ""),
        "size": latest.get("size", 0),
        "version": latest.get("version", 0),
        "version_label": f"v{latest.get('version', 0)}",
        "sha256": latest.get("sha256", ""),
        "summary": latest.get("summary", ""),
        "category": meta.get("category", ""),
        "stage_no": meta.get("stage_no", -1),
        "task_id": meta.get("task_id", ""),
        "active": bool(meta.get("active", True)),
        "text_available": bool(latest.get("text_available")),
        "updated_at": latest.get("at", ""),
        "urls": {
            "meta": f"/api/public/docs/{doc_id}",
            "text": f"/api/public/docs/{doc_id}/text" if latest.get("text_available") else "",
            "raw": f"/raw/{doc_id}",
            "download": f"/download/{doc_id}",
        },
    }


# ── 正文提取 ──────────────────────────────────────────────────────────

def _extract_text(data: bytes, kind: str, ext: str) -> tuple[str, bool]:
    """返回 (正文, 是否可用)。二进制绝不伪造正文。"""
    if kind not in ("text", "code"):
        return "", False
    blob = data[:TEXT_HEAD_BYTES]
    for enc in ("utf-8", "utf-8-sig", "gbk", "utf-16"):
        try:
            s = blob.decode(enc)
            break
        except (UnicodeDecodeError, UnicodeError):
            s = ""
    else:
        return "", False
    if not s and data:
        return "", False
    # 明显二进制（含大量 \x00）判定为不可读
    if s and "\x00" in s[:2048]:
        return "", False
    if len(data) > TEXT_HEAD_BYTES:
        s += f"\n\n[已截断：原文件 {len(data)} 字节，此处只含前 {TEXT_HEAD_BYTES} 字节。完整内容请下载原文件]"
    return s, True


def _summarize(text: str) -> str:
    if not text:
        return ""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    head = " ".join(lines[:12])
    return head[:TEXT_SAMPLE_CHARS]


# ── 写入 ──────────────────────────────────────────────────────────────

def put(pid: str, rel_path: str, data: bytes, *,
        name: str = "", category: str = "", stage_no: int = -1,
        task_id: str = "", note: str = "", active: bool = True,
        actor: str = "agent") -> dict:
    """写入/更新一份资料。同内容去重，同路径只增版本。"""
    if not PID_RE.match(pid or ""):
        raise ValueError("project_id 不合法")
    rel = _safe_rel(rel_path)
    if len(data) > MAX_DOC_BYTES:
        raise ValueError(f"文件超过 {MAX_DOC_BYTES} 字节上限（{len(data)}）")

    ext = os.path.splitext(rel)[1].lower()
    kind = kind_of(ext)
    sha = hashlib.sha256(data).hexdigest()
    doc_id = doc_id_of(pid, rel)

    # 项目配额（新文档才检查）
    if os.path.exists(_index_path(pid)):
        idx = load_index(pid)
        if idx.get("count", 0) >= MAX_DOCS_PER_PROJECT and not os.path.exists(_doc_dir(doc_id)):
            raise ValueError(f"该项目资料数已达上限 {MAX_DOCS_PER_PROJECT}")

    meta = load_meta(doc_id) or {
        "document_id": doc_id,
        "project_id": pid,
        "path": rel,
        "name": name or os.path.basename(rel),
        "ext": ext,
        "kind": kind,
        "category": category or kind,
        "stage_no": stage_no,
        "task_id": task_id,
        "active": active,
        "created_at": now_iso(),
        "versions": [],
    }

    versions = meta.get("versions") or []
    latest = versions[-1] if versions else None

    # 去重：内容与最新版本一致 → 不加版本，只刷新元信息
    if latest and latest.get("sha256") == sha:
        changed = False
        for k, v in (("name", name), ("category", category), ("task_id", task_id)):
            if v and meta.get(k) != v:
                meta[k] = v
                changed = True
        if stage_no is not None and stage_no >= 0 and meta.get("stage_no") != stage_no:
            meta["stage_no"] = stage_no
            changed = True
        if active is not None and bool(meta.get("active", True)) != bool(active):
            meta["active"] = bool(active)
            changed = True
        meta["last_seen_at"] = now_iso()
        if note:
            meta["note"] = note
        _save_meta(meta)
        rebuild_index(pid)
        return {"ok": True, "unchanged": True, "document_id": doc_id,
                "version": latest.get("version", 0), "meta_changed": changed,
                "kind": kind, "size": len(data)}

    ver = (latest.get("version", 0) if latest else 0) + 1
    d = _doc_dir(doc_id)
    os.makedirs(d, exist_ok=True)

    bin_name = f"v{ver}.bin"
    with open(os.path.join(d, bin_name), "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())

    text, text_ok = _extract_text(data, kind, ext)
    txt_name = ""
    if text_ok and text:
        txt_name = f"v{ver}.txt"
        with open(os.path.join(d, txt_name), "w", encoding="utf-8") as f:
            f.write(text)

    versions.append({
        "version": ver,
        "size": len(data),
        "sha256": sha,
        "blob": bin_name,
        "text_blob": txt_name,
        "text_available": bool(text_ok and text),
        "summary": _summarize(text),
        "note": note,
        "actor": actor,
        "at": now_iso(),
    })
    # 版本裁剪（保留最近 N 个，旧文件一并删除，避免无界增长）
    if len(versions) > VERSIONS_MAX:
        for old in versions[:-VERSIONS_MAX]:
            for key in ("blob", "text_blob"):
                fn = old.get(key) or ""
                if fn:
                    try:
                        os.remove(os.path.join(d, fn))
                    except OSError:
                        pass
        versions = versions[-VERSIONS_MAX:]

    meta["versions"] = versions
    meta["kind"] = kind
    meta["ext"] = ext
    if name:
        meta["name"] = name
    if category:
        meta["category"] = category
    if task_id:
        meta["task_id"] = task_id
    if stage_no is not None and stage_no >= 0:
        meta["stage_no"] = stage_no
    if note:
        meta["note"] = note
    meta["active"] = bool(active)
    meta["last_seen_at"] = now_iso()
    _save_meta(meta)
    rebuild_index(pid)

    return {"ok": True, "unchanged": False, "document_id": doc_id, "version": ver,
            "kind": kind, "size": len(data), "text_available": meta["versions"][-1]["text_available"]}


def blob_path(doc_id: str, version: int | None = None) -> tuple[str, dict] | tuple[str, None]:
    """返回 (原文件绝对路径, 版本条目)。version 省略 = 最新版。"""
    meta = load_meta(doc_id)
    if not meta or not meta.get("versions"):
        return "", None
    vers = meta["versions"]
    if version is None:
        v = vers[-1]
    else:
        v = next((x for x in vers if x.get("version") == version), None)
        if v is None:
            return "", None
    fn = v.get("blob") or ""
    if not fn:
        return "", None
    return os.path.join(_doc_dir(doc_id), os.path.basename(fn)), v


def text_path(doc_id: str, version: int | None = None) -> tuple[str, dict] | tuple[str, None]:
    meta = load_meta(doc_id)
    if not meta or not meta.get("versions"):
        return "", None
    vers = meta["versions"]
    if version is None:
        v = vers[-1]
    else:
        v = next((x for x in vers if x.get("version") == version), None)
        if v is None:
            return "", None
    fn = v.get("text_blob") or ""
    if not fn:
        return "", None
    return os.path.join(_doc_dir(doc_id), os.path.basename(fn)), v


def set_active(doc_id: str, active: bool) -> dict:
    meta = load_meta(doc_id)
    if not meta:
        raise ValueError("文档不存在")
    meta["active"] = bool(active)
    _save_meta(meta)
    rebuild_index(meta["project_id"])
    return {"ok": True, "document_id": doc_id, "active": bool(active)}


def stats() -> dict:
    n_docs = 0
    n_bytes = 0
    if os.path.isdir(DOCS):
        for name in os.listdir(DOCS):
            if not DOC_ID_RE.match(name):
                continue
            m = load_meta(name)
            if not m:
                continue
            n_docs += 1
            latest = (m.get("versions") or [{}])[-1]
            n_bytes += latest.get("size", 0)
    return {"documents": n_docs, "latest_bytes": n_bytes,
            "max_doc_bytes": MAX_DOC_BYTES, "versions_max": VERSIONS_MAX}


def purge_project(pid: str) -> dict:
    """删除某项目的全部资料（脚本用，接口不暴露）。"""
    removed = 0
    idx = load_index(pid)
    for d in idx.get("documents", []):
        did = d.get("document_id")
        if not did or not DOC_ID_RE.match(did):
            continue
        try:
            shutil.rmtree(_doc_dir(did))
            removed += 1
        except OSError:
            pass
    try:
        os.remove(_index_path(pid))
    except OSError:
        pass
    return {"ok": True, "removed": removed}
