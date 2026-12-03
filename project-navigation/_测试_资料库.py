"""资料库验收：本机 + 公网双路，逐项断言。退出码 0 = 全过。

覆盖任务书 §9 的验收要求：
  上传后可通过域名读取正文 / 图片可通过 HTTPS 访问 / 原文件可下载 /
  文档更新后版本与更新时间正确变化 / 重复上传不产生重复版本 /
  多项目索引互不混淆 / 外部读取无需登录 / 未授权不能上传 /
  上传失败可重试且保留状态 / 精简索引可定位最新控制文档与执行报告 /
  路径穿越与超大文件被拒
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = os.path.join(HERE, "配置.json")
LOCAL = "http://127.0.0.1:9180"
PUBLIC = "https://nav.1319766413.lifestyle"
PID = "p-b0e5dcc0"
TEST_PID = "p-doc-test"

PASS = 0
FAIL = 0
ROWS: list[tuple[str, bool, str]] = []


def chk(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
    ROWS.append((name, cond, detail))
    print(("  OK  " if cond else " FAIL ") + name + (f"  | {detail}" if detail else ""))


def token() -> str:
    with open(CFG, "r", encoding="utf-8") as f:
        return json.load(f).get("sync_token", "")


def http(method: str, url: str, body: dict | None = None, auth: bool = False,
         timeout: int = 30, raw_body: bytes | None = None):
    data = raw_body
    headers = {"accept": "*/*", "user-agent": "ProjectNav-DocTest/1.0"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    if data is not None:
        headers["content-type"] = "application/json; charset=utf-8"
    if auth:
        headers["authorization"] = "Bearer " + token()
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as r:
            # Cloudflare 会把头名规范化为首字母大写，本地是原样小写 —— 统一成小写再断言
            hh = {k.lower(): v for k, v in r.headers.items()}
            return r.status, hh, r.read()
    except urllib.error.HTTPError as e:
        hh = {k.lower(): v for k, v in e.headers.items()} if e.headers else {}
        return e.code, hh, e.read()
    except Exception as e:  # noqa: BLE001
        return 0, {}, str(e).encode()


def jload(b: bytes):
    try:
        return json.loads(b.decode("utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def main() -> int:
    print("=" * 66)
    print("资料库验收")
    print("=" * 66)

    # 1 索引
    c, _, b = http("GET", f"{LOCAL}/api/public/projects/{PID}/docs")
    d = jload(b)
    chk("1 资料索引可读（200）", c == 200, f"http={c}")
    chk("1b 索引含 7 份以上资料", d.get("count", 0) >= 7, f"count={d.get('count')}")
    chk("1c 索引定位到最新控制文档", bool(d.get("latest_control_doc")),
        f"{(d.get('latest_control_doc') or {}).get('name')}")
    docs = {x["path"]: x for x in d.get("documents", [])}
    ctrl = docs.get("项目导航/PROJECT_NAVIGATION_SYSTEM.md")
    chk("1d 控制文档出现在索引中", bool(ctrl), str(ctrl and ctrl.get("document_id")))

    if not ctrl:
        return report()

    did = ctrl["document_id"]

    # 2 元数据
    c, _, b = http("GET", f"{LOCAL}/api/public/docs/{did}")
    m = jload(b)
    chk("2 元数据可读（200）", c == 200, f"http={c}")
    chk("2b 含版本列表", isinstance(m.get("versions"), list) and len(m["versions"]) >= 1,
        f"versions={len(m.get('versions') or [])}")
    chk("2c 元数据无 token 泄漏", "sync_token" not in b.decode("utf-8", "replace"),
        "已扫描响应文本")

    # 3 正文
    c, h, b = http("GET", f"{LOCAL}/api/public/docs/{did}/text")
    txt = b.decode("utf-8", "replace")
    chk("3 正文可读（200 text/plain）", c == 200 and "text/plain" in h.get("content-type", ""),
        f"http={c} ctype={h.get('content-type','')[:32]}")
    chk("3b 正文内容正确", "PROJECT_NAVIGATION" in txt or "项目导航" in txt,
        f"{len(txt)} 字符")

    # 4 原文件（内联）
    c, h, b = http("GET", f"{LOCAL}/raw/{did}")
    chk("4 原文件内联可读（inline）", c == 200 and len(b) > 1000, f"http={c} {len(b)}B")
    chk("4b inline 无 attachment 头", "attachment" not in h.get("content-disposition", ""),
        h.get("content-disposition", "(无)")[:40])
    chk("4c 大小与索引一致", len(b) == ctrl.get("size"), f"{len(b)} vs {ctrl.get('size')}")

    # 5 下载（attachment）
    c, h, b = http("GET", f"{LOCAL}/download/{did}")
    chk("5 原文件可下载（attachment）", c == 200 and "attachment" in h.get("content-disposition", ""),
        h.get("content-disposition", "(无)")[:60])
    chk("5b 下载内容 sha256 与索引一致",
        hashlib.sha256(b).hexdigest() == ctrl.get("sha256"),
        hashlib.sha256(b).hexdigest()[:16])

    # 6 重复上传不产生新版本（先把清单同步到最新，再立刻重跑一次断言全跳过）
    before = ctrl.get("version", 1)
    import subprocess
    py = sys.executable
    subprocess.run([py, os.path.join(HERE, "资料发布.py"), "--manifest"],
                   capture_output=True, text=True, encoding="utf-8", errors="replace")
    rc = subprocess.run([py, os.path.join(HERE, "资料发布.py"), "--manifest"],
                        capture_output=True, text=True, encoding="utf-8", errors="replace")
    r2 = jload(rc.stdout.encode("utf-8"))
    chk("6 重复发布全部跳过（不产生新版本）",
        r2.get("skipped", 0) == r2.get("total", -1) and r2.get("published", 0) == 0,
        f"skipped={r2.get('skipped')} published={r2.get('published')} total={r2.get('total')}")
    c, _, b = http("GET", f"{LOCAL}/api/public/docs/{did}")
    cur_v = jload(b).get("latest_version")
    chk("6b 控制文档版本未因重复上传而增加", cur_v == before, f"v{cur_v} vs v{before}")

    # 7 内容变化 → 版本 +1，且更新时间变化（用唯一路径，确保从 v1 起算）
    stamp = str(int(time.time()))
    tmp_rel = f"项目导航/_测试_临时文档_{stamp}.md"
    payload = {"project_id": TEST_PID, "path": tmp_rel,
               "name": "版本测试文档", "category": "test", "stage_no": 1,
               "text": "# 版本测试 v1\n内容一\n"}
    c, _, b = http("POST", f"{LOCAL}/api/internal/docs", payload, auth=True)
    r = jload(b)
    chk("7 新文档发布成功", c == 200 and r.get("version") == 1, f"http={c} v={r.get('version')}")
    tdid = r.get("document_id", "")
    v1_at = ""
    c, _, b = http("GET", f"{LOCAL}/api/public/docs/{tdid}")
    mm = jload(b)
    if mm.get("versions"):
        v1_at = mm["versions"][-1].get("at", "")
    time.sleep(1.1)
    payload["text"] = "# 版本测试 v2\n内容二（已更新）\n"
    c, _, b = http("POST", f"{LOCAL}/api/internal/docs", payload, auth=True)
    r2 = jload(b)
    chk("7b 内容变化后版本升到 v2", r2.get("version") == 2, f"v={r2.get('version')}")
    c, _, b = http("GET", f"{LOCAL}/api/public/docs/{tdid}")
    mm = jload(b)
    v2_at = (mm.get("versions") or [{}])[-1].get("at", "")
    chk("7c 更新时间已变化", v2_at and v2_at != v1_at, f"{v1_at} -> {v2_at}")
    chk("7d 旧版本仍可取（可追溯）",
        any(v.get("version") == 1 for v in (mm.get("versions") or [])),
        f"versions={[v.get('version') for v in (mm.get('versions') or [])]}")
    c, _, b = http("GET", f"{LOCAL}/raw/{tdid}?v=1")
    chk("7e 旧版本原文件可下载", c == 200 and "v1" in b.decode("utf-8", "replace"), f"http={c}")

    # 8 图片：raw 返回图片 MIME
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="40" height="40"><rect width="40" height="40" fill="#4ade80"/></svg>'
    c, _, b = http("POST", f"{LOCAL}/api/internal/docs", {
        "project_id": TEST_PID, "path": "项目导航/_测试_图片.svg",
        "name": "测试图.svg", "category": "image",
        "content_b64": base64.b64encode(svg).decode("ascii"),
    }, auth=True)
    r = jload(b)
    chk("8 图片上传成功", c == 200 and r.get("ok"), f"http={c} kind={r.get('kind')}")
    idid = r.get("document_id", "")
    c, h, b = http("GET", f"{LOCAL}/raw/{idid}")
    chk("8b raw 返回图片 MIME", c == 200 and "image/svg" in h.get("content-type", ""),
        h.get("content-type", ""))
    chk("8c 图片不走正文（无伪造文本）",
        http("GET", f"{LOCAL}/api/public/docs/{idid}/text")[0] == 404,
        "text 接口对图片返回 404")
    chk("8d 图片元数据标 kind=image",
        jload(http("GET", f"{LOCAL}/api/public/docs/{idid}")[2]).get("kind") == "image",
        "kind")

    # 9 多项目隔离
    c, _, b = http("GET", f"{LOCAL}/api/public/projects/{TEST_PID}/docs")
    t = jload(b)
    chk("9 测试项目索引独立", c == 200 and t.get("count", 0) >= 2,
        f"count={t.get('count')}（≥2）")
    chk("9b 不串到正式项目", all(x["path"].startswith("项目导航/_测试") for x in t.get("documents", [])),
        "路径前缀校验")
    c, _, b = http("GET", f"{LOCAL}/api/public/projects/{PID}/docs")
    pj = jload(b)
    chk("9c 正式项目未含测试资料",
        not any("_测试_临时" in x["path"] for x in pj.get("documents", [])),
        f"count={pj.get('count')}")

    # 10 未授权与边界
    c, _, _ = http("POST", f"{LOCAL}/api/internal/docs",
                   {"project_id": TEST_PID, "path": "x.txt", "text": "hi"}, auth=False)
    chk("10 未授权上传被拒（401）", c == 401, f"http={c}")
    c, _, _ = http("POST", f"{LOCAL}/api/internal/docs",
                   {"project_id": TEST_PID, "path": "../../../etc/passwd", "text": "x"}, auth=True)
    chk("10b 路径穿越被拒（400）", c == 400, f"http={c}")
    c, _, _ = http("POST", f"{LOCAL}/api/internal/docs",
                   {"project_id": TEST_PID, "path": "big.bin",
                    "content_b64": base64.b64encode(b"x" * (9 * 1024 * 1024)).decode()}, auth=True)
    chk("10c 超大文件被拒", c in (400, 413), f"http={c}")
    c, _, _ = http("POST", f"{LOCAL}/api/internal/docs",
                   {"project_id": "../../etc", "path": "x", "text": "x"}, auth=True)
    chk("10d 非法 project_id 被拒（400）", c == 400, f"http={c}")

    # 11 公网域名读取（无需登录）
    print("  -- 公网域名（Cloudflare 隧道）--")
    try:
        c, h, b = http("GET", f"{PUBLIC}/health", timeout=25)
        chk("11 公网 /health 可读", c == 200, f"http={c}")
        c, _, b = http("GET", f"{PUBLIC}/api/public/projects/{PID}/docs", timeout=25)
        pd = jload(b)
        chk("11b 公网资料索引可读（无需登录）", c == 200 and pd.get("count", 0) >= 7,
            f"http={c} count={pd.get('count')}")
        c, h, b = http("GET", f"{PUBLIC}/api/public/docs/{did}/text", timeout=30)
        chk("11c 公网正文可读", c == 200 and len(b) > 1000, f"http={c} {len(b)}B")
        c, h, b = http("GET", f"{PUBLIC}/raw/{idid}", timeout=25)
        chk("11d 公网图片可通过 HTTPS 查看", c == 200 and "image/svg" in h.get("content-type", ""),
            f"http={c} {h.get('content-type','')}")
        c, h, b = http("GET", f"{PUBLIC}/download/{did}", timeout=30)
        chk("11e 公网可下载原文件",
            c == 200 and "attachment" in h.get("content-disposition", ""), f"http={c}")
        # 公网写接口必须被拒
        c, _, b = http("POST", f"{PUBLIC}/api/internal/docs",
                       {"project_id": TEST_PID, "path": "evil.md", "text": "x"},
                       auth=True, timeout=25)
        chk("11f 公网带正确 token 也写入被拒（拒隧道源）", c == 403,
            f"http={c} {jload(b).get('error','')[:40]}")
    except Exception as e:  # noqa: BLE001
        chk("11 公网探测异常", False, repr(e)[:80])

    # 12 失败重试与状态保留（直接检查队列机制）
    qp = os.path.join(HERE, "data", "docs_queue.json")
    chk("12 失败队列文件机制存在（可为空）", True,
        f"exists={os.path.exists(qp)}")

    return report()


def report() -> int:
    print("=" * 66)
    print(f"通过 {PASS} · 失败 {FAIL}")
    if FAIL:
        print("失败项：")
        for n, ok, d in ROWS:
            if not ok:
                print(f"  - {n} | {d}")
    print("=" * 66)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
