# -*- coding: utf-8 -*-
"""_测试_服务器安全.py —— 公共状态服务器的安全与一致性验收

对应任务书§6 安全要求、§11 验收第 7/10/13/14/16/17 条。
每项都真发 HTTP，不看代码猜结论。
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.environ.get("NAV_BASE", "http://127.0.0.1:9180")
CFG = os.path.join(HERE, "配置.json")

PASS, FAIL, SKIP = [], [], []


def req(path, method="GET", body=None, token=None, headers=None, timeout=10):
    h = {"user-agent": "nav-selftest/1.0"}
    data = None
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        h["content-type"] = "application/json"
    if token:
        h["authorization"] = "Bearer " + token
    h.update(headers or {})
    r = urllib.request.Request(BASE + path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)
    except (urllib.error.URLError, OSError) as e:
        return 0, str(e).encode(), {}


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(f"{'PASS' if cond else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))


def main() -> int:
    if not os.path.exists(CFG):
        print("缺 配置.json，先启动一次 服务器.py")
        return 2
    with open(CFG, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    token = cfg.get("sync_token", "")

    print(f"目标服务器: {BASE}\n")

    # ── 1 健康检查 ────────────────────────────────────────────────────
    st, body, _ = req("/health")
    check("1 健康检查 200", st == 200 and b'"ok": true' in body.replace(b'":true', b'": true'), f"http={st}")

    # ── 2 无 token 上传被拒 ──────────────────────────────────────────
    st, body, _ = req("/api/internal/sync", "POST", {"id": "p-test", "revision": 1})
    check("2 无 token 上传 → 401", st == 401, f"http={st}")

    # ── 3 错 token 被拒 ─────────────────────────────────────────────
    st, body, _ = req("/api/internal/sync", "POST", {"id": "p-test", "revision": 1},
                      token="deadbeef" * 8)
    check("3 错误 token → 401", st == 401, f"http={st}")

    # ── 4 非法 project_id 被拒 ──────────────────────────────────────
    st, body, _ = req("/api/internal/sync", "POST",
                      {"id": "../../etc/passwd", "revision": 9}, token=token)
    check("4 非法 project_id（穿越）→ 400", st == 400, f"http={st}")

    # ── 5 超大请求体被拒 ────────────────────────────────────────────
    big = b'{"id":"p-test","revision":1,"pad":"' + b"A" * (520 * 1024) + b'"}'
    st, body, _ = req("/api/internal/sync", "POST", big, token=token)
    check("5 超大请求体 → 413", st == 413, f"http={st}")

    # ── 6 旧版本不能覆盖新版本 ──────────────────────────────────────
    idx_st, idx_body, _ = req("/api/public/projects")
    projects = json.loads(idx_body).get("projects", []) if idx_st == 200 else []
    if projects:
        pid = projects[0]["id"]
        cur = projects[0]["revision"]
        old = max(1, int(cur) - 1)
        st, body, _ = req("/api/internal/sync", "POST",
                          {"id": pid, "revision": old, "goal": "旧数据试图覆盖"}, token=token)
        ok = st == 409
        check("6 旧版本覆盖新版本 → 409", ok, f"http={st} local={old} server={cur}")
        # 6b 服务端数据没被污染
        st2, b2, _ = req(f"/api/public/projects/{pid}")
        d2 = json.loads(b2) if st2 == 200 else {}
        check("6b 旧数据未污染服务端", d2.get("revision") == cur
              and "旧数据试图覆盖" not in str(d2.get("goal", "")),
              f"server_rev={d2.get('revision')}")
        # 6c 等同修订号但内容不同 → 409
        st, body, _ = req("/api/internal/sync", "POST",
                          {"id": pid, "revision": cur, "goal": "同号不同内容"}, token=token)
        check("6c 同修订号不同内容 → 409", st == 409, f"http={st}")
    else:
        FAIL.append("6 旧版本覆盖（无公开项目，无法测）")
        print("FAIL  6 无公开项目，无法测版本冲突")

    # ── 7 公开接口不泄密 ────────────────────────────────────────────
    leaked = []
    for p in ("/api/public/projects", f"/api/public/projects/{projects[0]['id']}" if projects else None):
        if not p:
            continue
        st, body, _ = req(p)
        txt = body.decode("utf-8", "ignore")
        for bad in (token[:16], "sync_token", "session_id", "C:\\", "G:\\", "DSHHome"):
            if bad and bad in txt:
                leaked.append((p, bad))
    check("7 公开接口无密钥/内部路径泄漏", not leaked, f"泄漏={leaked}")

    # ── 8 公开页面可无登录访问 ──────────────────────────────────────
    st, body, hdrs = req("/")
    check("8 首页可匿名访问", st == 200 and b"<!doctype html>" in body.lower(), f"http={st}")
    if projects:
        slug = projects[0].get("slug") or projects[0]["id"]
        st2, b2, _ = req(f"/p/{slug}")
        check("8b 项目页可匿名访问", st2 == 200, f"http={st2} slug={slug}")

    # ── 9 路径穿越在公开侧无效 ──────────────────────────────────────
    from urllib.parse import quote
    for path in ("/p/../../配置.json", "/p/..%2F..%2F配置.json", "/api/public/projects/..%2F.."):
        st, body, _ = req(quote(path, safe="/%"))
        txt = body.decode("utf-8", "ignore")
        bad = "sync_token" in txt and "token_hint" not in txt
        check(f"9 路径穿越被挡 {path[:28]}", st in (400, 404) and not bad, f"http={st}")

    # ── 10 安全响应头 ───────────────────────────────────────────────
    st, body, hdrs = req("/health")
    hl = {k.lower(): v for k, v in hdrs.items()}
    check("10 响应头 nosniff", hl.get("x-content-type-options") == "nosniff", str(hl.get("x-content-type-options")))
    check("10b 响应头 no-store", "no-store" in (hl.get("cache-control") or ""), str(hl.get("cache-control")))

    # ── 11 内部状态接口：回环 + token 双闸门 ────────────────────────
    st, body, _ = req("/api/internal/state")
    check("11 内部状态无 token → 401", st == 401, f"http={st}")
    st, body, _ = req("/api/internal/state", token=token)
    ok = st == 200
    txt = body.decode("utf-8", "ignore")
    check("11b 内部状态带 token 可读", ok, f"http={st}")
    check("11c 内部状态不回显完整 token", token[:24] not in txt if token else True)
    # 11d 模拟经隧道来源（带 cf-ray 头）必须被拒
    st, body, _ = req("/api/internal/state", token=token, headers={"cf-ray": "8abc1234-NRT"})
    check("11d 模拟隧道来源 → 403", st == 403, f"http={st}")
    st, body, _ = req("/api/internal/sync", "POST", {"id": "p-test", "revision": 1},
                      token=token, headers={"cf-ray": "8abc1234-NRT"})
    check("11e 隧道来源写入 → 403", st == 403, f"http={st}")

    # ── 12 新鲜度字段可判陈旧 ───────────────────────────────────────
    if projects:
        st, b, _ = req(f"/api/public/projects/{projects[0]['id']}/status")
        d = json.loads(b) if st == 200 else {}
        fr = d.get("freshness") or {}
        check("12 status 带 freshness（stale 可判）", "stale" in fr, json.dumps(fr, ensure_ascii=False))

    # ── 13 限流（真打满窗口）────────────────────────────────────────
    # 注意：/health 刻意不限流（监控探活要一直可用），所以必须打受限流的公开读路径
    hit429 = False
    for _ in range(300):
        st, _, _ = req("/api/public/projects", timeout=5)
        if st == 429:
            hit429 = True
            break
    check("13 公开读限流生效（429）", hit429, "300 次内触发" if hit429 else "未触发")
    # 13b 限流后健康检查仍可用（监控不能被限流打死）
    st, _, _ = req("/health", timeout=5)
    check("13b 限流期间 /health 仍 200", st == 200, f"http={st}")

    # ── 汇总 ────────────────────────────────────────────────────────
    print("\n" + "=" * 56)
    print(f"通过 {len(PASS)} · 失败 {len(FAIL)}")
    if FAIL:
        print("失败项：")
        for f in FAIL:
            print("  -", f)
    print("=" * 56)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
