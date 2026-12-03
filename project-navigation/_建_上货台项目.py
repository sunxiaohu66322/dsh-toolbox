# -*- coding: utf-8 -*-
"""_建_上货台项目.py —— 把「上货台」登记进 graph.db 并设为公开（幂等）

做四件事：
  ① 建项目（已存在则复用，绝不重复建）
  ② 写最终目标 + 成功条件 + 禁止事项（goal_version=v1）
  ③ 写七阶段路线图（业务阶段 1.0–5.0，每阶段带完成条件）（roadmap_version=v1）
  ④ 置为公开，slug=shanghuotai

用法：
    python _建_上货台项目.py            # 执行
    python _建_上货台项目.py --dry-run  # 只看要写什么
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

PROJECT_NAME = "上货台"
SLUG = "shanghuotai"

GOAL = (
    "把外部取得的真实详细商品卡导入上货台，在一套统一商品库中完成：完整媒体落地（主图/轮播/详情/"
    "SKU 图/视频全部下载到本地）、图片与视频的修改-替换-版本确认与回库、品牌词与敏感词精筛及人工审核、"
    "最终上货商品资料整理，最后分别生成符合微信小店 19 列与抖店 16 列实际模板的上货数据包，"
    "并明确区分「模板级导出成功」与「真实平台导入成功」。"
)

SUCCESS = [
    "导入真实详细商品卡不丢原始 JSON、SKU、价格、库存、属性与媒体信息",
    "商品涉及的图片与视频全部落地本地，并逐项核对成功/失败/跳过/去重",
    "2.5 能看到全部图片缩略图、视频播放与本地文件定位，下载状态真实",
    "主图唯一、轮播有序、详情图完整、SKU 图归属正确、视频与商品绑定",
    "4.1 修改并确认的图片/视频能被 2.5 重新打开看到、被 5.0 导出读取",
    "原始媒体始终保留，任何版本替换都不覆盖原文件",
    "精筛区分 通过/拦截/待人工/未检测或证据不足/执行失败 五态，失败不得当通过",
    "微信导出 19 列、抖店导出 16 列分别适配各自行模型，多 SKU 不丢不错位",
    "导出前预检能准确列出缺失字段、未确认主图、待上传媒体",
    "本地绝对路径绝不冒充公网 URL；缺图床时输出待上传清单",
    "正式 EXE 包含最新代码，数据目录与配置不被打包破坏",
]

FORBIDDEN = [
    "不得为了让字段不为空而猜测主图、SKU 归属或媒体顺序",
    "不得覆盖或删除原始图片、视频与原始 JSON",
    "不得把未完成检测（OCR 未跑/词库加载失败）当作通过",
    "不得把本地路径写成线上图片 URL",
    "不得在没有平台导入权限时宣称已真实上架成功",
    "不得为低优先级问题中断主线施工",
    "不得重建已经能工作的模块（下载器、编辑器、删除与回收站）",
    "不得虚构商品数据或测试样本冒充真实采集结果",
]

STAGES = [
    "1.0 初级筛选",
    "2.0 详细商品卡导入",
    "2.5 本地商品库与媒体落地",
    "3.0 商品精筛与人工审核",
    "4.0 图片检测与局部消除",
    "4.1 人工审核与媒体版本确认",
    "5.0 微信/抖店商品包导出",
]

CONDS = [
    "从外部软件取得商品清单并按规则初筛，保留/剔除原因可复核",
    "详细商品卡导入后原始 JSON、SKU、价格库存、属性、媒体 URL 一条不丢",
    "商品、SKU、图片、视频、下载状态在界面完整可见；全部媒体落地本地并完成数量对账",
    "精筛五态齐备，品牌词/敏感词/豁免/人工裁决全部可追溯，证据不足不放行",
    "能定位违规文字证据，自动候选消除与人工修改可用，产物不覆盖原图",
    "确认后的图片/视频成为商品当前版本，重开仍正确，导出读到确认版本",
    "两个平台按各自模板生成数据包，列数/行数/SKU 对应/媒体版本经模板级验证",
]

WEIGHTS = [0.5, 1.0, 1.5, 1.5, 1.0, 1.5, 2.0]


def main() -> int:
    dry = "--dry-run" in sys.argv
    print(json.dumps({
        "project": PROJECT_NAME, "slug": SLUG,
        "stages": len(STAGES), "goal_len": len(GOAL),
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
        # 已存在时按名字找回来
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
    rm = NL.set_roadmap(pid, stages, actor="agent", note="上货台七阶段业务路线")
    print("set_roadmap →", json.dumps(rm, ensure_ascii=False))

    # ④ 公开 + slug
    pub = NL.set_public(pid, True, slug=SLUG, actor="human")
    print("set_public →", json.dumps(pub, ensure_ascii=False))

    snap = NL.snapshot(pid, public_only=True)
    print("snapshot keys =", sorted(snap.keys()) if snap else None)
    print("PUBLIC_URL_PATH = /p/%s" % (pub.get("public_slug") or SLUG))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
