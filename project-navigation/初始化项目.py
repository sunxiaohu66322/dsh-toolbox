# -*- coding: utf-8 -*-
"""初始化项目.py —— 把「DSH 项目导航系统」正式登记进 graph.db

做四件事（幂等：重复跑不会重复建）：
  ① 建项目（已存在则复用，不重复建 —— 对齐 项目管理.create_project 的规则）
  ② 写最终目标 + 成功条件 + 禁止事项（goal_version=v1）
  ③ 写十阶段路线图（每阶段带完成条件，roadmap_version=v1）
  ④ 写架构图数据 + 绑定当前会话 + 置为公开

用法：
    python 初始化项目.py
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import 导航库 as NL

sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "任务图谱")))
import 项目管理 as PM  # noqa: E402

PROJECT_NAME = "DSH 项目导航系统"

GOAL = (
    "建成一套可持续使用的「项目导航闭环」：我与 ChatGPT 商定项目最终目标，DSH 负责实际执行并"
    "自动保存任务、执行结果与验证证据；本地同步程序把状态发布到自己的域名；ChatGPT 通过公开网页"
    "或 API 读取最新状态，判断项目是否偏航并帮助制定下一批执行任务。"
    "要求可靠、低成本、可恢复、多项目多对话严格隔离；第一版不要求无人值守，也不要求 ChatGPT 控制 DSH。"
)

SUCCESS_CRITERIA = "\n".join([
    "1. 复用现有 graph.db 与任务管理服务，目标与路线图可持久化；",
    "2. DSH 对话级导航插件能正常加载并实际使用（悬浮窗入口，按当前对话显示正确项目）；",
    "3. 多项目、多对话绑定可靠，切换对话不会串数据；",
    "4. 本地同步程序能自动发布项目状态（事件触发 + 定期兜底 + 失败重试）；",
    "5. 公共服务器提供经筛选的只读网页与 JSON API，无需登录；",
    "6. 在真实网络条件下用自有域名从外网成功访问；",
    "7. ChatGPT 可读取的状态包含目标、路线、进度、验证证据与下一步；",
    "8. 状态更新、重试、版本冲突与错误提示经过实际测试；",
    "9. 生成的执行提示词引用正确项目与最新版本号；",
    "10. 安全与恢复检查通过，且已完成真实端到端验收（不是只有代码与接口）。",
])

FORBIDDEN_SCOPE = "\n".join([
    "1. 不重建已存在的任务数据库或结算服务（graph.db / 项目管理.py 是既有资产）；",
    "2. 不把左侧全局任务看板当作对话级导航插件的最终交付；",
    "3. 不做只有界面没有真实数据链路的空壳；",
    "4. 不做只有上传接口而没有实际自动同步；",
    "5. 不只做本地服务器而不验证域名访问能力；",
    "6. 不伪造测试结果、不把计划描述成已完成；",
    "7. 不把 DSH 管理接口、任务数据库、内部文件浏览器暴露到公网；",
    "8. 不擅自购买服务、更改域名注册商或做不可逆数据修改；",
    "9. AI 提议的任务一律 pending=1，绝不自动转正；",
    "10. 快照不得包含密钥、内部路径、完整聊天记录或原始数据库。",
])

ROADMAP = [
    ("调查现有系统并确定复用方案",
     "形成实施基线：可复用功能 / 需修改模块 / 必须新增模块 / 真实技术限制，且不再停留在报告阶段"),
    ("建立目标地图和路线校准能力",
     "每项目具备唯一 ID、目标版本、成功条件、禁止事项、阶段路线图与验收标准；变更留历史版本"),
    ("实现对话级 DSH 导航插件",
     "悬浮窗可开，显示当前对话绑定的项目；首页/路线图/架构图/执行记录/多对话隔离五项可用"),
    ("实现本地托管的公共状态服务器",
     "只读网页与 JSON API 可用；内部上传需鉴权；字段白名单、限流、版本冲突、备份恢复齐备"),
    ("解决域名到本地的外网访问",
     "外网用自有域名访问成功（HTTPS），且未暴露任何内部端口"),
    ("实现自动上传与状态一致性",
     "结算/路线变更触发同步；失败可重试不丢状态；旧版本不能覆盖新版本；定期比对修正遗漏"),
    ("生成 ChatGPT 可读取的导航信息",
     "稳定公开地址 + 结构化 JSON + 精简摘要；过期/缺证据时明确报告，不把旧状态当事实"),
    ("自动生成下一批执行提示词",
     "提示词引用当前目标版本/路线图版本/修订号，可追溯；只安排下一批工作并约束范围"),
    ("验证完整导航闭环",
     "任务书§11 的 18 项验收逐条实测通过（含两项目两对话隔离、断网重试、旧版本拒绝）"),
    ("成本、可靠性与维护",
     "零付费依赖；有明确的启动/停止/状态检查/恢复方式；资源消耗与失败留痕可控"),
]


def main() -> int:
    PM.ensure_tables()  # 幂等，保证 projects/changesets 存在

    # ① 建项目（或复用）
    r = PM.create_project(PROJECT_NAME, GOAL)
    if r.get("ok"):
        pid = r["project_id"]
        print(f"[新建] {pid}  {PROJECT_NAME}")
    else:
        pid = r.get("existing_id")
        if not pid:
            print("[FAIL]", r)
            return 1
        print(f"[复用] {pid}  {PROJECT_NAME}（已存在，不重复建）")

    # ② 目标 / 成功条件 / 禁止事项
    g = NL.set_goal(pid, GOAL, SUCCESS_CRITERIA, FORBIDDEN_SCOPE,
                    actor="agent", note="初始化：写入任务书原文提炼的最终目标")
    print("[目标]", g)

    # ③ 路线图
    stages = [{"name": name, "cond": cond, "weight": 1.0, "pct": 0.0}
              for name, cond in ROADMAP]
    rd = NL.set_roadmap(pid, stages, actor="agent",
                        note="初始化：任务书§3–§12 的十个阶段")
    print("[路线图]", rd, f"{len(stages)} 个阶段")

    # ④ 架构图数据（从实际系统结构写，不是示意图）
    arch = {
        "updated_by": "初始化项目.py",
        "layers": [
            {
                "name": "交互层",
                "modules": [
                    {"id": "plugin-ui", "label": "DSH 导航插件（悬浮窗）",
                     "detail": "dsh-taskcenter-ui · client 半 · slots 注入 conversation.input.right + shell.overlay",
                     "status": "existing"},
                    {"id": "public-site", "label": "公开状态网页", "detail": "项目导航/public 静态页",
                     "status": "new"},
                ],
            },
            {
                "name": "服务层",
                "modules": [
                    {"id": "graph-svc", "label": "任务图谱服务 9134", "detail": "图服务.py · 既有真源",
                     "status": "existing"},
                    {"id": "plugin-host", "label": "插件 host 半", "detail": "lib/index.js · /api/taskcenter/* 同源代理",
                     "status": "existing"},
                    {"id": "public-svc", "label": "公共状态服务器 9180", "detail": "服务器.py · 只读 API + 内部同步",
                     "status": "new"},
                    {"id": "syncer", "label": "本地同步程序", "detail": "同步.py · 事件触发 + 重试 + 版本冲突",
                     "status": "new"},
                ],
            },
            {
                "name": "数据层",
                "modules": [
                    {"id": "graph-db", "label": "graph.db（唯一真源）",
                     "detail": "nodes / edges / events / projects / changesets / session_bind / sync_log",
                     "status": "existing+extended"},
                    {"id": "snapshot", "label": "公开快照", "detail": "字段白名单序列化，不含内部路径与密钥",
                     "status": "new"},
                ],
            },
            {
                "name": "出口层",
                "modules": [
                    {"id": "tunnel", "label": "域名出口", "detail": "HTTPS 隧道 → 9180（仅暴露只读面）",
                     "status": "pending"},
                ],
            },
        ],
        "flows": [
            {"from": "plugin-ui", "to": "plugin-host", "label": "/api/taskcenter/*（同源，无 CORS）"},
            {"from": "plugin-host", "to": "graph-svc", "label": "127.0.0.1:9134 反代"},
            {"from": "graph-svc", "to": "graph-db", "label": "读写 SQLite"},
            {"from": "syncer", "to": "graph-db", "label": "读 revision 与快照字段"},
            {"from": "syncer", "to": "public-svc", "label": "POST /api/internal/sync（带 token）"},
            {"from": "public-svc", "to": "snapshot", "label": "落盘 + 校验版本"},
            {"from": "tunnel", "to": "public-svc", "label": "HTTPS 反代（只读路径）"},
            {"from": "public-site", "to": "public-svc", "label": "GET /api/public/*"},
        ],
    }
    print("[架构]", NL.set_architecture(pid, arch))

    # ⑤ 公开 + 会话绑定
    print("[公开]", NL.set_public(pid, True, "dsh-navigation", actor="human"))
    sid = NL.current_session()
    if sid:
        print("[绑定]", NL.bind_session(sid, pid, batch="batch-1",
                                      bound_by="human", note="导航系统自身作为第一个受管项目"))
    else:
        print("[绑定] 未取到 DSH_SESSION_ID，跳过")

    # ⑥ 回读验证
    snap = NL.snapshot(pid, public_only=True)
    print("\n=== 快照回读 ===")
    if not snap:
        print("[FAIL] 快照为空（is_public 未生效？）")
        return 1
    print(json.dumps({k: snap[k] for k in
                      ("id", "name", "goal_version", "roadmap_version", "revision",
                       "current_stage", "overall", "updated_at", "last_verified_at")},
                     ensure_ascii=False, indent=2))
    print("阶段数:", len(snap.get("stage_plan") or []))
    print("公开字段数:", len(snap.keys()))
    leaked = [k for k in snap if any(p in k.lower() for p in
                                     ("token", "secret", "password", "session_id", "xmind_path"))]
    print("泄密字段:", leaked or "无 ✓")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
