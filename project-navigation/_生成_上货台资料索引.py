# -*- coding: utf-8 -*-
"""_生成_上货台资料索引.py —— 从云端资料索引生成「人类可读的层级目录页」

为什么要这个：
  服务器 /p/<slug> 页只渲染状态快照，不列资料；资料只能通过 JSON 索引看。
  这个脚本把 JSON 索引转成一份 Markdown 目录（按 00-项目控制 / 01-调查报告 / … 分组，
  每份给正文直链与原文件下载直链），发布上去后点开就能逐层看。

用法：
    python _生成_上货台资料索引.py            # 生成并发布
    python _生成_上货台资料索引.py --dry-run  # 只生成，不发布
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.request
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
WS = os.path.abspath(os.path.join(HERE, ".."))
CFG = os.path.join(HERE, "配置.json")
OUT_DIR = os.path.join(WS, "上货台", "docs")
OUT_NAME = "上货台-资料总索引.md"

PID = "p-007c76a0"
SLUG = "shanghuotai"
BASE = "https://nav.1319766413.lifestyle"

# 目录规范 → 分类映射（对齐用户要求的七类目录语义）
DIRS = [
    ("00-项目控制", ["control"], "最终目标、路线图、当前状态、台账与计划"),
    ("01-调查报告", ["report"], "现状调查、审计、每轮验收记录、缺陷清单"),
    ("02-实施记录", [], "执行报告与修改说明（本阶段并入 report 与 test）"),
    ("03-架构与设计", ["design"], "4.1 主图审核等设计文档"),
    ("04-图片与附件", ["image"], "截图与流程图"),
    ("05-对话归档", ["doc"], "边界说明与重要结论归档"),
    ("06-版本与验收", ["test", "data", "log", "code"], "对账表、测试证据、代码与日志"),
]


def fetch(path: str) -> dict:
    with open(CFG, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    host = cfg["server"]["host"]
    port = cfg["server"]["port"]
    url = f"http://{host}:{port}{path}"
    with urllib.request.urlopen(url, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def build_md(idx: dict) -> str:
    docs = idx.get("documents") or []
    by_cat: dict[str, list] = {}
    for d in docs:
        by_cat.setdefault(d.get("category") or "doc", []).append(d)

    lines: list[str] = []
    lines.append("# 上货台 · 资料总索引")
    lines.append("")
    lines.append(f"> 项目 ID `{PID}`　·　公开标识 `{SLUG}`　·　生成于 {datetime.now():%Y-%m-%d %H:%M}")
    lines.append(">")
    lines.append(f"> 项目状态页：{BASE}/p/{SLUG}")
    lines.append(f"> 资料 JSON：{BASE}/api/public/projects/{PID}/docs")
    lines.append(">")
    lines.append("**读法**：每份资料给两个地址 —— `正文` 是纯文本（浏览器直接看、模型直接读），")
    lines.append("`原文件` 是原始 md（可下载、保留表格与格式）。")
    lines.append("")
    used: set[str] = set()
    for dirname, cats, desc in DIRS:
        items = []
        for c in cats:
            items.extend(by_cat.get(c, []))
        # 去重（同一文档可能被多个分类命中）
        uniq = []
        for it in items:
            did = it.get("document_id")
            if did in used:
                continue
            used.add(did)
            uniq.append(it)
        if not uniq:
            continue
        lines.append(f"## {dirname}")
        lines.append("")
        lines.append(f"*{desc}（{len(uniq)} 份）*")
        lines.append("")
        lines.append("| 资料 | 版本 | 大小 | 更新时间 | 正文 | 原文件 |")
        lines.append("|:--|:--|--:|:--|:--|:--|")
        for it in sorted(uniq, key=lambda x: -(x.get("size") or 0)):
            did = it.get("document_id")
            name = (it.get("name") or it.get("path") or "").replace("|", "／")
            lines.append(
                f"| {name} | v{it.get('version')} | {it.get('size')} B | "
                f"{(it.get('updated_at') or '')[:16]} | "
                f"[正文]({BASE}/api/public/docs/{did}/text) | "
                f"[原文件]({BASE}/raw/{did}) |"
            )
        lines.append("")

    # 未归类的兜底
    rest = [d for d in docs if d.get("document_id") not in used]
    if rest:
        lines.append("## 99-未归类")
        lines.append("")
        lines.append("| 资料 | 版本 | 正文 | 原文件 |")
        lines.append("|:--|:--|:--|:--|")
        for it in rest:
            did = it.get("document_id")
            lines.append(f"| {it.get('name')} | v{it.get('version')} | "
                         f"[正文]({BASE}/api/public/docs/{did}/text) | "
                         f"[原文件]({BASE}/raw/{did}) |")
        lines.append("")

    lines.append("---")
    lines.append("")
    lines.append(f"共 {len(docs)} 份资料。索引更新时间：{idx.get('index_updated_at')}")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    idx = fetch(f"/api/public/projects/{PID}/docs")
    md = build_md(idx)
    out = os.path.join(OUT_DIR, OUT_NAME)
    with open(out, "w", encoding="utf-8") as f:
        f.write(md)
    print(json.dumps({"ok": True, "file": out, "bytes": len(md.encode("utf-8")),
                      "docs": idx.get("count")}, ensure_ascii=False))
    if "--dry-run" in sys.argv:
        return 0
    r = subprocess.run([sys.executable, os.path.join(HERE, "资料发布.py"),
                        "--project", PID, "--file", out,
                        "--category", "control", "--name", "资料总索引（层级目录）",
                        "--note", "由上货台-资料总索引脚本自动生成"],
                       capture_output=True, text=True, encoding="utf-8", cwd=HERE)
    print(r.stdout)
    if r.stderr:
        print(r.stderr[-800:], file=sys.stderr)
    return 0 if r.returncode == 0 else 3


if __name__ == "__main__":
    raise SystemExit(main())
