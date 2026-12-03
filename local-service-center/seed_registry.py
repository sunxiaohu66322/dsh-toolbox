"""首次运行播种：把本机已核实过的真实服务登记进去。

这里的每一条都来自 2026-10-21 的实际核查（计划任务名 / 端口 / 健康检查地址全部实测过），
没有任何一条是猜的。未核实的服务不写死启动方式，宁可标「仅监控」。

用法：.venv\\Scripts\\python.exe seed_registry.py [--force]
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app import store  # noqa: E402

PY313 = r"F:\Users\Administrator\AppData\Local\Programs\Python\Python313\pythonw.exe"

SEED = [
    {
        "name": "拆书看板",
        "ip": "127.0.0.1", "port": 9100,
        "health_url": "http://127.0.0.1:9100/",
        "web_url": "http://127.0.0.1:9100/",
        "kind": "scheduled_task",
        "start_mode": "scheduled_task", "task_name": "拆书看板服务",
        "stop_mode": "scheduled_task",
        "log_path": "",
        "notes": "由计划任务「拆书看板服务」拉起；另有守护任务「拆书看板守护」可能自动补起，"
                 "停止后若自动恢复，先到任务计划里禁用守护任务。",
    },
    {
        "name": "知识库总控台",
        "ip": "127.0.0.1", "port": 9150,
        "health_url": "http://127.0.0.1:9150/api/views",
        "web_url": "http://127.0.0.1:9150/",
        "kind": "scheduled_task",
        "start_mode": "scheduled_task", "task_name": "知识库总控台",
        "stop_mode": "scheduled_task",
        "notes": "由计划任务「知识库总控台」拉起（服务.py）。健康检查用 /api/views，"
                 "能同时验证网页和数据层。",
    },
    {
        "name": "任务图谱",
        "ip": "127.0.0.1", "port": 9134,
        "health_url": "http://127.0.0.1:9134/",
        "web_url": "http://127.0.0.1:9134/",
        "kind": "app_process",
        "start_mode": "none", "stop_mode": "none",
        "notes": "没有找到对应的计划任务，本次登记为「仅监控」。"
                 "文档记载的启动方式（未实测）：在 任务图谱 目录下执行 "
                 f"\"{PY313}\" 图服务.py --dist .\\web\\dist",
    },
    {
        "name": "门牌登记处",
        "ip": "127.0.0.1", "port": 9121,
        "health_url": "http://127.0.0.1:9121/",
        "web_url": "http://127.0.0.1:9121/llms.txt",
        "kind": "scheduled_task",
        "start_mode": "scheduled_task", "task_name": "门牌登记处9121",
        "stop_mode": "scheduled_task",
        "notes": "端口门牌中央登记处。启动由计划任务「门牌登记处9121」负责。",
    },
    {
        "name": "项目门牌索引",
        "ip": "127.0.0.1", "port": 9122,
        "web_url": "http://127.0.0.1:9122/llms.txt",
        "kind": "app_process",
        "start_mode": "none", "stop_mode": "none",
        "notes": "全机门牌索引。实测它对 HTTP 请求响应很慢（1.5 秒会超时），"
                 "所以没有配健康检查地址，只按端口判断。启动来源未核实，登记为仅监控。",
    },
    {
        "name": "换脸服务",
        "ip": "127.0.0.1", "port": 8189,
        "health_url": "http://127.0.0.1:8189/",
        "web_url": "http://127.0.0.1:8189/",
        "kind": "scheduled_task",
        "start_mode": "scheduled_task", "task_name": "换脸服务 (8189)",
        "stop_mode": "scheduled_task",
        "notes": "由计划任务「换脸服务 (8189)」拉起；另有守护任务「换脸服务守护 (8189)」。"
                 "重启前注意：它和 ComfyUI 共用显卡。",
    },
    {
        "name": "人物资产面板",
        "ip": "127.0.0.1", "port": 9188,
        "health_url": "http://127.0.0.1:9188/",
        "web_url": "http://127.0.0.1:9188/",
        "kind": "app_process",
        "start_mode": "none", "stop_mode": "none",
        "notes": "进程由一段内联 python 脚本启动（命令行已读到但含多行代码，不适合存成启动参数），"
                 "因此登记为仅监控。脚本位于 J:\\AI\\scripts\\人物资产面板.py，端口 9188。",
    },
    {
        "name": "本地检测台",
        "ip": "127.0.0.1", "port": 9136,
        "health_url": "http://127.0.0.1:9136/",
        "web_url": "http://127.0.0.1:9136/",
        "kind": "app_process",
        "start_mode": "none", "stop_mode": "none",
        "notes": "实读到的启动命令：\"F:\\pyenvs\\douyin\\Scripts\\python.exe\" "
                 "\"J:\\aixitong\\小猪\\4.0.5本地化\\本地检测台.py\" --port 9136。"
                 "属于小猪（抖音鉴图）项目，为避免误动该项目，这里只登记为仅监控。",
    },
]


def main() -> int:
    force = "--force" in sys.argv
    existing = store.load_registry()
    if existing and not force:
        print(f"已有 {len(existing)} 条登记，跳过播种（要覆盖请加 --force）")
        return 0
    for rec in SEED:
        out = store.upsert(rec)
        print(f"登记：{out['name']:12s} {out['ip']}:{out['port']:<6} "
              f"启动={out['start_mode']:14s} 停止={out['stop_mode']}")
    print(f"完成，共 {len(store.load_registry())} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
