# -*- coding: utf-8 -*-
import sys, json
sys.path.insert(0, r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\项目导航")
sys.stdout.reconfigure(encoding="utf-8")
import 导航库

blk = ("D1【严重】1680 导航服务与 cloudflared 重启后不自启：计划任务「DSH项目导航 (开机)」"
       "LastRun=1999/11/30（从未运行）、LastTaskResult=267011、触发器为登录而非开机，"
       "导致每次重启必须人工 Start-ScheduledTask 才能恢复公网。"
       "| D2 无 sid 的 /api/nav/session 行为取决于 9180 启动环境（_sess(None) 仍回退环境变量）。"
       "| D3 19 个项目中约 13 个为验收/E2E 测试残留。"
       "| D4 /api/public/projects/{id} 顶层 freshness 恒为 null。"
       "| D5 taskcenter-client.js 未绑定时有 || list[0] 兜底，会静默选第一个项目。")
r = 导航库.patch_status("p-b0e5dcc0", blockers=blk, actor="dsh")
print("[patch_status]", json.dumps(r, ensure_ascii=False)[:400])
