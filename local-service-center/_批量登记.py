# -*- coding: utf-8 -*-
"""批量登记全机端口进「本地服务控制中心」。

三层策略：
  L1 可控  —— 已知启动方式（计划任务 / 完整命令行）→ 能真正启停
  L2 仅监控 —— 厂商软件、DSH 自身、启动方式不明的用户进程 → 列表可见但禁止启停
  L3 跳过  —— 系统进程（svchost / System / lsass …），本来就在「系统端口」折叠区

用法：
    python _批量登记.py            # 干跑，只打印将要做的事
    python _批量登记.py --apply    # 真正写入 services.json
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

import psutil  # noqa: E402

from app import scanner, store  # noqa: E402

APPLY = "--apply" in sys.argv

# ---------------------------------------------------------------- L1 可控：计划任务
# port -> (名称, 计划任务名, 期望常驻, 是否 Web 健康检查, 备注)
TASK_MAP: dict[int, tuple[str, str, bool, bool, str]] = {
    9100: ("拆书车间看板", "拆书看板服务", True, True,
           "计划任务拉起。另有「拆书看板守护」可能自动补起，停止后若被拉起，先到任务计划禁用守护。"),
    9121: ("门牌登记处", "门牌登记处9121", True, True, "计划任务拉起（wscript 无窗封装）。"),
    9122: ("大堂指路牌", "大堂指路牌", True, True, "计划任务拉起，CWD=项目门牌\\大堂。"),
    9123: ("抖音知识库 · 采集工位", "抖音工位服务 (9123)", True, True,
           "计划任务拉起，pythonw 无窗。含博主批量采集（走 Tabbit CDP 9222）。"),
    9134: ("任务图谱画布", "Task Graph 服务 (9134)", True, True,
           "计划任务拉起。另有「Task Graph 观察者 (9134)」每 30 分钟扫会话挖任务。"),
    9150: ("知识库总控台", "知识库总控台", True, True,
           "计划任务拉起。另有「知识库巡检」每 30 分钟自愈，长时间停止需先禁用巡检任务。"),
    9188: ("人物数字资产采集台", "人物资产面板 (9188-9189)", True, True,
           "计划任务拉起，同一进程同时监听 9189。"),
    9189: ("人物数字资产库 · 换脸台", "人物资产面板 (9188-9189)", True, True,
           "与 9188 同一进程、同一计划任务，同时监听两个口。启停 9188 会一起生效。"),
    8189: ("换脸服务", "换脸服务 (8189)", True, True,
           "计划任务拉起（wscript 无窗封装），守护任务「换脸服务守护 (8189)」。"),
    8188: ("ComfyUI 换脸后端", "ComfyUI 服务 (8188)", False, True,
           "计划任务拉起。按需启动：平时不跑是正常状态，出图时由换脸服务自行拉起。"),
    8791: ("ollama 管理面板（本机）", "Ollama Manager Monitor", True, True,
           "计划任务拉起（monitor_8791.py）。"),
    18866: ("本地授权服务（朱雀解析工具箱）", "朱雀本地授权服务", True, False,
            "计划任务拉起，脚本 C:\\网店工具\\朱雀解析工具箱V1.0.1\\本地授权\\本地授权服务.py。"),
    8799: ("写作工作台", "WritingWorkbench", False, True,
           "计划任务拉起（静默启动.vbs）。按需启动，平时不跑不算故障。"),
    9310: ("客服自动应答", "客服自动应答服务", False, True,
           "计划任务拉起，CWD=客服插件。按需启动，当前未监听。"),
    9120: ("工具链状态盘点", "ToolchainStatusServer", True, True,
           "计划任务拉起（开机+登录自启）。**当前未监听 = 真的掉线了。**"),
}

# ---------------------------------------------------------------- L1 可控：命令行
# port -> (名称, exe, args, cwd, 期望常驻, 备注)
CMD_MAP: dict[int, tuple[str, str, str, str, bool, str]] = {
    8765: (
        "Laya Router · 模型路由判定",
        r"I:\DSHHome\profiles\desktop\router-laya\.venv-router\Scripts\pythonw.exe",
        r'I:\DSHHome\profiles\desktop\router-laya\service\laya_router.py --http --port 8765',
        r"I:\DSHHome\profiles\desktop\router-laya",
        True,
        "DSH 的 Laya 路由服务，命令行直接从运行进程读回。停止后自行启动走这条命令。",
    ),
}

# ---------------------------------------------------------------- L2 仅监控：明确禁止启停的
# port -> (名称, 备注, 期望常驻)
PROTECTED: dict[int, tuple[str, str, bool]] = {
    19387: ("DSH Web GUI", "**DSH 自身端口。停止 = 当前会话当场断开。仅监控，禁止启停。**", True),
    8326: ("DSH 桌面端 · Electron 辅助口 2", "**DSH 自身端口，禁止启停。**", True),
    9229: ("DSH 桌面端 · Electron 辅助口", "**DSH 自身端口，禁止启停。**", True),
    9230: ("DSH 桌面端 · Node Inspector", "**DSH 调试端口，禁止启停。**", True),
    19222: ("DSH 桌面端 · 远程调试口", "**DSH 调试端口，禁止启停。**", True),
    60819: ("DeepSeek Harness（node）", "**DSH 相关进程，禁止启停。**", True),
    9222: ("浏览器远程调试口（CDP）· Tabbit", "**Tabbit 浏览器调试口。停止 = 浏览器关掉，所有登录态页签一起没了。禁止启停。**", True),
    11434: ("Ollama", "模型后端。由 Ollama 自己的服务管理，不从这里启停。", True),
    21: ("FileZilla Server（FTP 主口）", "第三方软件，不从这里启停。", True),
    14147: ("FileZilla Server（管理口）", "第三方软件，不从这里启停。", True),
    22: ("SSH 远程登录服务", "Windows OpenSSH 服务（sshd.exe）。停了会失去远程登录能力。", True),
    5037: ("ADB 安卓调试桥", "手机助手组件，不从这里启停。", True),
    7890: ("Clash Party · 主代理口", "代理内核 mihomo.exe。停了全机断网，禁止启停。", True),
    7891: ("Clash Party · 代理口 2", "代理内核 mihomo.exe。禁止启停。", True),
    7892: ("Clash Party · 备用口 2", "代理内核 mihomo.exe。禁止启停。", True),
    14122: ("Sub Store · 订阅管理", "第三方软件，不从这里启停。", True),
    38324: ("Clash Party · 主界面口", "第三方软件，不从这里启停。", True),
    23443: ("Ditto 剪贴板", "桌面工具，不从这里启停。", True),
    14013: ("微信 · 本地服务口 1", "微信客户端，不从这里启停。", True),
    14016: ("微信 · 本地服务口 2", "微信客户端，不从这里启停。", True),
    3456: ("Trae CN", "编辑器，不从这里启停。", False),
    51000: ("Trae CN", "编辑器，不从这里启停。", False),
    53701: ("Trae CN", "编辑器，不从这里启停。", False),
    9197: ("vivo 手机助手服务", "厂商软件，不从这里启停。", True),
    9996: ("vivo 同步服务", "厂商软件，不从这里启停。", True),
    10000: ("YunDetectService（云检测）", "厂商软件，不从这里启停。", True),
    10549: ("向日葵（AweSun）", "远程控制软件，不从这里启停。", True),
    10550: ("向日葵（AweSun）", "远程控制软件，不从这里启停。", True),
    9977: ("视频转文字 STT", "语音转写服务，启动方式未确定，暂时仅监控。", True),
    8091: ("File Browser 本体", "文件浏览器，启动方式未确定，暂时仅监控。", True),
    8090: ("File Browser 免登录反代", "反代层，启动方式未确定，暂时仅监控。", True),
    2024: ("SunnyNet HTTPS 抓包代理", "葫芦娃抓包组件，不从这里启停。", True),
    6002: ("proxy-service.exe", "抓包/代理组件，不从这里启停。", True),
    43417: ("proxy-service.exe", "抓包/代理组件，不从这里启停。", True),
    60599: ("闪电说（shandianshuo）", "语音输入工具，不从这里启停。", True),
    60600: ("闪电说（shandianshuo）", "语音输入工具，不从这里启停。", True),
    61000: ("EDR 终端安全服务", "**安全软件，禁止启停。**", True),
    14019: ("微信 · 本地服务口 3", "微信客户端，不从这里启停。", True),
    14022: ("微信 · 本地服务口 4", "微信客户端，不从这里启停。", True),
    14023: ("微信 · 本地服务口 5", "微信客户端，不从这里启停。", True),
    10191: ("vivo 手机助手服务（辅口）", "厂商软件，不从这里启停。", True),
    8081: ("llama-server（Qwen3-VL-8B）", "模型后端。启动参数完整命令行读取受权限限制，暂仅监控。", True),
    9277: ("淘宝选品系统", "python app.py（CWD 未确定），暂仅监控。", True),
    8787: ("Zen Proxy", "代理/转发服务，启动方式未确定，暂仅监控。", True),
    9160: ("报税系统", "启动方式未确定（TaxReminder 系列任务为企业合规提醒，非此服务），暂仅监控。", True),
    9170: ("电子税务局（模拟）", "启动方式未确定，暂仅监控。", False),
    8899: ("通知中继", "启动方式未确定，暂仅监控。", True),
    18802: ("微上微采集助手", "node server.js（CWD 未确定），暂仅监控。", True),
    9136: ("小猪鉴图 · 本地检测台", "小猪鉴图 4.0.5 本地化改造的调试台。按需启动，平时不跑是正常状态。", False),
}


def want_health(port: int) -> str:
    return f"http://127.0.0.1:{port}/"


def stable_id(port: int) -> str:
    return "svc-" + hashlib.md5(f"port:{port}".encode()).hexdigest()[:8]


def main() -> int:
    registry = store.load_registry()
    by_port = {int(r["port"]): r for r in registry}

    # 当前真实监听
    listening: dict[int, str] = {}
    for c in psutil.net_connections(kind="tcp"):
        if c.status != psutil.CONN_LISTEN or not c.laddr:
            continue
        port = int(c.laddr.port)
        if port in listening:
            continue
        name = ""
        try:
            if c.pid:
                name = psutil.Process(c.pid).name()
        except Exception:
            pass
        listening[port] = name

    plan_new, plan_upd, plan_skip = [], [], []

    def put(port, *, name, kind, start_mode, stop_mode, expect, notes,
            task_name="", exe="", args="", cwd="", health=True, health_path="/"):
        # 仅监控的端口一律不报「已退出」故障：它们本来就不该由这里管
        if kind == "monitor_only":
            expect = False
        rec = by_port.get(port)
        data = {
            "name": name,
            "ip": "127.0.0.1",
            "port": port,
            "kind": kind,
            "start_mode": start_mode,
            "start_exe": exe,
            "start_args": args,
            "start_cwd": cwd,
            "task_name": task_name,
            "stop_mode": stop_mode,
            "stop_exe": exe,
            "stop_args": args,
            "stop_cwd": cwd,
            "health_url": (f"http://127.0.0.1:{port}{health_path}" if health else ""),
            "web_url": (f"http://127.0.0.1:{port}{health_path}" if health else ""),
            "interval": 30,
            "enabled": True,
            "auto_recover": False,
            "expect_running": expect,
            "notes": notes,
        }
        if rec:
            merged = dict(rec)
            merged.update(data)
            by_port[port] = merged
            plan_upd.append((port, name, start_mode))
        else:
            data["id"] = stable_id(port)
            by_port[port] = store._normalize(data) if hasattr(store, "_normalize") else data
            plan_new.append((port, name, start_mode, kind))

    # ---- L1 计划任务
    for port, (name, task, expect, health, notes) in TASK_MAP.items():
        put(port, name=name, kind="scheduled_task", start_mode="scheduled_task",
            stop_mode="scheduled_task", expect=expect, notes=notes,
            task_name=task, health=health)

    # ---- L1 命令行
    for port, (name, exe, args, cwd, expect, notes) in CMD_MAP.items():
        put(port, name=name, kind="dev_server", start_mode="command",
            stop_mode="pid", expect=expect, notes=notes,
            exe=exe, args=args, cwd=cwd, health=True, health_path=("/health" if port == 8765 else "/"))

    # ---- L2 仅监控（登记范围 = 现在在听的 + 明确保护的 + 映射表里已列但当前没听的）
    targets = set(PROTECTED) | set(listening)
    for port in sorted(targets):
        if port in TASK_MAP or port in CMD_MAP:
            continue
        proc = listening.get(port, "")
        if proc.lower() in scanner.SYSTEM_PROCESS_NAMES:
            plan_skip.append((port, f"{proc}（系统进程，折叠区显示）"))
            continue
        if port in PROTECTED:
            name, notes, expect = PROTECTED[port]
        else:
            name = f"{proc or '未知进程'} · 端口 {port}"
            notes = (f"自动登记的端口，占用进程 {proc or '未知'}。"
                     f"启动方式尚未确定，暂仅监控（看得见、不能启停）。确认后可补启动命令。")
            expect = False
        put(port, name=name, kind="monitor_only", start_mode="none",
            stop_mode="none", expect=expect, notes=notes, health=False)

    # ---- L3 系统进程端口：不动
    for port, proc in sorted(listening.items()):
        if proc.lower() in scanner.SYSTEM_PROCESS_NAMES:
            plan_skip.append((port, f"{proc}（系统进程，折叠区显示）"))

    records = sorted(by_port.values(), key=lambda r: int(r["port"]))

    print(f"监听端口 {len(listening)} 个")
    print(f"新增登记 {len(plan_new)} 条：")
    for p, n, m, k in plan_new:
        print(f"  + {p:<6} {n}  [{m}/{k}]")
    print(f"\n更新登记 {len(plan_upd)} 条：")
    for p, n, m in plan_upd:
        print(f"  ~ {p:<6} {n}  start_mode={m}")
    print(f"\n跳过（系统进程）{len(plan_skip)} 条：")
    for p, why in plan_skip:
        print(f"  - {p:<6} {why}")
    print(f"\n最终清单 {len(records)} 条")

    if not APPLY:
        print("\n[干跑] 未写入。加 --apply 才落盘。")
        return 0

    store.save_registry(records)
    print(f"\n已写入 {store.paths.REGISTRY_FILE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


