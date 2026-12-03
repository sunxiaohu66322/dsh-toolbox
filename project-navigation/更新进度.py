# -*- coding: utf-8 -*-
"""更新进度.py —— 把本项目的真实进度写回 graph.db（并触发同步）

诚实原则：
  · 只有「实测通过」才记 100%；
  · 插件界面尚未在重启后亲手点过 → 阶段3 记 70%，不记 100%；
  · 未验证项一律写进 blockers，不粉饰。
"""
from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import 导航库 as NL  # noqa: E402

PID = "p-b0e5dcc0"

# 阶段 → 真实完成度（依据见 evidence_summary）
PCTS = {
    0: 100,  # 调查现有系统并确定复用方案（基线已成型）
    1: 100,  # 目标地图与路线校准（projects 16 列 + 4 表 + 版本历史）
    2: 70,   # 对话级导航插件（代码完成、语法通过、API 全通；界面待重启实测）
    3: 100,  # 公共状态服务器（9180，24 项安全测试全过）
    4: 100,  # 域名外网访问（HTTPS 200，国内直连约 1s）
    5: 100,  # 自动上传与状态一致性（事件驱动 + 兜底 + 重试 + 冲突）
    6: 100,  # ChatGPT 可读信息（网页 + 5 个 JSON + digest）
    7: 100,  # 下一批提示词生成（引用版本、落库可追溯）
    8: 90,   # 完整闭环验收（23 项自动通过，1 项待人工）
    9: 100,  # 成本与维护（运维脚本 + 零付费依赖）
}

NEXT_ACTION = (
    "重启 DSH 后点开输入框右侧「📈 进度」：确认①显示本对话绑定的项目"
    "②目标/路线图版本与修订号正确③同步状态可见；通过后阶段3 置 100%，"
    "再跑一次 运维.py status 与 同步.py --check 收尾。"
)

BLOCKERS = [{
    "what": "插件界面实测未完成",
    "why": "插件改动（host 半新增 /nav 路由、client 半新增对话绑定头）只在 DSH 启动时加载",
    "owner": "用户",
    "action": "重启 DSH：双击 I:\\DSHHome\\DSH-Desktop-Start.cmd",
    "impact": "只影响悬浮窗界面；9180 的 API 与公开站已全部实测可用",
}]

PENDING = [{
    "q": "Cloudflare 的 Browser Integrity Check 是否关闭",
    "now": "保持开启；已为 /health、/api/public/*、/p/* 加了 WAF skip，GPTBot 与 OAI-SearchBot 实测 200",
    "consequence": "带 Python 默认 UA 的客户端（Python-urllib/x）仍会被拦 403",
    "advice": "保持现状；本地脚本统一带自定义 UA 即可，不动全区设置",
}]

EVIDENCE = {
    "安全测试": "24/24 通过（鉴权/穿越/超大包/版本冲突/限流/泄密/边缘拒访）",
    "端到端验收": "23/23 自动通过，1 项待人工（插件界面）",
    "外网访问": "https://nav.1319766413.lifestyle/health → 200，国内直连 1.0s",
    "数据库迁移": "projects +16 列、新增 4 表，integrity_check=ok，改前已备份",
    "真实缺陷已修": "3 处（隧道回源绕过回环校验、tasks_brief 缺失、运维误报 403）",
}


def main() -> int:
    r1 = NL.set_progress(PID, PCTS, current_stage=2, actor="agent",
                         note="阶段1–10 实测进度（阶段3 待界面验证）")
    print("[进度]", r1)

    r2 = NL.patch_status(PID, next_action=NEXT_ACTION, blockers=BLOCKERS,
                         pending_decisions=PENDING, evidence_summary=EVIDENCE,
                         actor="agent")
    print("[状态]", r2)

    # 架构图：把出口层从 pending 更新为已验证
    con = NL.connect()
    try:
        row = con.execute("SELECT architecture FROM projects WHERE id=?", (PID,)).fetchone()
        arch = json.loads(row["architecture"] or "{}") if row else {}
    finally:
        con.close()
    for layer in arch.get("layers", []):
        if layer.get("name") == "出口层":
            for m in layer.get("modules", []):
                if m.get("id") == "tunnel":
                    m["status"] = "verified"
                    m["detail"] = ("cloudflared 命名隧道 2248bcf3 → 127.0.0.1:9180；"
                                   "HTTPS 由 Cloudflare 终结；仅暴露只读路径")
        if layer.get("name") == "服务层":
            for m in layer.get("modules", []):
                if m.get("id") == "public-svc":
                    m["status"] = "verified"
                if m.get("id") == "syncer":
                    m["status"] = "verified"
        if layer.get("name") == "数据层":
            for m in layer.get("modules", []):
                if m.get("id") == "snapshot":
                    m["status"] = "verified"
    arch["verified_at"] = NL.now()
    print("[架构]", NL.set_architecture(PID, arch))

    snap = NL.snapshot(PID, public_only=False)
    print(f"\n最终：overall={snap.get('overall')}% current_stage={snap.get('current_stage')}"
          f" revision=r{snap.get('revision')}")
    print("阶段：", " | ".join(
        f"{i+1}.{s['name']}={s['pct']:.0f}%" for i, s in enumerate(snap.get("stage_plan") or [])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
