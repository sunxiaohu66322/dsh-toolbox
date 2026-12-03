# -*- coding: utf-8 -*-
"""_建_换脸项目.py —— 把「换脸与人脸资产系统」登记进 graph.db 并设为公开（幂等）

做四件事：
  ① 建项目（已存在则复用，绝不重复建）
  ② 写最终目标 + 成功条件 + 禁止事项（goal_version=v1）
  ③ 写六阶段路线图（每阶段带完成条件）（roadmap_version=v1）
  ④ 置为公开，slug=faceswap

用法：
    python _建_换脸项目.py            # 执行
    python _建_换脸项目.py --dry-run  # 只看要写什么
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

PROJECT_NAME = "换脸与人脸资产系统"
SLUG = "faceswap"

GOAL = (
    "建立一套真正可以日常使用的 AI 换脸与人脸资产一体化系统：素材采集 → 原图管理 → "
    "多用途资产引用 → 质量检查 → 适配预检 → 用户确认 → 视频换脸 → 输出质量诊断 → "
    "失败归因 → 素材缺口分析 → 素材补充 → 回归验证。整条链路围绕同一套人物、原图、"
    "资产用途、审核状态、换脸任务和质量结果运作，统一入口 127.0.0.1:8189。"
)

SUCCESS = [
    "资产审核结果确实影响换脸候选的选择（当前不影响：换脸链路根本不查资产库）",
    "原图实体与用途引用能正确映射到现有资产，联合键 (person_id, asset_id) 贯穿全链",
    "完全重复的文件不重复计算素材覆盖率",
    "不同用途引用不导致图片丢失或错误归属",
    "低清 / 多脸 / 严重遮挡的素材不被当成可靠参考图",
    "预检给出可解释判断，并明确标注哪些结论未经人工校准",
    "换脸后诊断能分析真实输出，不只凭任务状态宣称画质合格",
    "固定测试素材可重复执行并前后对照",
    "主要功能能通过 8189 使用",
    "生产变更具有备份、验证和回滚方案，每项通过结论都能找到实际证据",
]

FORBIDDEN = [
    "未获批准修改 HuanlianService.py 生产逻辑、审核服务代码、任务持久化格式或生产库结构",
    "未获批准启用新生产路由、重启或终止现有服务",
    "删除、移动、重命名真实素材",
    "修改 GPEN / 换脸模型 / 既有工作流参数（GPEN 固定 512）",
    "用未校准的评分自动拒绝素材（auto_reject 代码层写死 false）",
    "为旧任务猜测回填 person_id / asset_id / 哈希",
    "跨人物引用只用自增 asset_id（必须联合键）",
    "把 S2（新预检）与 S3（生产 /api/face_match）混为同一算法",
    "把「补丁已准备」写成「功能已上线」",
]

STAGES = [
    "0 真实基线",
    "1 审核可诊断",
    "2 任务资产追溯",
    "3 只读预检接入 8189",
    "4 追溯状态展示",
    "5 联合回归与部署验收",
]

CONDS = [
    "端口/进程/文件哈希/任务结构现场实测，历史结论逐条核对并记录差异",
    "审核服务有生命周期日志，能区分正常退出/启动失败/请求错误/异常；不谎称能识别关闭者",
    "新任务记录人物+参考文件+哈希+输出，旧 42 条保持 legacy_unlinked 不猜测回填",
    "预检以独立路由接入，与 S3 逐字节隔离，未校准前 auto_reject 恒 false",
    "任务列表按真实 trace 字段显示五态，无 trace 才回退历史未关联",
    "四补丁合并后编译通过、85 项测试全过、真实回归 S3 零变化，且每包可独立回滚",
]

WEIGHTS = [1.0, 1.0, 1.5, 2.0, 1.0, 2.0]


def main() -> int:
    dry = "--dry-run" in sys.argv
    print(json.dumps({"project": PROJECT_NAME, "slug": SLUG,
                      "stages": len(STAGES), "goal_len": len(GOAL)}, ensure_ascii=False))
    if dry:
        print("--dry-run：不写库")
        return 0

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
        print("拿不到 project_id，停止")
        return 2
    print("project_id =", pid)

    g = NL.set_goal(pid, GOAL, success_criteria="\n".join(SUCCESS),
                    forbidden_scope="\n".join(FORBIDDEN), actor="agent")
    print("set_goal →", json.dumps(g, ensure_ascii=False))

    stages = [{"no": i + 1, "name": n, "cond": CONDS[i], "weight": WEIGHTS[i], "pct": 0.0}
              for i, n in enumerate(STAGES)]
    rm = NL.set_roadmap(pid, stages, actor="agent", note="换脸系统 V35 六阶段路线")
    print("set_roadmap →", json.dumps(rm, ensure_ascii=False))

    pub = NL.set_public(pid, True, slug=SLUG, actor="human")
    print("set_public →", json.dumps(pub, ensure_ascii=False))

    snap = NL.snapshot(pid, public_only=True)
    print("snapshot keys =", sorted(snap.keys()) if snap else None)
    print("PUBLIC_URL_PATH = /p/%s" % (pub.get("public_slug") or SLUG))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
