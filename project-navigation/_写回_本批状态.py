# -*- coding: utf-8 -*-
"""把本批验收结果写回项目状态：下一步、阻塞、证据，然后同步上传。"""
import json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import 导航库 as NL

PID = "p-b0e5dcc0"

NEXT = ("第八批收尾验收完成：网页（/ui/a 9,144B、/ui/b 21,560B 均已 headless 渲染确认）"
        "与插件（42/42 数据链路 + 四项会话隔离）实测通过；修 3 个真实缺陷——"
        "① /api/public/projects/{slug} 404 兼容 ② 无 sid 回落到服务进程会话（会导致两对话显示同一项目）"
        "③ os.replace WinError 32 导致同步写入失败。端到端 23/23 通过，公网回读一致。"
        "下一步优先三件事：① 请主人重启 DSH 后点一次「📈 进度」验三页签（界面层唯一未验项）；"
        "② 做一次外部读取验证（新开 ChatGPT 粘 /api/public/projects，要求报 blockers/overall/revision）；"
        "③ 批准 D3（门牌库 tunnel token 明文打码）与 D2（9122 分类白名单 6→14 类）。")

BLOCKERS = [
    "V-09 外部 AI 读取链路无法在本机验证：已证公网 7 条路径全 200 且内容一致，"
    "但 ChatGPT 端出站策略本地模拟不了（需主人粘一次地址验证）",
    "V-10 插件三页签的视觉渲染未验：数据链路 42/42 通过，界面层需重启 DSH 后人工点一次「📈 进度」",
    "V-11 A 视图「展开」按钮的点击行为未验：DOM 中确认按钮存在（1 处），但本模型读不了图，未做点击后视觉判断",
    "D8 公开索引 index.json 只在服务启动时重建：删/标记删项目后清单不自动刷新（本轮手工修正过一次）",
    "D9 端到端脚本崩溃时不清理自建临时项目：15:51 那次留下 2 个 E2E 项目污染公开清单，已手工清理",
    "D1 项目↔服务端口映射缺失：知进度不知承载服务是否活着（需改 projects 响应结构）",
    "D2 9122 大堂 CAT_ORDER 白名单仅 6 类、实际 14 类，约 10 类项目被归入未分类（待批）",
    "D3 门牌库 45479.json / 64035.json 的 start 字段含 tunnel token 明文（绑回环不对外，待批打码）",
    "D4 9180 计划任务名写「(开机)」实为 LogonTrigger：开机停在锁屏时服务与公网全断（属开机策略，待批）",
]

PENDING = [
    "重启 DSH 后点一次「📈 进度」验三页签（界面层唯一未验项）",
    "做一次外部读取验证：新开 ChatGPT 粘 /api/public/projects，要求报 blockers=6 / overall=97.7 / revision=32",
    "是否批准 D3（门牌库 tunnel token 明文打码，不影响隧道运行）",
    "是否批准 D2（9122 分类白名单 6→14 类，需重启大堂约 3 秒）",
    "D1 / D4 / D8 / D9 是否排期",
]

EVID = {
    "batch9": {
        "result": "网页与插件实测通过；修 3 缺陷；外部读取未验证",
        "report_doc": "d9c467f948e144c7",
        "report_url": "https://nav.1319766413.lifestyle/api/public/docs/d9c467f948e144c7/text",
        "tests": "插件 42/42 · 端到端 23/23(+1 需人工) · 本机 18 路径全 200 · 公网 7 路径全 200",
        "rendered": "/ui/a 9144B · /ui/b 21560B（headless Chrome 渲染后 DOM）",
        "session_isolation": "无 sid/空 sid 报错不回退 · 未知 sid 给 4 候选择不自动选 · 真实 sid→p-b0e5dcc0",
        "unresolved": "V-09 外部 AI 读取 · V-10 三页签界面 · V-11 展开交互 · D1/D2/D3/D4/D8/D9",
        "time": "2026-10-25T16:21+08:00",
    }
}

r1 = NL.patch_status(PID, next_action=NEXT, blockers=BLOCKERS,
                     pending_decisions=PENDING, evidence_summary=EVID, actor="agent")
print("patch_status =", json.dumps(r1, ensure_ascii=False))

snap = NL.snapshot(PID, public_only=False)
print("revision =", snap.get("revision"), "overall =", snap.get("overall"))
print("blockers =", len(snap.get("blockers") or []))

