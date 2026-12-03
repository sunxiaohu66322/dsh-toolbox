"""修正两条门牌：9222（写错了归属）与 9123（自动草稿 → 人工整理）。

9222 原写法把归属写成「DSH 内置浏览器 CDP」，但实测占用进程是 Tabbit.exe；
9123 原来是扫描器立的草稿，标注「待润色」，现按实测信息整理成人话说明。
改前逐个备份到同目录 *.bak-doorplate-<时间戳>。
"""
from __future__ import annotations

import json
import pathlib
import shutil
from datetime import datetime

PK = pathlib.Path(r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\项目门牌\门牌库")
TS = datetime.now().strftime("%Y%m%d-%H%M%S")

NEW = {
    9222: {
        "schema": "dsh-doorplate/1",
        "port": 9222,
        "name": "浏览器远程调试口（CDP）· 当前由 Tabbit 占用",
        "category": "AI 前端",
        "purpose": (
            "Chromium 内核浏览器的 DevTools 调试端口。程序或 AI 通过它直接控制浏览器："
            "打开页面、读取网页内容、点击填表、抓网络接口、截图。它不是网页服务——"
            "用普通浏览器打开只会看到一行调试目标列表。实测当前占用进程是 Tabbit.exe；"
            "DSH 侧的浏览器自动化也走这条路。"
        ),
        "project_path": "",
        "entry": "（浏览器自带，不是本项目代码）",
        "tech": "CDP over HTTP / WebSocket",
        "start": "浏览器带 --remote-debugging-port=9222 启动；Tabbit 常驻开启",
        "data_dirs": [],
        "endpoints": ["GET /json 调试目标列表", "WebSocket /devtools/page/<id> 控制通道"],
        "key_files": [],
        "related_ports": [[19387, "DSH Web GUI"]],
        "gotchas": [
            "调试口等于浏览器的最高控制权，不要暴露到局域网",
            "登录态属于浏览器 profile，采集时直接复用，不必重新登录",
            "同一端口只能被一个浏览器实例占用，换浏览器会抢不到",
        ],
        "confidence": "curated",
        "status": "active",
        "updated": "",
    },
    9123: {
        "schema": "dsh-doorplate/1",
        "port": 9123,
        "name": "抖音知识库 · 采集工位",
        "category": "生意/电商",
        "purpose": (
            "抖音收藏与视频采集的独立工位服务（从 9100 拆出来的独立端口）。"
            "提供抖音面板：收藏夹采集、博主主页批量抓最近 N 条、快速处理（下载视频 + 出字幕）、"
            "以及一条融合检索（向量 + 关键词）供 AI 查已入知识库的收藏。"
            "旧地址 9100 的 /douyin 会 302 跳到这里。"
        ),
        "project_path": r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间",
        "entry": "抖音工位服务.py",
        "tech": "Python ThreadingHTTPServer + CDP 驱动浏览器",
        "start": "\"F:\\pyenvs\\douyin\\Scripts\\pythonw.exe\" \"重建车间\\抖音工位服务.py\"",
        "data_dirs": [r"J:\抖音视频"],
        "endpoints": [
            "/douyin 采集面板",
            "/api/douyin/kb/search 融合检索（已入知识库的收藏）",
        ],
        "key_files": ["抖音工位服务.py", "博主批量.py", "抖音面板.html", "快速处理.py"],
        "related_ports": [[9100, "拆书看板（旧入口 302 跳转到此）"], [9222, "浏览器调试口（采集用）"]],
        "gotchas": [
            "采集走 CDP 驱动浏览器，直接复用浏览器登录态，不用重新登录",
            "除上面两个端点，其余接口未逐一复验；用之前先探一次",
            "它只管抖音，小说/拆书那套在 9100",
        ],
        "confidence": "curated",
        "status": "active",
        "updated": "",
    },
}

for port, data in NEW.items():
    f = PK / f"{port}.json"
    data["updated"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    bak = ""
    if f.is_file():
        b = f.with_name(f"{port}.json.bak-doorplate-{TS}")
        shutil.copy2(f, b)
        bak = b.name
    f.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[OK] {port} 已写入 {f.name}  备份={bak or '(原来没有)'}")
