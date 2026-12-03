# -*- coding: utf-8 -*-
"""_发布_换脸资料.py —— 把「换脸系统」文件夹里的资料发布到项目导航公开站

用法：
    python _发布_换脸资料.py            # 发布并输出每个文件的访问地址
    python _发布_换脸资料.py --dry-run
"""
from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
WS = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import 资料发布 as DP  # noqa: E402

PID = "p-821a9073"
ROOT = os.path.join(WS, "换脸系统")
BASE = "https://nav.1319766413.lifestyle"

CATEGORY = {
    "00-项目控制": "control",
    "01-调查报告": "report",
    "02-实施记录": "report",
    "03-架构与设计": "design",
    "04-代码": "code",
    "05-对话归档": "doc",
    "06-版本与验收": "report",
}
NAME = {
    "项目控制文档.md": "项目控制文档",
    "V35_阶段0_真实基线.md": "V35 阶段0 真实基线",
    "V35_生产变更包_逐项说明与回滚.md": "V35 生产变更包 A/B/C/D 与回滚",
    "V35_预检与追溯契约.md": "V35 预检与追溯契约",
    "V35_本轮回答归档.md": "V35 本轮 DSH 回答归档",
    "V35_联合生产闭环验收报告.md": "V35 联合生产闭环验收报告",
    "trace_fields.py": "追溯对象纯逻辑（trace_fields）",
    "route_precheck.py": "预检 HTTP 层（route_precheck）",
    "patch_A_log.py": "补丁A 审核服务生命周期日志",
    "patch_B_trace.py": "补丁B 换脸任务资产追溯",
    "patch_C_route.py": "补丁C 8189 预检路由",
    "patch_D_ui.py": "补丁D 任务列表追溯徽章",
    "test_v35.py": "V35 联合测试（85 项）",
    "joint_regression.py": "V35 联合回归（真实数据）",
    "V35.1_生产部署与验收报告.md": "V35.1 生产部署与验收报告（A/B+D/C 三批已上线）",
    "V35.1_本轮回答归档.md": "V35.1 本轮 DSH 回答归档",
    "HuanlianService_部署后.py": "换脸服务主程序（部署后快照）",
    "pair_review_server_部署后.py": "审核服务（部署后快照）",
    "V35.2_阶段验收总报告.md": "V35.2 阶段验收总报告（校准准备/资产治理/换脸闭环）",
    "V35.2_资产治理与覆盖率报告.md": "V35.2 资产引用与重复治理 + 真实覆盖率",
    "V35.2_资产选择闭环设计.md": "V35.2 资产选择闭环设计（影子层）",
    "V35.2_审核说明_30组.md": "V35.2 30 组人工审核操作说明",
    "V35.2_本轮回答归档.md": "V35.2 本轮 DSH 回答归档",
    "v352_dup_verify.py": "重复四类核验（1540 组逐文件重算 SHA-256）",
    "v352_crop.py": "裁剪图治理分析",
    "v352_coverage.py": "八项覆盖率重算（幂等）",
    "test_v352.py": "V35.2 自检回归（51 项）",
    "V35.3_阶段验收总报告.md": "V35.3 阶段验收总报告（校准分组/归属补全/裁剪命名/选图原型）",
    "V35.3_裁剪命名与选图契约.md": "V35.3 裁剪命名契约 + 资产选择契约 + 生产接入差异",
    "V35.3_阶段证据摘要.md": "V35.3 阶段证据摘要（数字直接取自产物 JSON）",
    "V35.3_本轮回答归档.md": "V35.3 本轮 DSH 回答归档",
    "v353_scope_fill.py": "影子库归属补全（157 组逐条查证据）",
    "v353_cropgen.py": "裁剪内容寻址命名 + 完整记录 + 历史三级分类",
    "v353_select_asset.py": "资产选择与任务追溯影子原型",
    "v353_acceptance_prep.py": "真实换脸验收准备（只读备料）",
    "test_v353.py": "V35.3 自检回归（56 项）",
    "v353_collision_test.py": "真样本覆盖实验（14 项，真实图片）",
    "calibrate_review_分组校准版.py": "校准脚本（按参考图内容分组 + 留一组验证）",
    "V35.4_阶段验收总报告.md": "V35.4 阶段验收总报告（裁剪治理/校准/追溯/重复治理/换脸准备）",
    "patch_crop_naming.py": "裁剪命名生产补丁（check/apply/revert，未应用）",
    "v354_calib_readiness.py": "校准就绪度（只读，列出缺口）",
    "v354_crop_governance.py": "历史裁剪四态治理 + 隔离重算",
    "v354_dup_governance.py": "重复文件逐行审计（3114 文件全量复核）",
    "v354_swap_acceptance.py": "真实换脸验收准备（不启动 8188）",
    "v353_select_asset.py": "资产选择与任务追溯（含换脸请求构造与 legacy 核对）",
    "test_v353.py": "V35.4 自检回归（84 项）",
    "v353_collision_test.py": "真样本覆盖实验（14 项 + 并发锁）",
    "C1_阶段验收.md": "C1 阶段验收记录（校准前置/页面与通道实测/新旧映射对比）",
    "C1_人工审核入口与使用说明.md": "C1 人工审核入口与使用说明（30 组，8191）",
    "c1_analysis.py": "C1 复核脚本（旧映射30/30全落·几何姿态分离对照，只读）",
    "c1_page_check.mjs": "C1 审核页真浏览器检查（图片/卡片/报错）",
    "c1_page_controls.mjs": "C1 审核页控件核对（备注框/四按钮/技术细节）",
}


def main() -> int:
    dry = "--dry-run" in sys.argv
    files = []
    for dirpath, _, names in os.walk(ROOT):
        for n in sorted(names):
            if n.startswith('.'):
                continue
            files.append(os.path.join(dirpath, n))

    print("项目 %s · 待发布 %d 个文件" % (PID, len(files)))
    if dry:
        for f in files:
            print("   ", os.path.relpath(f, WS))
        return 0

    remote = DP.remote_index(PID)
    ok = fail = skip = 0
    out = []
    for f in files:
        rel_dir = os.path.basename(os.path.dirname(f))
        if rel_dir == '换脸系统':
            rel_dir = '00-项目控制'
        base = os.path.basename(f)
        r = DP.publish(PID, f, category=CATEGORY.get(rel_dir, "doc"),
                       stage_no=-1, name=NAME.get(base, base), remote=remote)
        state = "跳过" if r.get("skipped") else ("成功" if r.get("ok") else "失败")
        if r.get("skipped"):
            skip += 1
        elif r.get("ok"):
            ok += 1
        else:
            fail += 1
        did = r.get("document_id") or ""
        url = "%s/api/public/docs/%s/text" % (BASE, did) if did else ""
        print("  [%s] %-52s %s" % (state, base, url or r.get("error", "")))
        if did:
            out.append({"name": NAME.get(base, base), "file": base,
                        "document_id": did, "version": r.get("version"),
                        "text": url,
                        "raw": "%s/raw/%s" % (BASE, did),
                        "download": "%s/download/%s" % (BASE, did)})

    idx = os.path.join(HERE, "换脸资料索引.json")
    with open(idx, "w", encoding="utf-8") as fh:
        json.dump({"project_id": PID, "base": BASE, "documents": out}, fh,
                  ensure_ascii=False, indent=1)
    print("\n成功 %d · 跳过 %d · 失败 %d" % (ok, skip, fail))
    print("索引：%s" % idx)
    print("项目页：%s/p/faceswap" % BASE)
    print("资料索引：%s/api/public/projects/%s/docs" % (BASE, PID))
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
