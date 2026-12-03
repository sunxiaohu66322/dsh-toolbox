# -*- coding: utf-8 -*-
"""_建_抖音项目.py —— 把「抖音知识库采集系统」登记进 graph.db 并设为公开（幂等）

做四件事：
  ① 建项目（已存在则复用，绝不重复建）
  ② 写最终目标 + 成功条件 + 禁止事项（goal_version=v1）
  ③ 写八阶段路线图（V3.0 总任务书的阶段，每阶段带完成条件）（roadmap_version=v1）
  ④ 置为公开，slug=douyin-kb

用法：
    python _建_抖音项目.py            # 执行
    python _建_抖音项目.py --dry-run  # 只看要写什么
"""
from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "任务图谱")))

import 导航库 as NL      # noqa: E402
import 项目管理 as PM    # noqa: E402

PROJECT_NAME = "抖音知识库采集系统"
SLUG = "douyin-kb"

GOAL = (
    "建成一套可持续挂机、可对账、可恢复、可通过 API 控制的抖音收藏采集与媒体处理系统："
    "抖音收藏夹可全量或指定同步；每条作品有稳定身份与可追溯原始链接；"
    "同步→下载→STT→视频理解→知识入库形成完整任务链；单条分享链接高优先级不被批量阻塞；"
    "下载/字幕/图文资源正确关联分类；媒体库反映真实处理结果而非只展示台账数量；"
    "所有失败/阻塞/缺失/未完成状态准确可识别；AI 可通过外部 API 查询状态、提交任务、查看日志、恢复失败任务；"
    "浏览器操作走 Ego 正式 AI 专用空间不抢用户日常浏览器；有独立运行监控页；"
    "可长时间后台运行且中断后可恢复；最终可对收藏记录逐条对账解释每条作品真实去向。"
)

SUCCESS = [
    "收藏夹可全量同步，也可只同步指定收藏夹，范围参数真实生效",
    "每条作品有稳定的平台作品 ID 与可追溯的原始分享链接",
    "同步、下载、STT、视频理解、知识入库形成完整任务链，每步有 task_id 可查",
    "单条分享链接具有高优先级，不会被长时间批量任务阻塞",
    "下载、字幕、图文和其他资源能正确关联和分类",
    "媒体库反映真实的处理结果，而不是只展示台账数量",
    "所有失败、阻塞、缺失和未完成状态都能被准确识别",
    "AI 可通过外部 API 查询状态、提交任务、查看日志、恢复失败任务",
    "通过 Ego 正式支持的 AI 专用空间完成浏览器操作，不抢用户日常浏览器",
    "有独立运行监控页，以接近命令行仪表盘的形式显示进度/队列/日志/错误/资源",
    "系统可长时间后台运行，任务中断后能够恢复",
    "最终可对收藏记录逐条对账，解释每条作品当前的真实去向",
]

FORBIDDEN = [
    "不得把未下载、未转写或无法访问的作品计入成功",
    "不得把接口 200、DOM 存在或单测通过当作业务验收",
    "不得为显示完成而伪造成功状态或改页面数字",
    "不得用平台声明的 total_number 当分母算完成率",
    "不擅自批量移动、覆盖或删除历史媒体；不擅自重建数据库",
    "不得抢占用户日常浏览器、标签页或鼠标；不重启用户的 Ego 实例",
    "不得在环境故障时把业务数据标成失败（只标任务 blocked）",
    "不得为低优先级问题中断主线",
    "不得虚构测试结果或把计划描述成已完成",
]

STAGES = [
    "1 现状冻结与唯一事实清单",
    "2 收藏真实账本与对账机制",
    "3 Ego 浏览器控制不抢用户环境",
    "4 可靠同步 + 队列优先级 + 统一 task_id",
    "5 下载/分类/STT/视频理解闭环",
    "6 统一 AI 控制 API 与监控页",
    "7 统一回归与真实业务验收",
    "8 备份兼容与最终交付",
]

CONDS = [
    "现有功能/仅接口/未接通/已测试/有数据风险 五类分清，每一项有代码或实测证据",
    "742 条差异逐项归类；每夹可单独对账；重复运行不重复建作品或下载任务",
    "按 Ego 官方 Skill/TaskSpace 执行；连续两次任务通过同一受控空间；用户页面不受干扰",
    "P0 单条链接优先于未开始的批量；同作品重复提交不重复下载；中断后可恢复",
    "≥10 个真实作品端到端通过，覆盖普通/较长/无语音/图文/失败恢复",
    "health/dashboard/folders/reconcile/tasks/queue/logs/events 齐备；监控页展示真实进度",
    "12 项核心验收全过，不能只看 HTTP 200；失败必有可查原因或明确未知状态",
    "改前备份；数据库变更可回滚；最终报告区分已验证/仅接口/未通过/无法验证",
]

WEIGHTS = [1.0, 2.0, 1.5, 2.0, 2.0, 1.5, 2.0, 1.0]


def main() -> int:
    dry = "--dry-run" in sys.argv
    print(json.dumps({
        "project": PROJECT_NAME, "slug": SLUG,
        "stages": len(STAGES), "goal_len": len(GOAL),
        "success": len(SUCCESS), "forbidden": len(FORBIDDEN),
    }, ensure_ascii=False))

    if dry:
        print("--dry-run：不写库")
        return 0

    # ① 建项目（已存在则复用）
    r = PM.create_project(PROJECT_NAME, goal=GOAL, stages=STAGES,
                          weights=WEIGHTS, conds=CONDS)
    print("create_project →", json.dumps(r, ensure_ascii=False))
    pid = r.get("project_id") or r.get("id") or r.get("pid")
    if not pid:
        for p in NL.list_all(live_only=True):
            if p.get("name") == PROJECT_NAME:
                pid = p.get("id")
                break
    if not pid:
        print("❌ 拿不到 project_id，停止")
        return 2
    print("project_id =", pid)

    # ② 目标 + 成功条件 + 禁止事项
    g = NL.set_goal(pid, GOAL,
                    success_criteria="\n".join(SUCCESS),
                    forbidden_scope="\n".join(FORBIDDEN),
                    actor="agent")
    print("set_goal →", json.dumps(g, ensure_ascii=False))

    # ③ 路线图
    stages = [{"no": i + 1, "name": n, "cond": CONDS[i], "weight": WEIGHTS[i], "pct": 0.0}
              for i, n in enumerate(STAGES)]
    rm = NL.set_roadmap(pid, stages, actor="agent", note="抖音知识库采集系统 V3.0 八阶段路线")
    print("set_roadmap →", json.dumps(rm, ensure_ascii=False))

    # ④ 公开 + slug（主人本轮明确要求上传到网站）
    pub = NL.set_public(pid, True, slug=SLUG, actor="human")
    print("set_public →", json.dumps(pub, ensure_ascii=False))

    print()
    print("完成。project_id =", pid, "｜ slug =", SLUG)
    return 0


if __name__ == "__main__":
    sys.exit(main())
