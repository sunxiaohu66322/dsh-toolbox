#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
分析包 —— 把任意本地端口/公网站点抓成一份可直接上传给 AI 的离线分析包。

为什么需要它：公网 URL 对某些 AI 客户端不可靠（其出口 DNS/网络受限），
而"文件"永远能被上传。点一下，出一个 zip，丢给任何 AI 都能读懂。

产出（每包一个目录 + 同名 zip）：
  README.md        给 AI 的第一份说明：这是什么、怎么读、包含什么、接口索引
  meta.json        结构化元数据（URL/标题/时间/资源数/接口数/尺寸）
  page.html        渲染后的完整 DOM（SPA 也能拿到内容）
  page.txt         DOM 去标签后的纯文本（省 token，AI 可直接读）
  shot-viewport.png  1440x900 首屏
  shot-full.png      1440x3000 长图
  assets.txt       脚本/样式/图片清单（URL + 大小 + sha256 前 12 位）
  api.txt          前端里出现的接口路径（去重排序）
  js/              抓到的前端 JS 原文（限 25 个、每个 ≤1.5MB）

用法：
  python 分析包.py                      # 起服务 127.0.0.1:9201
  python 分析包.py --once http://127.0.0.1:9100/flow
"""
import os
import sys
import re
import json
import time
import html as _html
import hashlib
import zipfile
import shutil
import tempfile
import threading
import subprocess
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, unquote
from urllib.request import urlopen, Request

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_ROOT = os.path.join(HERE, "_分析包")
PORT = 9201

CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]


def find_chrome():
    for p in CHROME_CANDIDATES:
        if p and os.path.exists(p):
            return p
    raise RuntimeError("找不到 Chrome/Edge，无法抓取")


RE_TITLE = re.compile(r"(?is)<title[^>]*>(.*?)</title>")
RE_SCRIPT = re.compile(r"""(?is)<script[^>]+src\s*=\s*["']([^"']+)["']""")
RE_LINK = re.compile(r"""(?is)<link[^>]+href\s*=\s*["']([^"']+)["']""")
RE_IMG = re.compile(r"""(?is)<img[^>]+src\s*=\s*["']([^"']+)["']""")
RE_API = re.compile(
    r"""["'`](/(?:api|rest|v\d{1,2}|gw|admin|auth|user|data|svc|collect|monitor|shops)"""
    r"""[A-Za-z0-9_\-/{}.?:=&]{0,90})["'`]"""
)
RE_FETCH = re.compile(
    r"""(?:fetch|axios\s*\.\s*(?:get|post|put|delete)|\.open)\s*\(\s*"""
    r"""(?:["'`]([^"'`]{1,140})["'`]|(\w+))"""
)
RE_STRIP_TAG = re.compile(r"(?is)<(script|style|noscript)\b.*?</\1>")
RE_ANY_TAG = re.compile(r"(?s)<[^>]+>")
RE_WS = re.compile(r"[ \t\u3000]+")
RE_BLANK = re.compile(r"\n{3,}")

def _norm_api(u):
    """归一化接口路径：保留查询参数名、清空具体值。
    避免 x.split("?")[0] 把 /api/mat?q=&p= 这类"带搜索/分页"的证据静默丢掉。"""
    if not u:
        return u
    base, sep, qs = u.partition("?")
    if not sep:
        return u
    keys = []
    for kv in qs.split("&"):
        k = kv.split("=")[0].strip()
        if k and k not in keys:
            keys.append(k)
    return base + ("?" + "&".join(k + "=" for k in keys) if keys else "")



# ---------------------------------------------------------------- 抓取
def _chrome(exe, args, timeout):
    cmd = [exe, "--headless=new", "--disable-gpu", "--no-sandbox",
           "--hide-scrollbars", "--disable-extensions",
           "--virtual-time-budget=8000"] + args
    p = subprocess.run(cmd, capture_output=True, timeout=timeout,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return p


def dump_dom(exe, url, timeout=90):
    prof = tempfile.mkdtemp(prefix="cap_")
    try:
        p = _chrome(exe, ["--user-data-dir=" + prof, "--dump-dom", url], timeout)
        return p.stdout.decode("utf-8", "replace")
    finally:
        shutil.rmtree(prof, ignore_errors=True)


MIN_SHOT_BYTES = 3072          # 小于这个基本就是纯白/空白，视为失败


def screenshot(exe, url, path, w, h, timeout=90, retries=2):
    """headless 截图。空文件或纯白小图都算失败，重试 retries 次。"""
    for i in range(max(1, retries)):
        if os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass
        prof = tempfile.mkdtemp(prefix="cap_")
        try:
            _chrome(exe, ["--user-data-dir=" + prof, "--window-size=%d,%d" % (w, h),
                          "--screenshot=" + path, url], timeout)
        except Exception:
            pass
        finally:
            shutil.rmtree(prof, ignore_errors=True)
        if os.path.exists(path) and os.path.getsize(path) >= MIN_SHOT_BYTES:
            return True
    return False


# ---- 截图后处理：裁掉底部连续空白，保证 AI 看到的图里几乎都是内容 ----
def _trim_bottom_blank(path, keep_min=200, pad=24, diff=10, blank_run=160):
    """裁掉长图下部的大片空白。

    策略：从顶部往下扫，找到**第一段连续 blank_run 行的空白**，从那里裁断。
    为什么不用「从底向上找第一个有内容的行」：页面常有 position:fixed 的 footer /
    悬浮按钮，它们会被渲染在这张极高视口的**最底部**，导致「最后一个有内容的行」
    永远贴近底部 —— 用那种判据一张也裁不掉（实测 3000px 图 2/3 是空白却裁不动）。
    背景灰度基准取图像最底部 40 行的中位数。
    返回 (原高, 新高)；Pillow 不可用或无需裁剪时返回 (原高, 原高)。
    """
    try:
        from PIL import Image
    except Exception:
        return (None, None)
    try:
        im = Image.open(path)
        w, h = im.size
        sw = 120
        small = im.convert("L").resize((sw, h))       # 缩到 120 宽再扫，快且抗噪
        px = small.load()
        # 1) 背景基准
        vals = []
        for y in range(max(0, h - 40), h):
            for x in range(0, sw, 3):
                vals.append(px[x, y])
        if not vals:
            return (h, h)
        vals.sort()
        bg = vals[len(vals) // 2]
        # 2) 逐行判定「这行有没有内容」
        need = max(1, sw // 250)                      # 约 0.4% 像素偏离背景即算有内容
        has = []
        for y in range(h):
            hit = 0
            for x in range(sw):
                if abs(px[x, y] - bg) > diff:
                    hit += 1
                    if hit >= need:
                        break
            has.append(hit >= need)
        # 3) 找第一段连续空白
        cut = h
        y = 0
        while y < h:
            if not has[y]:
                z = y
                while z < h and not has[z]:
                    z += 1
                if z - y >= blank_run:
                    cut = y
                    break
                y = z
            else:
                y += 1
        newh = min(h, max(keep_min, cut + pad))
        if newh < h - 40:                             # 至少省 40px 才动，避免反复重编码
            im.crop((0, 0, w, newh)).save(path)
            return (h, newh)
        return (h, h)
    except Exception:
        return (None, None)


def _crop_top(src, dst, h=900):
    """从长图顶部裁一张首屏图（viewport 截图失败时的兜底）。"""
    try:
        from PIL import Image
        im = Image.open(src)
        w, hh = im.size
        im.crop((0, 0, w, min(h, hh))).save(dst)
        return os.path.getsize(dst) >= MIN_SHOT_BYTES
    except Exception:
        return False


def strip_to_text(dom):
    s = RE_STRIP_TAG.sub(" ", dom)
    s = re.sub(r"(?i)<br\s*/?>", "\n", s)
    s = re.sub(r"(?i)</(p|div|li|tr|h[1-6]|section|article)>", "\n", s)
    s = RE_ANY_TAG.sub(" ", s)
    s = _html.unescape(s)
    s = RE_WS.sub(" ", s)
    s = "\n".join(x.strip() for x in s.splitlines())
    s = RE_BLANK.sub("\n\n", s)
    return s.strip()


def _abs(base, u):
    if not u:
        return u
    if u.startswith("//"):
        return "https:" + u
    if u.startswith("http"):
        return u
    if u.startswith("/"):
        p = urlparse(base)
        return "%s://%s%s" % (p.scheme, p.netloc, u)
    p = urlparse(base)
    root = p.path.rsplit("/", 1)[0]
    return "%s://%s%s/%s" % (p.scheme, p.netloc, root, u)


def fetch_text(url, limit=1500000, timeout=25):
    req = Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; LocalCapture/1.0)"})
    with urlopen(req, timeout=timeout) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        data = data[:limit]
    return data.decode("utf-8", "replace")


def safe_name(s):
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", s or "")
    return s[:60].strip("._") or "page"


# ---------------------------------------------------------------- 主流程
def capture(target, title_hint="", extra_pages=None):
    """抓一个 URL，产出分析包。返回 dict。"""
    if not target:
        raise ValueError("缺少 target")
    parsed = urlparse(target)
    if not parsed.scheme:
        target = "http://" + target
        parsed = urlparse(target)

    exe = find_chrome()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    slug = safe_name(title_hint or (parsed.netloc.replace(":", "_") + parsed.path.replace("/", "_")))
    pkg_name = "%s_%s" % (slug, stamp)
    pkg_dir = os.path.join(OUT_ROOT, pkg_name)
    os.makedirs(pkg_dir, exist_ok=True)
    js_dir = os.path.join(pkg_dir, "js")
    os.makedirs(js_dir, exist_ok=True)

    notes = []
    t0 = time.time()

    # 1) DOM
    try:
        dom = dump_dom(exe, target)
    except Exception as e:
        dom = ""
        notes.append("DOM 抓取失败：%s" % e)
    if dom and "\r" in dom:
        _cr = dom.count("\r")
        dom = dom.replace("\r\n", "\n").replace("\r", "\n")
        notes.append("DOM 换行归一化：%d 个 CR → LF（内容不变，仅统一换行，避免 AI 读到 \\r 噪声）" % _cr)
    with open(os.path.join(pkg_dir, "page.html"), "w", encoding="utf-8", newline="\n") as f:
        f.write(dom)

    # 2) 标题
    title = ""
    m = RE_TITLE.search(dom)
    if m:
        title = _html.unescape(RE_ANY_TAG.sub("", m.group(1))).strip()
    if not title:
        title = title_hint or parsed.netloc

    # 3) 纯文本
    txt = strip_to_text(dom)
    with open(os.path.join(pkg_dir, "page.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write(txt)

    # 4) 截图 —— 先截长图（含全部内容）并裁掉底部空白，再截首屏；首屏失败则从长图顶部裁
    shots = []
    shot_meta = {}
    p_full = os.path.join(pkg_dir, "shot-full.png")
    p_vp = os.path.join(pkg_dir, "shot-viewport.png")

    try:
        if screenshot(exe, target, p_full, 1440, 3000):
            o, n = _trim_bottom_blank(p_full)
            if o and n and n < o:
                shot_meta["shot-full_trimmed"] = "%d -> %d px" % (o, n)
            shots.append("shot-full.png")
        else:
            notes.append("shot-full.png 截图为空（重试 2 次仍只有空白）")
    except Exception as e:
        notes.append("shot-full.png 截图失败：%s" % e)

    try:
        if screenshot(exe, target, p_vp, 1440, 900):
            try:
                vo, vn = _trim_bottom_blank(p_vp)
                if vo and vn and vn < vo:
                    shot_meta["shot-viewport_trimmed"] = "%d -> %d px" % (vo, vn)
            except Exception:
                pass
            shots.append("shot-viewport.png")
        elif "shot-full.png" in shots and _crop_top(p_full, p_vp, 900):
            shots.append("shot-viewport.png")
            notes.append("shot-viewport.png 直接截图失败，已从长图顶部裁出（内容等同首屏）")
        else:
            if os.path.exists(p_vp):
                try:
                    os.remove(p_vp)
                except OSError:
                    pass
            notes.append("shot-viewport.png 未能生成，请只看 shot-full.png")
    except Exception as e:
        notes.append("shot-viewport.png 截图失败：%s" % e)

    # 5) 资源清单
    assets = []
    seen = set()
    for rx, kind in ((RE_SCRIPT, "script"), (RE_LINK, "link"), (RE_IMG, "img")):
        for u in rx.findall(dom):
            u = _abs(target, u.strip())
            if not u or u in seen:
                continue
            seen.add(u)
            assets.append({"kind": kind, "url": u})
    # 资源体积
    for a in assets[:60]:
        if a["kind"] == "img":
            continue
        try:
            req = Request(a["url"], headers={"User-Agent": "Mozilla/5.0 (compatible; LocalCapture/1.0)"})
            with urlopen(req, timeout=12) as r:
                body = r.read(1500001)
            a["bytes"] = len(body)
            a["sha256_12"] = hashlib.sha256(body).hexdigest()[:12]
        except Exception as e:
            a["error"] = str(e)[:80]
    with open(os.path.join(pkg_dir, "assets.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write("# 类型\t大小\thash12\tURL\n")
        for a in assets:
            f.write("%s\t%s\t%s\t%s\n" % (
                a["kind"], a.get("bytes", "-"), a.get("sha256_12", "-"), a["url"]))

    # 6) 接口清单（DOM 内联 + 外链 JS 正文）
    apis = set()
    for x in RE_API.findall(dom):
        apis.add(x)
    for x, _v in RE_FETCH.findall(dom):
        if x and x.startswith("/"):
            apis.add(_norm_api(x))
    js_files = []
    n = 0
    for a in assets:
        if a["kind"] != "script" or n >= 25:
            continue
        n += 1
        try:
            body = fetch_text(a["url"])
        except Exception as e:
            notes.append("JS 抓取失败 %s：%s" % (a["url"].rsplit("/", 1)[-1], str(e)[:60]))
            continue
        fn = "%02d_%s" % (n, safe_name(a["url"].rsplit("/", 1)[-1]))
        with open(os.path.join(js_dir, fn), "w", encoding="utf-8", newline="\n") as f:
            f.write(body)
        js_files.append({"file": "js/" + fn, "url": a["url"], "bytes": len(body)})
        for x in RE_API.findall(body):
            apis.add(x)
        for x, _v in RE_FETCH.findall(body):
            if x and x.startswith("/"):
                apis.add(_norm_api(x))

    api_list = sorted(apis)
    with open(os.path.join(pkg_dir, "api.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write("# 从前端 DOM 与 JS 中提取的接口路径（可能是相对路径，需自行补 host）\n")
        for x in api_list:
            f.write(x + "\n")

    # 7) 菜单/导航结构（从 DOM 里挑带链接或按钮的短文本）
    navs = []
    for _pat in (r"""(?is)<a\b[^>]*>(.*?)</a>""",
                 r"""(?is)<button\b[^>]*>(.*?)</button>"""):
        for m2 in re.finditer(_pat, dom):
            t = _html.unescape(RE_ANY_TAG.sub("", m2.group(1))).strip()
            t = re.sub(r"\s+", " ", t)
            if t and len(t) <= 30 and t not in navs:
                navs.append(t)
            if len(navs) >= 80:
                break
        if len(navs) >= 80:
            break

    html_bytes = 0
    try:
        html_bytes = os.path.getsize(os.path.join(pkg_dir, "page.html"))
    except OSError:
        pass

    meta = {
        "target": target,
        "title": title,
        "captured_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "elapsed_s": round(time.time() - t0, 1),
        "dom_bytes": len(dom),
        "dom_file_bytes": html_bytes,
        "text_chars": len(txt),
        "shots": shots,
        "shot_meta": shot_meta,
        "assets": len(assets),
        "js_files": len(js_files),
        "api_count": len(api_list),
        "nav_items": navs[:80],
        "notes": notes,
        "extra_pages": extra_pages or [],
    }
    with open(os.path.join(pkg_dir, "meta.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)

    # 8) README —— 给 AI 的第一份说明
    readme = []
    readme.append("# 系统分析包：%s\n" % title)
    readme.append("> 由「本地分析包」工具在 %s 抓取，对象是本机运行的系统（原地址 `%s`）。\n" % (meta["captured_at"], target))
    readme.append("## 一、这是什么\n")
    readme.append("这是把 `%s` 这个系统**当场抓下来的一份离线快照**。\n" % title)
    readme.append("原作者把它挂在公网上给 AI 看，但部分 AI 客户端的网络环境解析不了该域名，")
    readme.append("所以改成「打包成文件上传」——文件一定能传，AI 一定读得到。\n")
    readme.append("## 二、怎么读（按这个顺序，最省 token）\n")
    readme.append("1. **本文件**：先看结构、接口数量、抓到了什么、有什么没抓到。")
    readme.append("2. `meta.json`：结构化元数据（标题、时间、资源数、接口数、抓取备注）。")
    readme.append("3. `page.txt`：渲染后页面的**纯文本**（%d 字），看界面在说什么；不必先读 `page.html`。" % meta["text_chars"])
    readme.append("4. `api.txt`：从前端代码里提取出的 **%d 个接口路径**，是理解系统的骨架。" % meta["api_count"])
    readme.append("5. `page.html`：渲染后的完整 DOM（%d 字节），要看标签结构与 class 命名时再读。" % html_bytes)
    if shots:
        _trimmed = [v for k, v in shot_meta.items() if k.endswith("_trimmed")]
        readme.append("6. 截图（**先看图，最省 token**）：%s%s。" % (
            "、".join("`%s`" % s for s in shots),
            "（底部空白已自动裁掉：%s）" % "；".join(_trimmed) if _trimmed else ""))
    else:
        readme.append("6. 截图：**本包没有可用截图**，请只依据 `page.txt` / `page.html` 判断。")
    if assets:
        readme.append("7. `assets.txt`：脚本/样式/图片清单（%d 项，URL、大小、sha256 前 12 位）。" % len(assets))
    else:
        readme.append("7. `assets.txt` 为空：**该页是内联单文件页**（脚本与样式全部写在 HTML 内），"
                      "没有外部资源可抓 —— 这是真实情况，不是抓取失败。")
    readme.append("8. `js/`：抓到的前端 JS 原文（%d 个），要看交互逻辑时再逐个读。\n" % meta["js_files"])
    readme.append("## 三、界面结构（从 DOM 里抽出的导航/按钮文本）\n")
    if navs:
        for i, t in enumerate(navs[:60], 1):
            readme.append("%d. %s" % (i, t))
    else:
        readme.append("（未抽到明显的导航项，请直接看 page.txt 与截图）")
    readme.append("\n## 四、接口清单（前 80 条）\n")
    if api_list:
        for x in api_list[:80]:
            readme.append("- `%s`" % x)
        if len(api_list) > 80:
            readme.append("- …共 %d 条，完整清单见 `api.txt`" % len(api_list))
    else:
        readme.append("（未提取到接口路径，系统可能是服务端渲染或接口名不含常见前缀）")
    readme.append("\n## 五、这份包里**没有**什么（别当成全貌）\n")
    readme.append("- **没有后端源码**：只有浏览器能看到的 HTML/CSS/JS。")
    readme.append("- **没有数据库结构**：只有接口路径，没有字段定义。")
    readme.append("- **没有登录后的页面**：抓的是未登录视图；要抓登录后内容需带会话。")
    readme.append("- **没有交互过程**：只抓了首次渲染，没有点按钮、没有翻页。")
    readme.append("- 因此可以据此判断 UI 设计与前端结构，**不能据此断言后端实现**。\n")
    readme.append("## 六、抓取备注\n")
    if notes:
        for x in notes:
            readme.append("- %s" % x)
    else:
        readme.append("- 无异常。")
    readme.append("\n抓取耗时 %.1f 秒。\n" % meta["elapsed_s"])
    with open(os.path.join(pkg_dir, "README.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(readme))

    # 9) 打包
    zip_path = os.path.join(OUT_ROOT, pkg_name + ".zip")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for root, _dirs, files in os.walk(pkg_dir):
            for fn in files:
                full = os.path.join(root, fn)
                rel = os.path.relpath(full, pkg_dir)
                z.write(full, rel)
    size = os.path.getsize(zip_path)

    return {
        "ok": True,
        "zip": zip_path,
        "dir": pkg_dir,
        "name": pkg_name,
        "bytes": size,
        "kb": round(size / 1024.0, 1),
        "title": title,
        "assets": len(assets),
        "js_files": len(js_files),
        "api_count": len(api_list),
        "text_chars": len(txt),
        "shots": shots,
        "elapsed_s": meta["elapsed_s"],
        "notes": notes,
        "readme": os.path.join(pkg_dir, "README.md"),
    }


# ------------------------------------------------------------ 整站模式
RE_ROUTE = re.compile(r"""["'](/[a-zA-Z][a-zA-Z0-9_\-/]{0,40})["']""")

SKIP_ROUTE_PREFIX = ("/api/", "/api", "/static/", "/assets/", "/p/", "/view/",
                     "/js/", "/css/", "/img/", "/images/", "/favicon", "/fonts/")

SKIP_ROUTE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".css", ".js",
                  ".woff", ".woff2", ".ttf", ".zip", ".json", ".md", ".txt", ".csv",
                  ".map", ".webp", ".pdf")


def _route_slug(u):
    """把 URL 变成可读的目录名：/ -> home，/pre -> pre，/a/b -> a_b"""
    p = urlparse(u).path.strip("/")
    if not p:
        return "home"
    s = re.sub(r"[^a-zA-Z0-9]+", "_", p).strip("_")
    return (s or "page")[:40]


def discover_routes(target, dom):
    """从页面 DOM 里抽站内页面路由（排除接口与静态资源），返回归一化后的 path 列表。"""
    seen = set()
    out = []
    for m in RE_ROUTE.finditer(dom):
        p = m.group(1)
        if any(p.startswith(x) for x in SKIP_ROUTE_PREFIX):
            continue
        low = p.lower()
        if any(low.endswith(x) for x in SKIP_ROUTE_EXT):
            continue
        if "<" in p or " " in p or "\\" in p:
            continue
        p = p.rstrip("/") or "/"
        if p == "/" or p in seen:
            continue
        seen.add(p)
        out.append(p)
    return out


def _probe_ok(url, timeout=8):
    """快速确认该 URL 返回 HTML 且状态 200（不启动浏览器，只发一次轻请求）。"""
    try:
        req = Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; LocalCapture/1.0)"})
        with urlopen(req, timeout=timeout) as r:
            if getattr(r, "status", 200) != 200:
                return False
            ct = (r.headers.get("Content-Type") or "").lower()
            if ct and "html" not in ct:
                return False
            r.read(2048)
            return True
    except Exception:
        return False


def capture_site(target, name="", max_pages=20, keep_temp=False):
    """
    整站模式：抓首页 → 从 DOM 抽出站内路由 → 逐页抓 → 合成一个包。

    产出结构：
      README.md        整站说明 + 站点地图 + 每页要点
      index.md         站点地图（Markdown 表格）
      api_all.txt      全站接口合并（标注出现在哪些页）
      meta_site.json   整站元数据
      pages/<NN_slug>/ 每页一套（page.html / page.txt / api.txt / meta.json / shot-*.png）
    """
    from urllib.parse import urljoin

    t0 = time.time()
    base = target if target.startswith("http") else "http://" + target
    bp = urlparse(base)
    if not bp.path:
        base = base + "/"

    exe = find_chrome()
    dom = dump_dom(exe, base)

    routes = discover_routes(base, dom)
    urls = [base]
    seen = {base}
    for r in routes:
        u = urljoin(base, r)
        if urlparse(u).netloc != bp.netloc:
            continue
        if u in seen:
            continue
        seen.add(u)
        urls.append(u)

    # 并发探测，只保留真能返回 HTML 的
    probe = {}

    def _p(u):
        probe[u] = _probe_ok(u)

    ths = [threading.Thread(target=_p, args=(u,)) for u in urls]
    for i in range(0, len(ths), 6):
        batch = ths[i:i + 6]
        for t in batch:
            t.start()
        for t in batch:
            t.join()

    alive = [u for u in urls if probe.get(u)][:max_pages]
    dropped = [u for u in urls if not probe.get(u)]

    stamp = time.strftime("%Y%m%d-%H%M%S")
    hint = safe_name(name) if name else "site_" + safe_name(bp.netloc or "local") + \
        ("_" + bp.path.strip("/").replace("/", "_") if bp.path.strip("/") else "")
    site_name = "%s_site_%s" % (hint, stamp)
    site_dir = os.path.join(OUT_ROOT, site_name)
    os.makedirs(os.path.join(site_dir, "pages"), exist_ok=True)

    tag = stamp.replace("-", "")
    rows = []
    failures = []
    api_map = {}

    for i, u in enumerate(alive):
        tmp_nm = "sitetmp_%s_%02d" % (tag, i)
        try:
            r = capture(u, tmp_nm)
        except Exception as e:
            failures.append({"url": u, "error": str(e)})
            continue

        slug = "%02d_%s" % (i, _route_slug(u))
        dst = os.path.join(site_dir, "pages", slug)
        os.makedirs(dst, exist_ok=True)
        src_dir = r.get("dir") or ""
        for fn in ("page.html", "page.txt", "api.txt", "meta.json",
                   "shot-full.png", "shot-viewport.png"):
            sp = os.path.join(src_dir, fn)
            if os.path.isfile(sp):
                shutil.copy2(sp, os.path.join(dst, fn))

        m = {}
        mp = os.path.join(src_dir, "meta.json")
        if os.path.isfile(mp):
            try:
                with open(mp, encoding="utf-8") as f:
                    m = json.load(f)
            except Exception:
                m = {}

        apis = []
        ap = os.path.join(src_dir, "api.txt")
        if os.path.isfile(ap):
            try:
                with open(ap, encoding="utf-8") as f:
                    apis = [x.strip() for x in f.read().splitlines()
                            if x.strip() and not x.startswith("#")]
            except Exception:
                apis = []
        for a in apis:
            api_map.setdefault(a, []).append({"i": i, "title": m.get("title") or slug})

        rows.append({
            "i": i, "url": u, "slug": slug,
            "title": m.get("title") or "",
            "text_chars": m.get("text_chars", 0),
            "api": len(apis),
            "kb": r.get("kb", 0),
            "elapsed": r.get("elapsed_s", 0),
        })

        if not keep_temp:
            try:
                if src_dir and os.path.isdir(src_dir):
                    shutil.rmtree(src_dir, ignore_errors=True)
                z = r.get("zip") or ""
                if z and os.path.isfile(z):
                    os.remove(z)
            except Exception:
                pass

        print("[site] %02d %-36s %5s chars  %2d api" %
              (i, _route_slug(u), rows[-1]["text_chars"], rows[-1]["api"]), flush=True)

    # --- index.md 站点地图
    idx = []
    idx.append("# 站点地图：%s\n" % (hint or "site"))
    idx.append("起始地址 `%s`，共抓到 **%d 页**（探测到 %d 个站内路由，%d 个返回非 HTML 或不可达）。\n"
               % (base, len(rows), len(urls) - 1, len(dropped)))
    idx.append("| # | 页面 | 标题 | URL | 纯文本字数 | 接口数 | 目录 |")
    idx.append("|--:|:--|:--|:--|--:|--:|:--|")
    for x in rows:
        idx.append("| %d | `%s` | %s | `%s` | %d | %d | `pages/%s/` |"
                   % (x["i"], _route_slug(x["url"]), x["title"].replace("|", "/"),
                      x["url"], x["text_chars"], x["api"], x["slug"]))
    if failures:
        idx.append("\n## 抓取失败\n")
        for f in failures:
            idx.append("- `%s` — %s" % (f["url"], f["error"]))
    with open(os.path.join(site_dir, "index.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(idx))

    # --- api_all.txt
    aall = ["# 全站接口路径（去重）。括号里是出现它的页面编号与标题。"]
    for a in sorted(api_map, key=lambda k: (-len(api_map[k]), k)):
        who = api_map[a]
        aall.append("%s    <- %s" % (a, "; ".join("#%d %s" % (w["i"], w["title"]) for w in who)))
    with open(os.path.join(site_dir, "api_all.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(aall))

    # --- meta_site.json
    site_meta = {
        "base": base,
        "captured_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "elapsed_s": round(time.time() - t0, 1),
        "pages_captured": len(rows),
        "pages_failed": len(failures),
        "routes_discovered": len(urls) - 1,
        "routes_dropped": dropped,
        "api_unique": len(api_map),
        "total_text_chars": sum(x["text_chars"] for x in rows),
        "pages": rows,
        "failures": failures,
    }
    with open(os.path.join(site_dir, "meta_site.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(site_meta, f, ensure_ascii=False, indent=2)

    # --- README.md 整站说明
    rd = []
    rd.append("# 整站分析包：%s\n" % (hint or "site"))
    rd.append("> 由「本地分析包 · 整站模式」在 %s 抓取，起始地址 `%s`。\n"
              % (site_meta["captured_at"], base))
    rd.append("## 一、这个包和「单页包」的区别\n")
    rd.append("单页包只抓一个 URL；本包从起始页**自动发现站内路由**，逐页抓取后合成一个包。")
    rd.append("抓到 **%d 页**，合计纯文本 **%d 字**，去重后 **%d 个接口**。\n"
              % (len(rows), site_meta["total_text_chars"], len(api_map)))
    rd.append("## 二、怎么读（按这个顺序，最省 token）\n")
    rd.append("1. **本文件**：先看有哪些页、每页多少字。")
    rd.append("2. `index.md`：站点地图表（页面 / 标题 / URL / 字数 / 接口数）。")
    rd.append("3. `pages/<NN_slug>/shot-full.png`：**先看图最省 token**，每页一张长图。")
    rd.append("4. `pages/<NN_slug>/page.txt`：该页纯文本，看界面在说什么。")
    rd.append("5. `api_all.txt`：全站接口合并，标注了每条出现在哪些页面。")
    rd.append("6. `pages/<NN_slug>/page.html`：要看标签结构时再读单页 DOM。\n")
    rd.append("## 三、页面清单\n")
    for x in rows:
        rd.append("- **#%d `%s`** — %s（%d 字 / %d 接口）→ `pages/%s/`"
                   % (x["i"], _route_slug(x["url"]), x["title"] or "(无标题)",
                      x["text_chars"], x["api"], x["slug"]))
    if dropped:
        rd.append("\n### 探测到但未抓取的路由（非 HTML / 不可达）\n")
        for d in dropped[:30]:
            rd.append("- `%s`" % d)
    if failures:
        rd.append("\n### 抓取失败\n")
        for f in failures:
            rd.append("- `%s` — %s" % (f["url"], f["error"]))
    rd.append("\n## 四、这份包里**没有**什么（别当成全貌）\n")
    rd.append("- **没有后端源码**：只有浏览器能看到的东西。")
    rd.append("- **没有数据库结构**：只有接口路径，没有字段定义。")
    rd.append("- **没有交互过程**：每页只抓首次渲染，没有点按钮、没有填表、没有翻页。")
    rd.append("- **没有登录后内容**：抓的是未登录/当前视图。")
    rd.append("- 路由是**从页面代码里抽的**，不是爬链接爬来的；页面里没写出来的动态路由可能漏。")
    rd.append("- 因此可据此判断 UI 与前端结构，**不能据此断言后端实现**。\n")
    rd.append("抓取耗时 %.1f 秒。\n" % site_meta["elapsed_s"])
    with open(os.path.join(site_dir, "README.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(rd))

    # --- 打包
    zip_path = os.path.join(OUT_ROOT, site_name + ".zip")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for root, _dirs, files in os.walk(site_dir):
            for fn in files:
                full = os.path.join(root, fn)
                z.write(full, os.path.relpath(full, site_dir))
    size = os.path.getsize(zip_path)
    if not keep_temp:
        shutil.rmtree(site_dir, ignore_errors=True)

    return {
        "ok": True,
        "mode": "site",
        "zip": zip_path,
        "name": site_name,
        "bytes": size,
        "kb": round(size / 1024.0, 1),
        "base": base,
        "pages": len(rows),
        "pages_failed": len(failures),
        "routes_discovered": len(urls) - 1,
        "routes_dropped": len(dropped),
        "api_unique": len(api_map),
        "total_text_chars": site_meta["total_text_chars"],
        "elapsed_s": site_meta["elapsed_s"],
        "page_list": [{"i": x["i"], "slug": x["slug"], "title": x["title"],
                       "url": x["url"], "text_chars": x["text_chars"],
                       "api": x["api"]} for x in rows],
    }


def site_pack(target, name="", max_pages=60, shots=True, prefix=None):
    """整站打包 —— 换上现成开源引擎，不再页页新起 Chrome。

    引擎分工（实测选型，2026-10-29）：
        HTML 全站   website-downloader 2.7.0   SSR 站点 ~0.1 s/页
        逐页截图    Playwright 单次启动 Chrome  ~1 s/页
    对比旧实现（每页 3 次 Chrome 子进程）：16 页 8 分钟跑不完 → 13 页 19.5 秒。
    """
    t0 = time.time()
    script = os.path.join(HERE, "_分析包", "_zhengzhan.py")
    if not os.path.isfile(script):
        return {"ok": False, "error": "整站引擎未安装：缺少 _分析包/_zhengzhan.py",
                "looked": script}
    safe = safe_name(name or "site")
    out = os.path.join(OUT_ROOT, "%s_site_%s.zip" % (safe, time.strftime("%Y%m%d-%H%M%S")))
    cmd = [sys.executable or "python", script,
           "--target", target, "--name", safe,
           "--out", out, "--max", str(max_pages)]
    if not shots:
        cmd.append("--no-shots")
    if prefix:
        cmd += ["--prefix", prefix]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=900)
        ok = os.path.isfile(out)
        res = {"ok": ok, "zip": out if ok else None, "path": out if ok else None,
               "kb": round(os.path.getsize(out) / 1024, 1) if ok else 0,
               "seconds": round(time.time() - t0, 2),
               "engine": {"html": "website-downloader 2.7.0", "shots": "playwright"},
               "stdout": (r.stdout or "")[-2000:]}
        if not ok:
            res["stderr"] = (r.stderr or "")[-800:]
            res["rc"] = r.returncode
        return res
    except Exception as e:
        return {"ok": False, "error": str(e), "trace": traceback.format_exc()[-800:]}


def list_packages(limit=30):
    if not os.path.isdir(OUT_ROOT):
        return []
    out = []
    for fn in os.listdir(OUT_ROOT):
        if not fn.lower().endswith(".zip"):
            continue
        p = os.path.join(OUT_ROOT, fn)
        out.append({"name": fn[:-4], "zip": p,
                    "kb": round(os.path.getsize(p) / 1024.0, 1),
                    "mtime": time.strftime("%Y-%m-%d %H:%M:%S",
                                           time.localtime(os.path.getmtime(p)))})
    out.sort(key=lambda x: x["mtime"], reverse=True)
    return out[:limit]


def _port_alive(host, port, timeout=0.6):
    import socket
    try:
        with socket.create_connection((host, port), timeout) as s:
            return True
    except Exception:
        return False


# ---------------------------------------------------------------- HTTP
class H(BaseHTTPRequestHandler):
    server_version = "AnalyzePack/1.0"

    def log_message(self, *a):
        pass

    def _send(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
        self.end_headers()

    def do_GET(self):
        try:
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path == "/ping":
                return self._send({"ok": True, "service": "analyze-pack", "port": PORT,
                                   "chrome": find_chrome()})
            if u.path == "/list":
                return self._send({"ok": True, "items": list_packages()})
            if u.path == "/capture":
                target = unquote((q.get("target") or [""])[0]).strip()
                hint = unquote((q.get("name") or [""])[0]).strip()
                if not target:
                    return self._send({"ok": False, "error": "缺少 target"}, 400)
                sv = ((q.get("site") or [""])[0] or "").strip().lower()
                # 整站 与 子树（当前层级）共用同一个引擎，区别只在 --prefix
                if sv in ("1", "true", "yes", "auto", "on", "all",
                          "sub", "scope", "tree", "level"):
                    try:
                        mx = int((q.get("max") or ["20"])[0])
                    except Exception:
                        mx = 20
                    mx = max(1, min(mx, 60))
                    shots = (q.get("shots") or ["1"])[0].strip().lower() not in ("0", "false", "no")
                    pf = None
                    if sv in ("sub", "scope", "tree", "level"):
                        # 子树模式：以当前页 path 为界，只要它自己和它下面，不要上级、不掺兄弟模块
                        pf = urlparse(target).path or "/"
                        if pf == "/":
                            return self._send({
                                "ok": False,
                                "error": "当前页是站点根路径，没有专属子树；这种情形用「打包整站」",
                                "hint": "请在 /flow 这类二级页上再点「打包当前层级」"}, 400)
                        if not hint:
                            hint = pf.strip("/").replace("/", "_")
                        # 中文标题会被 safe_name 全剥成 _ 后回落成 "page"，分不清是哪个层级。
                        # 子树包一律带上路径前缀，机器可读、可排序。
                        hint = "sub_" + pf.strip("/").replace("/", "_")
                    return self._send(site_pack(target, hint, max_pages=mx,
                                                shots=shots, prefix=pf))
                return self._send(capture(target, hint))
            return self._send({"ok": False, "error": "未知路径"}, 404)
        except Exception as e:
            return self._send({"ok": False, "error": str(e),
                               "trace": traceback.format_exc()[-900:]}, 500)


def main():
    os.makedirs(OUT_ROOT, exist_ok=True)
    if "--once" in sys.argv:
        i = sys.argv.index("--once")
        target = sys.argv[i + 1] if len(sys.argv) > i + 1 else "http://127.0.0.1:9100/"
        r = capture_site(target) if "--site" in sys.argv else capture(target)
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    srv.daemon_threads = True
    print("分析包服务 http://127.0.0.1:%d  (chrome=%s)" % (PORT, find_chrome()), flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
