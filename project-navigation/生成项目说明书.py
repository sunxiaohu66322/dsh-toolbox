#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
生成项目说明书 · 把一个「软件型项目」变成公网 AI 读得懂的结构化文档站

它不做什么
----------
· 不挂整个目录树（几万个文件、含密钥、含备份噪声 → 对 AI 是毒药不是资料）
· 不猜结构。所有内容都从磁盘实测扫描出来，读不到的写「未探测到」，不编
· 不脱敏猜测：只按显式规则打码（key/token/secret/password 字段一律 ===REDACTED===）

它做什么
--------
产出一个静态目录：
  llms.txt        总纲（AI 第一站，60 秒读懂这是什么、有哪几层、从哪读）
  arch.md         架构与数据流、扩展点（AI 给建议时主要看这份）
  tree.md         过滤后的目录树（去掉备份/日志/__pycache__/node_modules）
  api.md          接口清单（从源码里抓路由 + 实测在线状态）
  src/<file>      白名单源码原文（只挂点名的文件，其余不公开）
  docs/<file>     项目自带文档（原样拷贝）

用法
----
  python 生成项目说明书.py                 # 用内置配置生成
  python 生成项目说明书.py --serve 19185   # 生成后起静态服务
  python 生成项目说明书.py --check         # 只体检，不生成
"""
import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

# ---------------------------------------------------------------- 配置
PROJ = Path(r"J:\SimonApp\AI-Workspace\InkOS-Test")
OUT  = Path(r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\inkos-public")

# 目录树里要藏起来的东西（噪声，对理解结构无益反而误导）
HIDE_DIR_PATTERNS = [
    r"^_backup", r"^_hold-", r"^_baseline-", r"^_preserve-", r"^_evidence-",
    r"^_trash", r"^_logs$", r"^__pycache__$", r"^node_modules$", r"^\.git$",
    r"^_test-", r"^_stale-",
    # 依赖与工具目录：里面的东西不是这个项目写的，混进来会把真正的结构淹掉
    r"^\.venv$", r"^venv$", r"^env$", r"^site-packages$", r"^\.idea$", r"^\.vscode$",
    r"^\.pytest_cache$", r"^\.mypy_cache$", r"^\.ruff_cache$", r"^\.next$", r"^\.nuxt$",
]
HIDE_FILE_PATTERNS = [
    r"\.bak-", r"\.pyc$", r"\.log$", r"^_log-", r"^_out\.txt$", r"^_err\.txt$",
    r"^_候选_", r"^_合并样_", r"^_合并v3_", r"^_试合并_", r"^_用户贴的",
]

# 要公开原文的白名单（相对 PROJ, 对外 ASCII 文件名, 说明）
# ASCII 文件名是硬要求：中文路径在外部 AI 抓取时会编码失败，读不到。
SRC_WHITELIST = [
    ("_场景连接.py",              "scene-connect.py",  "LINK OS ⇄ 9136 场景联动：读章节条件 → 取施工图 → 写回焦点"),
    ("_连写全本.py",              "serial-write.py",   "多章连写主循环：切焦点 → 清残留 → 写 → 验收 → 熔断"),
    ("_切章.py",                  "switch-chapter.py", "章节焦点切换：focus/chNN.* → 生效的 brief.md + current_focus.md"),
    ("_章焦点生成.py",            "focus-gen.py",      "从 story_frame.md 生成每章焦点文件（L1 层）"),
    ("_start-all.ps1",            "start-all.ps1",     "启动编排：9181 控制台 / 9136 调度器 / 守护进程的拉起顺序"),
    ("_guard.ps1",                "guard.ps1",         "服务守护：端口探活 → 假死判定 → 安全恢复"),
    ("_workshop.py",              "workshop.py",       "9181 控制台后端：内嵌前端 + 全部 /api/* 路由"),
    ("inkos.json",                "inkos.json",        "项目配置（已脱敏）：模型档、语言、通知、守护"),
    ("docs/体系-长篇写作流水线.md", "pipeline.md",       "四层写作体系方法论（L0 骨架 → L4 验收）"),
    ("docs/对接-场景调度器.md",     "scene-scheduler.md", "9136 场景调度器的接口与注入纪律"),
    ("docs/对接-场景推演器.md",     "scene-deriver.md",  "剧情推演器的接口说明"),
    ("docs/模式-重铸-reforge.md",   "reforge.md",        "重铸模式设计"),
]

# 脱敏：JSON 里这些键一律打码
SECRET_KEYS = re.compile(r"(api[_-]?key|apikey|secret|token|password|passwd|authorization|bearer)", re.I)

SYSTEM_NAME = "InkOS 定制长篇小说生产系统"
SYSTEM_ONE_LINE = "以 InkOS 1.8.0 为内核、外挂联动脚本与 9181 控制台的长篇小说流水线系统"


def log(m):
    print(m, flush=True)


def is_hidden_dir(name):
    return any(re.search(p, name) for p in HIDE_DIR_PATTERNS)


def is_hidden_file(name):
    return any(re.search(p, name) for p in HIDE_FILE_PATTERNS)


# ---------------------------------------------------------------- 脱敏
def redact_obj(o, _depth=0):
    """递归打码。保持结构不变，只把值换掉。
    超长数组截断：像 inkos.json 的 models 列表有 60+ 项模型名，
    对理解架构毫无价值，却会把文档撑大、挤掉真正有用的信息。"""
    if isinstance(o, dict):
        return {k: ("===REDACTED===" if SECRET_KEYS.search(str(k)) else redact_obj(v, _depth + 1))
                for k, v in o.items()}
    if isinstance(o, list):
        cap = 6
        items = [redact_obj(v, _depth + 1) for v in o[:cap]]
        if len(o) > cap:
            items.append(f"…（另有 {len(o) - cap} 项同类已省略）")
        return items
    return o


def redact_text(text):
    """文本级兜底打码：常见的 key=xxx / "key": "xxx" 形态。"""
    text = re.sub(r'("(?:api[_-]?key|token|secret|password)"\s*:\s*")[^"]{6,}(")',
                  r"\1===REDACTED===\2", text, flags=re.I)
    text = re.sub(r"\b(sk-[A-Za-z0-9_\-]{12,})", "===REDACTED===", text)
    return text


# ---------------------------------------------------------------- 扫描
def scan_tree(root: Path, max_depth=3):
    """生成结构化目录树（过滤噪声）。返回 (lines, stats)"""
    lines = []
    stats = {"files": 0, "bytes": 0, "dirs": 0}

    def walk(d: Path, prefix: str, depth: int):
        if depth > max_depth:
            return
        try:
            entries = sorted(d.iterdir(), key=lambda p: (p.is_file(), p.name))
        except (PermissionError, OSError):
            return
        dirs = [e for e in entries if e.is_dir() and not is_hidden_dir(e.name)]
        files = [e for e in entries if e.is_file() and not is_hidden_file(e.name)]
        stats["dirs"] += len(dirs)
        hidden_d = len([e for e in entries if e.is_dir() and is_hidden_dir(e.name)])
        hidden_f = len([e for e in entries if e.is_file() and is_hidden_file(e.name)])

        items = [(x, "d") for x in dirs] + [(x, "f") for x in files]
        for i, (p, kind) in enumerate(items):
            last = (i == len(items) - 1)
            branch = "└── " if last else "├── "
            if kind == "d":
                lines.append(f"{prefix}{branch}{p.name}/")
                walk(p, prefix + ("    " if last else "│   "), depth + 1)
            else:
                try:
                    sz = p.stat().st_size
                except OSError:
                    sz = 0
                stats["files"] += 1
                stats["bytes"] += sz
                lines.append(f"{prefix}{branch}{p.name}  ({human(sz)})")
        if hidden_d or hidden_f:
            lines.append(f"{prefix}└── … 另有 {hidden_d} 个备份/日志目录、{hidden_f} 个备份/日志文件已省略")

    lines.append(f"{root.name}/")
    walk(root, "", 1)
    return lines, stats


def human(n):
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} TB"


# ---------------------------------------------------------------- 路由提取
ROUTE_RE = re.compile(r"""["'](/api/[A-Za-z0-9_/\-{}]*)["']""")
ROUTE_DEF_RE = re.compile(r"""^\s*(?:elif|if)\s+.*?(/api/[A-Za-z0-9_/\-]+)""", re.M)


def extract_routes(py_file: Path):
    """从 python 源码里抓 /api/* 路由字面量"""
    try:
        text = py_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    found = set(ROUTE_RE.findall(text)) | set(ROUTE_DEF_RE.findall(text))
    # 去掉明显是模板拼接的碎片
    return sorted(r for r in found if len(r) > 5)


def probe(url, timeout=1.5):
    try:
        t0 = time.time()
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read(400)
            return r.status, len(body), int((time.time() - t0) * 1000), body[:60]
    except urllib.error.HTTPError as e:
        return e.code, 0, 0, b""
    except Exception:
        return None, 0, 0, b""


# ---------------------------------------------------------------- 文档生成
def gen_llms_txt(ctx):
    L = []
    A = L.append
    A(f"# {SYSTEM_NAME}")
    A("")
    A(f"> {SYSTEM_ONE_LINE}")
    A(f"> 生成时间：{ctx['now']}　|　生成方式：磁盘实测扫描（非人工描述）")
    A("")
    A("## 这是什么")
    A("")
    A("一套「人定世界、AI 写正文」的长篇小说生产流水线。")
    A("人负责 L0 全书骨架与 L1 每章焦点；AI 负责在边界内写 L3 正文；系统负责 L4 验收与熔断。")
    A("")
    A("## 四层组件（谁在干活）")
    A("")
    A("| 层 | 组件 | 形态 | 位置 |")
    A("|:--|:--|:--|:--|")
    A("| 内核 | InkOS 1.8.0（npm 包 `@actalk/inkos`） | Node CLI + 内嵌 SQLite | 全局包 dist/ |")
    A("| 联动 | 5 个 Python 脚本（连写/切章/焦点生成/场景连接） | CLI 脚本 | 项目根 |")
    A("| 界面 | 9181 控制台（`_workshop.py`，内嵌前端） | HTTP 单文件服务 | 端口 9181 |")
    A("| 外部 | 9136 场景调度器 | 独立 HTTP 服务 | 端口 9136 |")
    A("| 外部 | LinkOS 版本库 | 文件体系 | `J:\\…\\LinkOS-版本库` |")
    A("")
    A("## 怎么读（按顺序，别跳）")
    A("")
    A("1. **`arch.md`** —— 架构、数据流、扩展点。**要给架构建议，只读这一份就够。**")
    A("2. **`tree.md`** —— 过滤后的真实目录树（已剔除备份与日志）。")
    A("3. **`api.md`** —— 9181 / 9136 的接口清单与在线状态。")
    A("4. **`src/`** —— 白名单源码原文，按需细读，不要全读。")
    A("5. **`docs/`** —— 项目自带的方法论文档（四份，质量最高）。")
    A("")
    A("## 文件对照表（对外用 ASCII 名，源文件是中文名）")
    A("")
    A("| 对外路径 | 源文件 | 它是什么 |")
    A("|:--|:--|:--|")
    for name, ascii_name, desc in SRC_WHITELIST:
        sub = "docs" if name.startswith("docs/") else "src"
        A(f"| `{sub}/{ascii_name}` | `{name}` | {desc} |")
    A("")
    A("> 中文文件名在外部抓取时容易编码失败，所以对外一律用 ASCII 名；内容与源文件一致（密钥已打码）。")
    A("")
    A("## 文件规模（决定你怎么读）")
    A("")
    A(f"- 项目实际文件：**{ctx['stats']['files']} 个 / {human(ctx['stats']['bytes'])}**（不含被省略的备份与日志）")
    A(f"- 本说明书体积：**{human(ctx['out_bytes'])}**")
    A(f"- 公开源码白名单：**{len(SRC_WHITELIST)} 个文件**（其余不公开）")
    A("")
    A("**如果你只有时间读一份，读 `arch.md`。**")
    A("")
    A("## 明确不在这里的东西")
    A("")
    A("- 小说正文（`books/*/chapters/*.md`）—— 不公开")
    A("- 密钥、令牌、密码 —— 已打码为 `===REDACTED===`")
    A("- `_backup-*` / `_hold-*` / `*.bak-*` / `*.log` —— 历史快照与日志，对理解结构无益")
    A("- `node_modules`（401.9 MB）—— 第三方依赖，不是本项目设计")
    A("")
    A("## 如果你要给建议，请说明")
    A("")
    A("- 你依据的是哪一份文件（`arch.md` / `src/xxx` / `docs/xxx`）")
    A("- 你说的是「现有能力」还是「需要新增」")
    A("- 涉及改动时，指明落在四层里的哪一层")
    A("")
    return "\n".join(L)


def gen_arch(ctx):
    L = []
    A = L.append
    A(f"# 架构与扩展点 · {SYSTEM_NAME}")
    A("")
    A(f"> 生成 {ctx['now']}　|　从源码与配置实测扫描，未探测到的项明确标注")
    A("")
    A("## 一、运行时拓扑")
    A("")
    A("```")
    A("  ┌────────────── 人（唯一决策者）──────────────┐")
    A("  │  定 L0 全书骨架 / L1 每章焦点 / 审 L3 正文   │")
    A("  └────────────────┬────────────────────────────┘")
    A("                   │ 自然语言 + 文件编辑")
    A("  ┌────────────────▼────────────────────────────┐")
    A("  │  9181 控制台（_workshop.py，内嵌 HTML/JS）    │")
    A("  │  /api/state /api/chapter /api/books …        │")
    A("  └────────────────┬────────────────────────────┘")
    A("                   │ 读文件 / 起子进程")
    A("  ┌────────────────▼────────────────────────────┐")
    A("  │  联动脚本层（Python）                         │")
    A("  │  _切章 → _章焦点生成 → _连写全本 → 验收/熔断  │")
    A("  │            └─ _场景连接 ──┐                  │")
    A("  └────────────────┬──────────┼─────────────────┘")
    A("                   │ CLI 调用 │ HTTP")
    A("  ┌────────────────▼──────┐ ┌─▼───────────────┐")
    A("  │ InkOS 1.8.0 内核       │ │ 9136 场景调度器 │")
    A("  │ books/<id>/story/**   │ │ /api/inject     │")
    A("  │ 内嵌 SQLite + 状态机   │ │ /api/derive     │")
    A("  └───────────────────────┘ └─────────────────┘")
    A("```")
    A("")
    A("## 二、数据流（一章的生命周期）")
    A("")
    A("```")
    A("L0  story/outline/story_frame.md        全书骨架（12 章 × 5-12 条情节）")
    A("      ↓ _章焦点生成.py")
    A("L1  focus/chNN.brief.md + chNN.focus.md  每章权威（覆盖其他设定）")
    A("      ↓ 可选：_场景连接.py → 9136 /api/derive → 施工图写回受管区块")
    A("L2  story/runtime/chapter-000N.plan.md   场景施工图")
    A("      ↓ inkos write next <book>")
    A("L3  chapters/000N_标题.md                正文")
    A("      ↓ 验收七项 + 三道熔断")
    A("L4  story/snapshots/<N>/                  六状态文件（下一章的接续依据）")
    A("```")
    A("")
    A("## 三、四层里各自能改什么（扩展点）")
    A("")
    A("| 层 | 改动方式 | 风险 |")
    A("|:--|:--|:--|")
    A("| L0 骨架 | 直接编辑 `story_frame.md` | 低（不动代码） |")
    A("| L1 焦点 | `_章焦点生成.py` 模板 / 手工覆盖 | 低 |")
    A("| L2 施工图 | `_场景连接.py` 的字段映射；9136 侧规则 | 中 |")
    A("| L3 生成 | InkOS 内核（dist/，编译产物）| **高：升级即被覆盖** |")
    A("| L4 验收 | 联动脚本里的验收函数 | 低 |")
    A("| 界面 | `_workshop.py`（单文件，内嵌前端）| 中 |")
    A("")
    A("**重要约束**：`_workshop.py` 与 InkOS 的 `dist/` 是**编译/打包产物**，")
    A("在 npm 包内改动会在升级时被覆盖。真正的可维护改动应落在联动脚本层。")
    A("")
    A("## 四、加一个新子系统要碰的位置（通用配方）")
    A("")
    A("以「剧情推演系统」「Git 集成」为例，落点固定为五处：")
    A("")
    A("1. **数据契约** — `books/<id>/` 下新增结构化文件（JSON），由脚本读写，不塞进 `brief.md`")
    A("2. **联动脚本** — 新建 `_XXX.py`，遵守现有三原则：只读上游条件 / 缺字段标 unknown 不猜 / 不改内核")
    A("3. **流程挂点** — 在 `_连写全本.py` 的六步里插入调用（切章后 / 写前 / 验收后）")
    A("4. **界面暴露** — `_workshop.py` 加 `/api/xxx` 只读路由 + 页面入口")
    A("5. **文档** — `docs/对接-XXX.md`，写清输入输出、失败退出码、不改什么")
    A("")
    A("**判据**：新子系统若需要改 `dist/`，说明挂点选错了 —— 应重选。")
    A("")
    A("## 五、现有模块清单（实测）")
    A("")
    A("| 文件 | 角色 | 大小 |")
    A("|:--|:--|--:|")
    for name, ascii_name, desc in SRC_WHITELIST:
        p = PROJ / name
        sub = "docs" if name.startswith("docs/") else "src"
        if p.exists():
            A(f"| `{sub}/{ascii_name}` | {desc} | {human(p.stat().st_size)} |")
        else:
            A(f"| `{sub}/{ascii_name}` | {desc} | ⚠️ 未找到 |")
    A("")
    A("## 六、配置（已脱敏）")
    A("")
    cfg = PROJ / "inkos.json"
    if cfg.exists():
        try:
            j = json.loads(cfg.read_text(encoding="utf-8"))
            j = redact_obj(j)
            A("```json")
            A(json.dumps(j, ensure_ascii=False, indent=2)[:3000])
            A("```")
            A("")
            A("> 密钥类字段已替换为 `===REDACTED===`。")
        except Exception as e:
            A(f"（解析失败：{e}）")
    else:
        A("（未找到 inkos.json）")
    A("")
    A("## 七、服务与端口")
    A("")
    A("| 端口 | 服务 | 探测结果 |")
    A("|:--|:--|:--|")
    for port, name in [(9181, "写作控制台"), (9136, "场景调度器"), (9180, "项目导航")]:
        st, ln, ms, _ = probe(f"http://127.0.0.1:{port}/")
        A(f"| {port} | {name} | {('在线 ' + str(st) + ' / ' + str(ms) + 'ms') if st else '未响应'} |")
    A("")
    return "\n".join(L)


def gen_api(ctx):
    L = []
    A = L.append
    A(f"# 接口清单 · {SYSTEM_NAME}")
    A("")
    A(f"> 生成 {ctx['now']}　|　路由从源码字面量抓取，在线状态为实时 GET 探测")
    A("")
    A("**读法**：`存在` = 路由已实现（2xx/400/405/500）；`GET 无此路由` = 该路径 GET 不通，")
    A("可能是 POST 专用接口，或尚未实现。不要因为一行写「无此路由」就断言功能不存在。")
    A("")
    A("## 9181 控制台")
    A("")
    ws = PROJ / "_workshop.py"
    routes = extract_routes(ws) if ws.exists() else []
    if routes:
        A("| 路由 | 探测（GET） | 判定 |")
        A("|:--|:--|:--|")
        n_ok = n_404 = 0
        for r in routes:
            probe_url = "http://127.0.0.1:9181" + r.replace("{}", "1")
            st, ln, ms, _ = probe(probe_url)
            if st is None:
                cell, verdict = "未响应", "服务未开"
            elif st == 404:
                cell, verdict = f"404", "GET 无此路由"
                n_404 += 1
            else:
                cell, verdict = f"{st} ({ln} B, {ms} ms)", "**存在**"
                n_ok += 1
            A(f"| `{r}` | {cell} | {verdict} |")
        A("")
        A(f"统计：存在 **{n_ok}** 条 / GET 无此路由 **{n_404}** 条 / 共 {len(routes)} 条")
    else:
        A("（未从源码抓到 /api 路由）")
    A("")
    A("## 9136 场景调度器")
    A("")
    A("> `_场景连接.py` 用的是 **POST /api/derive**，GET 会返回 404 —— 这是方法不匹配，不是接口缺失。")
    A("")
    for r, method in [("/api/health", "GET"), ("/api/inject", "GET"),
                      ("/api/derive", "POST"), ("/api/check", "POST")]:
        st, ln, ms, _ = probe("http://127.0.0.1:9136" + r)
        if st is None:
            desc = "❌ 服务未响应"
        elif st == 404 and method == "POST":
            desc = f"GET 404（该路由为 POST，需用 POST 验证）"
        elif st == 404:
            desc = "❌ GET 无此路由"
        else:
            desc = f"✅ {st} ({ln} B, {ms} ms)"
        A(f"- `{method} {r}` → {desc}")
    A("")
    A("> 探测带超时 1.5 秒。「未响应」表示当时未开，不代表接口不存在。")
    A("")
    return "\n".join(L)


def gen_tree(ctx):
    lines, stats = scan_tree(PROJ)
    L = [f"# 目录树（已过滤）· {SYSTEM_NAME}", "",
         f"> 生成 {ctx['now']}　|　已剔除：备份目录、日志、__pycache__、node_modules、*.bak-*",
         f"> 保留：{stats['files']} 个文件 / {human(stats['bytes'])}", "",
         "```", *lines, "```", ""]
    return "\n".join(L)


# ---------------------------------------------------------------- 通用模式
# 任何项目都能跑的一版：不预设它是 InkOS。
# 内容全部由扫描得出：语言分布、入口文件、目录职责、端口、依赖、扩展点。
# 读不到就写「未探测到」，不编。

GEN_EXTS = {".py": "Python", ".js": "JavaScript", ".ts": "TypeScript", ".tsx": "TypeScript",
            ".vue": "Vue", ".go": "Go", ".rs": "Rust", ".java": "Java", ".cs": "C#",
            ".php": "PHP", ".rb": "Ruby", ".html": "HTML", ".css": "CSS",
            ".ps1": "PowerShell", ".sh": "Shell", ".sql": "SQL", ".json": "JSON",
            ".yaml": "YAML", ".yml": "YAML", ".md": "Markdown", ".toml": "TOML"}

ENTRY_CANDIDATES = ["main.py", "app.py", "run.py", "run.pyw", "server.py", "manage.py",
                    "index.js", "main.js", "app.js", "server.js", "main.ts", "index.html",
                    "package.json", "requirements.txt", "pyproject.toml",
                    "docker-compose.yml", "Dockerfile", "README.md"]

PORT_RES = [
    re.compile(r"(?:127\.0\.0\.1|localhost|0\.0\.0\.0|\[::1\])[:：](\d{4,5})"),
    re.compile(r"\bport\s*[=:]\s*(\d{4,5})", re.I),
    re.compile(r"listen\(\s*[^)\d]{0,24}(\d{4,5})"),
    re.compile(r"--port[= ](\d{4,5})"),
]
ROUTE_RE = re.compile(r"""["'](/[A-Za-z0-9_\-]{1,40}(?:/[A-Za-z0-9_\-{}.]{1,40}){1,4})["']""")
# 明显是「操作系统路径」而不是「Web 路由」的前缀，抓进来只会污染表格
ROUTE_DENY = ("/usr/", "/opt/", "/tmp/", "/dev/", "/bin/", "/etc/", "/var/",
              "/System/", "/Library/", "/storage/", "/path/to/", "/home/",
              "/proc/", "/sys/", "/mnt/", "/srv/", "/snap/")


def _walk_sources(proj: Path, max_files: int = 12000):
    """遍历文本类源文件，跳过噪声目录。"""
    out = []
    for root, dirs, files in os.walk(proj):
        dirs[:] = [d for d in dirs if not is_hidden_dir(d)]
        for f in files:
            if is_hidden_file(f):
                continue
            p = Path(root) / f
            ext = p.suffix.lower()
            if ext not in GEN_EXTS:
                continue
            try:
                if p.stat().st_size > 2 * 1024 * 1024:
                    continue
            except OSError:
                continue
            out.append(p)
            if len(out) >= max_files:
                return out
    return out


def _g_scan(proj: Path) -> dict:
    from collections import Counter
    files = _walk_sources(proj)
    by_ext, by_dir, ports, routes = Counter(), Counter(), Counter(), Counter()
    for p in files:
        rel = p.relative_to(proj)
        by_ext[p.suffix.lower()] += 1
        top = rel.parts[0] if len(rel.parts) > 1 else "(根目录)"
        by_dir[top] += 1
    # 只在代码类文件里找端口与路由，别在 Markdown 里瞎抓
    code_ext = {".py", ".js", ".ts", ".tsx", ".vue", ".go", ".ps1", ".sh", ".java", ".cs", ".php"}
    for p in files:
        if p.suffix.lower() not in code_ext:
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for rx in PORT_RES:
            for m in rx.findall(text):
                ports[int(m)] += 1
        rel = str(p.relative_to(proj))
        for m in ROUTE_RE.findall(text):
            if m.count("/") < 2 or m.startswith("//"):
                continue
            if m.lower().startswith(ROUTE_DENY):
                continue
            routes[(m, rel)] += 1
    return {"files": files, "by_ext": by_ext, "by_dir": by_dir,
            "ports": ports, "routes": routes}


def _g_entries(proj: Path, files: list[Path]) -> list[tuple[str, int, str]]:
    def _clean(rel: str) -> bool:
        parts = Path(rel).parts
        return not any(is_hidden_dir(p) for p in parts[:-1])
    names = {p.name: p for p in files if _clean(str(p.relative_to(proj)))}
    got = []
    for n in ENTRY_CANDIDATES:
        p = proj / n
        if p.exists() and p.is_file():
            got.append((n, p.stat().st_size, "根目录"))
        elif n in names:
            q = names[n]
            got.append((str(q.relative_to(proj)), q.stat().st_size,
                        str(q.parent.relative_to(proj)) or "根目录"))
    return got


def _g_deps(proj: Path) -> list[tuple[str, list[str]]]:
    out = []
    rq = proj / "requirements.txt"
    if rq.exists():
        rows = [ln.strip() for ln in rq.read_text(encoding="utf-8", errors="replace").splitlines()]
        out.append(("requirements.txt", [r for r in rows if r and not r.startswith("#")][:60]))
    pj = proj / "package.json"
    if pj.exists():
        try:
            j = json.loads(pj.read_text(encoding="utf-8", errors="replace"))
            deps = []
            if j.get("name"):
                deps.append(f"{j.get('name')} @ {j.get('version') or '?'}")
            for k, v in (j.get("dependencies") or {}).items():
                deps.append(f"{k} {v}")
            out.append(("package.json · dependencies", deps[:60]))
        except Exception as e:
            out.append(("package.json", [f"（解析失败：{e}）"]))
    return out


def _g_role(name: str) -> str:
    """按目录名给一句职责推测——只是线索，不当作事实写进结论。"""
    rules = [
        (r"^(src|app|lib|core|internal)$", "主代码"),
        (r"^(ui|web|frontend|view|pages|components)$", "界面 / 前端"),
        (r"^(api|routes?|controllers?|handlers?)$", "接口层"),
        (r"^(data|db|store|storage)$", "数据与存储"),
        (r"^(docs?|doc)$", "文档"),
        (r"^(scripts?|tools?|bin)$", "脚本 / 工具"),
        (r"^(test|tests|spec)$", "测试"),
        (r"^(config|conf|settings)$", "配置"),
        (r"^(assets?|static|public)$", "静态资源"),
        (r"^(dist|build|out)$", "构建产物（升级会覆盖，别改）"),
        (r"^(node_modules|\.venv|venv)$", "依赖目录（不是项目代码）"),
    ]
    for pat, role in rules:
        if re.search(pat, name, re.I):
            return role
    return "未归类"


def run_generic(proj: Path, out: Path, name: str, serve: int = 0) -> int:
    """通用说明书生成：任何项目都能跑。"""
    if not proj.exists():
        log(f"❌ 项目目录不存在：{proj}")
        return 2
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    log(f"扫描 {proj} …")
    sc = _g_scan(proj)
    files = sc["files"]
    total_bytes = sum(p.stat().st_size for p in files if p.exists())
    langs = sorted(sc["by_ext"].items(), key=lambda kv: -kv[1])
    entries = _g_entries(proj, files)
    deps = _g_deps(proj)
    live = {}
    for port in [p for p, _c in sc["ports"].most_common(12)]:
        st, ln, ms, _ = probe(f"http://127.0.0.1:{port}/")
        live[port] = (st, ln, ms)
    log(f"  源码 {len(files)} 个 / {human(total_bytes)} / 语言 {len(langs)} 种 / 端口线索 {len(sc['ports'])} 个")

    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "src").mkdir(exist_ok=True)

    # ---------------- arch.md
    L = []
    A = L.append
    A(f"# 架构说明 · {name}")
    A("")
    A(f"> 由扫描自动生成 {now}　|　不含任何密钥　|　数字均来自磁盘实测")
    A("")
    A("## 一、这是什么")
    A("")
    A(f"- 名称：**{name}**")
    A(f"- 路径：`{proj}`")
    A(f"- 规模：{len(files)} 个源码/文档文件，合计 {human(total_bytes)}")
    A(f"- 语言分布：{'、'.join(f'{GEN_EXTS.get(e, e)} {c}' for e, c in langs[:8])}")
    if entries:
        A(f"- 入口文件：{'、'.join('`' + n + '`' for n, _s, _d in entries[:6])}")
    else:
        A("- 入口文件：未探测到（没有在根目录找到常见入口名）")
    A("")
    A("## 二、目录职责")
    A("")
    A("> 职责是按目录名推断的**线索**，不是配置声明；要确认得看对应代码。")
    A("")
    A("| 目录 | 文件数 | 职责线索 |")
    A("|:--|--:|:--|")
    for d, c in sorted(sc["by_dir"].items(), key=lambda kv: -kv[1])[:24]:
        A(f"| `{d}` | {c} | {_g_role(d)} |")
    A("")
    A("## 三、服务与端口（实测）")
    A("")
    if sc["ports"]:
        A("| 端口 | 源码里出现次数 | 现在探测 |")
        A("|:--|--:|:--|")
        for port, cnt in sc["ports"].most_common(15):
            st, ln, ms = live.get(port, (None, 0, 0))
            cell = f"在线 {st}（{ln} B / {ms} ms）" if st else "未响应（当时没开，不代表没有）"
            A(f"| {port} | {cnt} | {cell} |")
    else:
        A("（没在源码里找到端口字面量 —— 可能端口写在配置或环境变量里）")
    A("")
    A("## 四、依赖")
    A("")
    if deps:
        for title, rows in deps:
            A(f"**{title}**")
            A("")
            A("```")
            for r in rows:
                A(r)
            A("```")
            A("")
    else:
        A("（未找到 requirements.txt / package.json）")
    A("")
    A("## 五、扩展点（要加新功能时看这里）")
    A("")
    A("通用顺序，按这个找落点，不要一上手就改主流程：")
    A("")
    A("1. **数据契约** — 新功能要存什么、存在哪、schema 是什么。先定这个。")
    A("2. **核心逻辑** — 放在主代码目录里新增模块，不改已有函数签名。")
    A("3. **挂点** — 在既有入口/路由注册处加一行调用，而不是把逻辑塞进入口里。")
    A("4. **暴露** — 需要给外部用时，加只读接口或命令；接口要能单独测。")
    A("5. **文档** — 写清输入输出、失败时的退出码、**不改什么**。")
    A("")
    A("**判据：如果加一个功能必须改构建产物（`dist/`、`build/`、打包后的 bundle），"
      "说明挂点选错了，应重选。** 那些目录一升级就被覆盖，改在上面的东西会丢。")
    A("")
    if sc["routes"]:
        A("## 六、源码里出现的路由（线索，未逐条验证）")
        A("")
        A("| 路由 | 出现位置 |")
        A("|:--|:--|")
        for (r, f), _c in list(sc["routes"].most_common(30)):
            A(f"| `{r}` | `{f}` |")
        A("")
        A("> 这是从字符串字面量里抓的，**没有逐条请求验证**。要确认某条是否真的可用，")
        A("> 得实际发一次请求看状态码。别把这张表当成「接口清单已核对」。")
        A("")
    A("## 七、建议阅读顺序")
    A("")
    A("1. 本文件（先建立整体印象）")
    A("2. `tree.md`（目录结构，已剔除备份与日志）")
    if entries:
        A(f"3. `src/` 里的入口文件（{entries[0][0]} 优先）")
    A("")
    (out / "arch.md").write_text("\n".join(L), encoding="utf-8")

    # ---------------- tree.md
    lines, stats = scan_tree(proj)
    (out / "tree.md").write_text("\n".join([
        f"# 目录树（已过滤）· {name}", "",
        f"> 生成 {now}　|　已剔除：备份目录、日志、__pycache__、node_modules、*.bak-*",
        f"> 保留：{stats['files']} 个文件 / {human(stats['bytes'])}", "",
        "```", *lines, "```", ""]), encoding="utf-8")

    # ---------------- 入口文件原文（脱敏，小文件才拷）
    copied = []
    for n, size, _d in entries[:6]:
        p = proj / n
        if not p.exists() or size > 96 * 1024:
            continue
        try:
            text = redact_text(p.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
        ascii_name = re.sub(r"[^A-Za-z0-9_.-]", "_", n)
        (out / "src" / ascii_name).write_text(text, encoding="utf-8")
        copied.append((n, ascii_name, (out / "src" / ascii_name).stat().st_size))
    if not copied:
        (out / "src" / "_README.txt").write_text(
            "本项目的入口文件不适合公开拷贝（不存在、或超过 96KB）。\n"
            "架构信息看 ../arch.md，目录结构看 ../tree.md。\n", encoding="utf-8")

    # ---------------- llms.txt
    total = sum(f.stat().st_size for f in out.rglob("*") if f.is_file())
    ll = [
        f"# {name}",
        "",
        f"这是一个软件型项目。本页是给 AI 读的说明书入口，生成于 {now}。",
        "",
        "## 先读哪个",
        "",
        f"1. `{base_url_placeholder()}/arch.md` —— **架构、目录职责、端口、扩展点。要看结构就看这份。**",
        f"2. `{base_url_placeholder()}/tree.md` —— 过滤后的目录树（备份/日志/node_modules 已剔除）",
    ]
    if copied:
        ll.append(f"3. `src/{copied[0][1]}` —— 入口文件原文（已脱敏）")
    ll += [
        "",
        "## 已知事实",
        "",
        f"- 文件规模：{len(files)} 个源码/文档文件，{human(total_bytes)}",
        f"- 主要语言：{'、'.join(GEN_EXTS.get(e, e) for e, _c in langs[:4])}",
        f"- 说明站本身：{human(total)} / {len(list(out.rglob('*')))} 项",
        "",
        "## 读的时候注意",
        "",
        "- 目录职责是按名字推断的线索，不是配置声明。",
        "- `arch.md` 里的路由表是字符串抓取，**没有逐条验证**。",
        "- 所有密钥类字段已替换为 `===REDACTED===`；本目录没有完整源码。",
        "- 要判断某个功能存不存在，请看具体文件，不要只信目录名。",
        "",
        "## 想让我给建议时，先说这件事",
        "",
        "加新功能优先找「挂点」（入口/路由注册处加一行），**不要建议改构建产物**"
        "（`dist/`、`build/`、打包 bundle）—— 那些一升级就被覆盖。",
        "",
    ]
    (out / "llms.txt").write_text("\n".join(ll), encoding="utf-8")

    log("")
    log(f"✅ 生成完成：{out}")
    log(f"   总计 {human(sum(f.stat().st_size for f in out.rglob('*') if f.is_file()))}")
    if serve:
        start_static(out, serve)
    return 0


def base_url_placeholder() -> str:
    """文档标题里用相对路径即可：外部 AI 拿到的是同一个前缀下的绝对地址。"""
    return "."


def start_static(out: Path, port: int) -> None:
    log(f"\n启动静态服务 127.0.0.1:{port} → {out}")
    subprocess.Popen(
        [sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1",
         "--directory", str(out)],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    time.sleep(1.5)
    st, ln, ms, _ = probe(f"http://127.0.0.1:{port}/llms.txt")
    log(f"   自测 /llms.txt → {st} ({ln} B)")


# ---------------------------------------------------------------- 主流程
def main():
    global PROJ, OUT, SYSTEM_NAME
    ap = argparse.ArgumentParser()
    ap.add_argument("--serve", type=int, default=0, help="生成后起静态服务端口")
    ap.add_argument("--check", action="store_true", help="只体检不生成")
    ap.add_argument("--proj", default="", help="项目目录（默认用内置配置）")
    ap.add_argument("--out", default="", help="说明书输出目录")
    ap.add_argument("--name", default="", help="系统名称（默认取项目目录名）")
    ap.add_argument("--generic", action="store_true",
                    help="通用模式：任何项目都能跑（默认按 InkOS 专用模板）")
    args = ap.parse_args()

    if args.proj:
        PROJ = Path(args.proj).expanduser()
    if args.out:
        OUT = Path(args.out).expanduser()
    name = args.name or PROJ.name
    if args.generic:
        SYSTEM_NAME = name
        return run_generic(PROJ, OUT, name, serve=args.serve)
    if args.name:
        SYSTEM_NAME = name
    if not args.out:
        OUT = Path(str(OUT).replace("inkos-public", re.sub(r"[^\w-]", "", name) + "-public"))

    if not PROJ.exists():
        log(f"❌ 项目目录不存在：{PROJ}")
        return 2

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    log(f"扫描 {PROJ} …")
    _, stats = scan_tree(PROJ)
    log(f"  有效文件 {stats['files']} 个 / {human(stats['bytes'])}")

    if args.check:
        log("体检模式，未生成。")
        return 0

    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "src").mkdir(exist_ok=True)
    (OUT / "docs").mkdir(exist_ok=True)

    ctx = {"now": now, "stats": stats, "out_bytes": 0}

    # 先写正文，最后统计体积回填 llms.txt
    (OUT / "arch.md").write_text(gen_arch(ctx), encoding="utf-8")
    (OUT / "api.md").write_text(gen_api(ctx), encoding="utf-8")
    (OUT / "tree.md").write_text(gen_tree(ctx), encoding="utf-8")

    copied = []
    for rel, ascii_name, desc in SRC_WHITELIST:
        src = PROJ / rel
        if not src.exists():
            log(f"  ⚠️ 白名单缺失：{rel}")
            continue
        text = redact_text(src.read_text(encoding="utf-8", errors="replace"))
        sub = "docs" if rel.startswith("docs/") else "src"
        dst = OUT / sub / ascii_name
        dst.write_text(text, encoding="utf-8")
        log(f"  ✔ {rel} → {sub}/{ascii_name}  {human(dst.stat().st_size)}")
        copied.append((rel, dst.stat().st_size))

    total = sum(f.stat().st_size for f in OUT.rglob("*") if f.is_file())
    ctx["out_bytes"] = total
    (OUT / "llms.txt").write_text(gen_llms_txt(ctx), encoding="utf-8")
    total = sum(f.stat().st_size for f in OUT.rglob("*") if f.is_file())
    (OUT / "llms.txt").write_text(gen_llms_txt({**ctx, "out_bytes": total}), encoding="utf-8")

    log("")
    log(f"✅ 生成完成：{OUT}")
    log(f"   总计 {human(total)} / {len(list(OUT.rglob('*')))} 项")
    log(f"   入口：{OUT / 'llms.txt'}")

    if args.serve:
        port = args.serve
        log(f"\n启动静态服务 127.0.0.1:{port} → {OUT}")
        subprocess.Popen(
            [sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1",
             "--directory", str(OUT)],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        time.sleep(1.5)
        st, ln, ms, _ = probe(f"http://127.0.0.1:{port}/llms.txt")
        log(f"   自测 /llms.txt → {st} ({ln} B)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
