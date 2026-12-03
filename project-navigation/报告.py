# -*- coding: utf-8 -*-
"""报告发布器：把一份批次报告写成带元数据的 Markdown，发布到项目资料库并回读验证。

复用现有链路，不另建上传服务：
  写文件(项目导航/报告/*.md) → 资料发布.publish() → 9180 /api/internal/docs → 公开 /api/public/docs/<id>/text

用法（在本文件所在目录执行）：
    python 报告.py                 # 发布本批次已登记的报告文件（幂等：内容不变则跳过）
    python 报告.py --list          # 只看清单
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import 资料发布 as PUB  # noqa: E402

PID = "p-b0e5dcc0"
REPORT_DIR = os.path.join(HERE, "报告")

# 导航校准尾注引用的协作协议地址。与 服务器.py 的 PROTOCOL_URL 同源（同一个环境变量），
# 只在这里兜底一份，避免改动协议版本时要改两处以上的默认值。
PROTOCOL_URL = os.environ.get(
    "NAV_PROTOCOL_URL",
    "https://nav.1319766413.lifestyle/api/public/docs/25dfa3ed2a5470b1/text",
)
BASE = PUB.base_url()


def sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def meta_block(**kv) -> str:
    """Markdown 前置元数据：外部模型（含 ChatGPT）读正文时第一屏就能看到版本与时间。"""
    lines = ["---"]
    for k, v in kv.items():
        val = "" if v is None else str(v)
        if any(ch in val for ch in (":", "#", "\n")) or val == "":
            val = json.dumps(val, ensure_ascii=False)
        lines.append(f"{k}: {val}")
    lines.append("---")
    return "\n".join(lines) + "\n\n"


def write_report(
    *, slug: str, title: str, kind: str, body: str,
    goal_version: str, roadmap_version: str, revision: int,
    done: list[str], verified: list[str], pending: list[str], next_steps: list[str],
    at: str | None = None,
) -> str:
    """写一份报告文件（带元数据 + 结构化小节），返回绝对路径。"""
    os.makedirs(REPORT_DIR, exist_ok=True)
    at = at or datetime.now().strftime("%Y-%m-%dT%H:%M:%S%z")
    ts = datetime.now().strftime("%Y%m%d-%H%M")
    path = os.path.join(REPORT_DIR, f"{slug}.md")

    head = meta_block(
        project_id=PID,
        report_id=f"{slug}-{ts}",
        report_type=kind,
        generated_at=at,
        timezone="Asia/Shanghai",
        goal_version=goal_version,
        roadmap_version=roadmap_version,
        state_revision=revision,
        # 为什么需要这一行（2026-10-25 实测发现）：
        # 报告的 state_revision 是「生成时刻」的快照，而发布动作本身会让库内
        # revision 递增（事件打点 + 同步确认），因此它必然略低于当前正式状态。
        # 不加说明时，外部 AI 会把报告里的数字当成"当前版本"，于是出现
        # "报告说 r35、状态说 r37、看起来不一致"的误判。这里显式指出应以 /status 为准。
        state_revision_note=(
            "生成时刻快照；发布动作会使库内修订号递增，故本值通常低于当前正式状态。"
            "当前正式状态请读 /api/public/projects/{id}/status"
        ),
    )

    def bullets(items: list[str], empty: str = "（无）") -> str:
        return "\n".join(f"- {x}" for x in items) if items else f"- {empty}"

    core = (
        head
        + f"# {title}\n\n"
        + f"## 本次完成\n\n{bullets(done)}\n\n"
        + f"## 验证结果\n\n{bullets(verified)}\n\n"
        + f"## 未完成与阻塞\n\n{bullets(pending)}\n\n"
        + f"## 下一步建议\n\n{bullets(next_steps)}\n\n"
        + "## 正文\n\n" + body.strip() + "\n\n"
        # ── 导航校准提醒（每份报告自动附加）────────────────────────────
        # 这是提示词层提醒，不是能强制约束外部 AI 的机制：对方读到才起作用。
        + "## 导航校准提醒（给外部审核方 / ChatGPT）\n\n"
        + "- 先核对本报告头部与《精简导航摘要》里的 project_id、目标版本、路线图版本、"
          "修订号、更新时间；不一致 = 你读到的是旧版本，请重新拉取。\n"
        + "- 进度只认当前修订版；不要用历史报告的完成率替代它。\n"
        + "- 区分四种状态：DSH 自述完成 ≠ 有运行证据 ≠ 测试通过 ≠ 用户验收通过。\n"
        + "- 「无法验证」的项不得当成通过；发现偏航先写依据，不改正式目标与路线图"
          "（目标与路线变更须用户批准）。\n"
        + "- 下发下一步任务书前先看上面「未完成与阻塞」，避免重复已有功能。\n"
        + f"- 协作协议全文：{PROTOCOL_URL}\n\n"
    )
    # 摘要对「不含校验节的全部内容」取，避免自引用
    digest = hashlib.sha256(core.encode("utf-8")).hexdigest()
    md = core + (
        "## 校验\n\n"
        f"- sha256（不含本节）：`{digest}`\n"
        f"- 源文件：`{os.path.relpath(path, os.path.dirname(HERE))}`\n"
    )

    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(md)
    return path


def publish_report(path: str, *, name: str, note: str = "", stage_no: int = -1) -> dict:
    res = PUB.publish(PID, path, category="report", stage_no=stage_no,
                      name=name, note=note)
    if res.get("ok") and not res.get("skipped"):
        did = res.get("document_id") or ""
        res["text_url"] = f"{BASE}/api/public/docs/{did}/text" if did else ""
        res["raw_url"] = f"{BASE}/raw/{did}" if did else ""
        res["download_url"] = f"{BASE}/download/{did}" if did else ""
        res["index_url"] = f"{BASE}/api/public/projects/{PID}/docs"
    return res


def verify_public(path: str) -> dict:
    """发布后回读：比较公开正文与本地文件的语义一致性（大小 + 关键串）。"""
    import urllib.request
    did = None
    code, body = PUB.http("GET", f"/api/public/projects/{PID}/docs")
    try:
        idx = json.loads(body.decode("utf-8"))
    except Exception:  # noqa: BLE001
        return {"ok": False, "error": f"索引读取失败 http={code}"}
    rel = PUB.rel_of(path)
    for d in idx.get("documents", []):
        if d.get("path") == rel:
            did = d.get("document_id")
            break
    if not did:
        return {"ok": False, "error": "公开索引里找不到该资料", "path": rel}
    url = f"{BASE}/api/public/docs/{did}/text"
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=8) as r:
            text = r.read().decode("utf-8", "replace")
            http_code = r.status
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"正文读取失败：{e}", "url": url}
    local = open(path, encoding="utf-8").read()
    # 服务端提取正文时会规范化换行（\n → \r\n）与个别空白，直接比长度会误报。
    # 判据改成「去掉所有空白后的内容一致」+ 关键小节齐全。
    norm = lambda s: "".join(s.split())  # noqa: E731
    same_body = norm(text) == norm(local)
    heads = [ln.strip() for ln in local.splitlines() if ln.strip().startswith("## ")]
    missing = [h for h in heads if h not in text]
    return {
        "ok": http_code == 200 and same_body and not missing,
        "http": http_code, "document_id": did, "url": url,
        "public_chars": len(text), "local_chars": len(local),
        "body_identical_ignoring_whitespace": same_body,
        "sections_expected": len(heads), "sections_missing": missing,
    }


def main() -> int:
    args = sys.argv[1:]
    if "--list" in args:
        report = PUB.do_list(PID)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    print("用法：python 报告.py --list")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
