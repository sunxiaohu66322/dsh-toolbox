# -*- coding: utf-8 -*-
"""_更新_抖音进度.py —— 把抖音项目的真实进度写回 graph.db（并触发同步）

诚实原则：
  · 只有「实测通过」才记 100%；
  · 浏览器全灭 → 阶段 3 记 60%，不记 100%；
  · 79 条任务无消费者 → 阶段 4 记 50%；
  · 未验证项一律写进 blockers，不粉饰。

用法：python _更新_抖音进度.py
"""
from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import 导航库 as NL  # noqa: E402

PID = "p-0a83efab"

# 阶段 → 真实完成度（0-based 索引，对应 8 阶段）
PCTS = {
    0: 100,  # 现状冻结与唯一事实清单（13 节报告，全项有证据）
    1: 100,  # 收藏真实账本与对账（742 归因、数字闭合 5298+162=5460）
    2: 60,   # Ego 浏览器控制（技术验证过 ownership=agent，但当前 5 端口全灭）
    3: 50,   # 同步+队列优先级+task_id（task_id 四处已接、优先级真生效；同步因浏览器失败）
    4: 40,   # 下载/分类/STT/VLM 闭环（STT 真跑成功；VLM 崩；入库未真跑）
    5: 40,   # 统一 AI 控制 API 与监控页（112 路由、tasks/queue/reconcile/logs 通；无监控页）
    6: 0,    # 统一回归与真实业务验收
    7: 0,    # 备份兼容与最终交付
}

NEXT_ACTION = (
    "按四步走：①先做无需授权的安全修复（dashboard 硬编码文案 / 单独处理结果.json 单例 / "
    "sync_result_to_kb 原始 ID 可追溯 / 任务消费者与恢复逻辑 / 备份回滚方案）；"
    "②只读诊断 9977 与 8081（不重复启动、不终止未授权进程）；"
    "③打通真实任务链，先用一条安全样本验收；"
    "④等 Ego 空间可用后验证同步并接入监控页。"
)

BLOCKERS = [
    {
        "what": "STT 9977 未运行",
        "why": "stt-server.exe 进程不存在，端口无监听",
        "owner": "本机",
        "action": "Start-Process F:\\stt-20250805\\stt-server.exe -WorkingDirectory F:\\stt-20250805（set.ini 已为 devtype=cuda）",
        "impact": "705 条待转写一条都跑不了",
    },
    {
        "what": "视觉 8081 僵尸进程占资源",
        "why": "llama-server PID 44932：CPU 616s / 内存 3447MB / 端口不开 / 日志停在 04:52:27",
        "owner": "用户批准",
        "action": "需主人批准后终止 PID 44932，再按需 ensure_up 重新拉起",
        "impact": "占 7.5GB 显存中的大部分（GPU 7517/8192），VLM 与转写都无法进行",
    },
    {
        "what": "浏览器调试口全灭",
        "why": "9222/9223/9333/9224/9225 全无监听；dashboard 自报 browser.ok=false",
        "owner": "用户",
        "action": "需要主人开一次 ego 调试口，或授权启动专用实例",
        "impact": "收藏夹同步必然失败（「拉不到收藏夹列表」）",
    },
    {
        "what": "79 条 queued 任务无消费者",
        "why": "阶段五_执行器.py 只被手工 --real 调用过，无定时任务/无服务在调它",
        "owner": "待实施",
        "action": "接入调度（定时或事件触发）",
        "impact": "任务表静止，download/vlm 数字不推进",
    },
]

PENDING = [
    {
        "q": "免做清单.json 与 subtitle_status=3 二选一",
        "now": "两套并存：免做清单.json 已有 100+ 条 no_speech；subtitle_status=3 全库 0 条",
        "consequence": "新状态值永远不生效，AI 读哪套都可能错",
        "advice": "建议把清单迁进 videos（subtitle_status=3），停用 JSON",
    },
    {
        "q": "162 条台账残留如何定性",
        "now": "已识别为「本次未枚举到」，其中 12 条有本地文件、150 条建库初空记录",
        "consequence": "无法回答「这条作品现在到底在哪」",
        "advice": "需逐条探活（平台是否还存在），本轮未做",
    },
    {
        "q": "75 条「磁盘有台账无」归属",
        "now": "已登记为 classify 任务（priority=90），未猜归属",
        "consequence": "磁盘 mp4 1397 与 ds=2 1294 差 103 无法完全解释",
        "advice": "待人工确认或从文件名/元数据补证",
    },
    {
        "q": "graph.db 里 16 条历史测试项目是否清理",
        "now": "E2E测试A/B-052356、052448、验收-左卡右详情-* 等仍在，is_public=0",
        "consequence": "不影响公开站，但项目列表变长",
        "advice": "可软删（is_deleted=1），保留痕迹",
    },
]

EVIDENCE = {
    "现状调查": "13 节报告，零修改零写入，全部结论有代码行号或实测响应支撑",
    "对账闭合": "平台 6322 − 不可枚举 1015 = 枚举 5307 − 跨夹重复 9 = distinct 5298 + 台账残留 162 = 台账 5460；枚举有台账无 = 0",
    "STT 真跑": "7699823879774014746 → 7300 B / 379 行真实中文 SRT；CPU 399.8s(1.99x) → CUDA 41.2s(0.20x)，快 9.7 倍",
    "磁盘入账": "ds=2 的 1294 条逐条验证文件存在，零不一致",
    "插队生效": "dry-run 实测：队列 2 条排在收藏夹 3 条之前，p=0 优先，追加不替换",
    "短链缓存": "成本 3.08s → 1.19s → 0.00s（缓存 + 坏链清理叠加）",
    "blocked 设计": "VLM 崩溃时 videos.vlm_status 仍为 0，未被误标失败",
    "归档链路": "内网+外网四端点全通：项目页 6577 B、正文 16855 字符、原文件 24705 B、/docs 索引 3 份",
}


def main() -> int:
    r1 = NL.set_progress(PID, PCTS, current_stage=3, actor="agent",
                         note="V3.0 八阶段实测进度（阶段3/4 因浏览器与消费者受阻）")
    print("[进度]", json.dumps(r1, ensure_ascii=False))

    r2 = NL.patch_status(PID, next_action=NEXT_ACTION, blockers=BLOCKERS,
                         pending_decisions=PENDING, evidence_summary=EVIDENCE,
                         actor="agent")
    print("[状态]", json.dumps(r2, ensure_ascii=False))

    snap = NL.snapshot(PID, public_only=False)
    print(f"\n最终：overall={snap.get('overall')}% current_stage={snap.get('current_stage')}"
          f" revision=r{snap.get('revision')}")
    print("阶段：", " | ".join(
        f"{i+1}.{s['name']}={s['pct']:.0f}%" for i, s in enumerate(snap.get("stage_plan") or [])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
