# -*- coding: utf-8 -*-
"""通过 ego 的 CDP(9224) 打开公网分享插件的 popup 页，抓真实渲染 + 网络请求 + 控制台错误。"""
import json, sys, time
from playwright.sync_api import sync_playwright

EXT_ID = "oieogbfbchcfhlgcifnceobgalcdedfo"
URL = f"chrome-extension://{EXT_ID}/popup.html"
OUT = r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\项目导航\logs\_diag_popup.json"

net = []
console = []


def main():
    with sync_playwright() as p:
        b = p.chromium.connect_over_cdp("http://127.0.0.1:9224")
        print(f"[ok] connected, contexts={len(b.contexts)}")
        ctx = b.contexts[0] if b.contexts else b.new_context()
        page = ctx.new_page()

        page.on("request", lambda r: net.append({"phase": "req", "method": r.method, "url": r.url}))
        page.on("response", lambda r: net.append({"phase": "res", "status": r.status, "url": r.url}))
        page.on("requestfailed", lambda r: net.append({"phase": "FAIL", "url": r.url,
                                                       "err": (r.failure or "")}))
        page.on("console", lambda m: console.append({"type": m.type, "text": m.text[:500]}))
        page.on("pageerror", lambda e: console.append({"type": "pageerror", "text": str(e)[:800]}))

        try:
            page.goto(URL, wait_until="domcontentloaded", timeout=20000)
        except Exception as e:
            print("[ERR] goto:", e)
            return

        time.sleep(4)  # 等 popup 里的自动 fetch 完成

        info = {"url": URL}
        try:
            info["foot"] = page.inner_text("#foot") if page.query_selector("#foot") else None
        except Exception as e:
            info["foot_err"] = str(e)
        try:
            info["body_text"] = page.inner_text("body")[:1500]
        except Exception as e:
            info["body_err"] = str(e)

        # 直接在页面上下文里探一次 9199
        try:
            info["probe9199"] = page.evaluate("""async () => {
                try {
                    const r = await fetch('http://127.0.0.1:9199/api/ping');
                    const t = await r.text();
                    return {ok: r.ok, status: r.status, body: t.slice(0,200)};
                } catch (e) {
                    return {ok:false, error: String(e)};
                }
            }""")
        except Exception as e:
            info["probe_err"] = str(e)

        # 扩展运行时信息
        try:
            info["has_chrome_tabs"] = page.evaluate("() => typeof chrome !== 'undefined' && !!chrome.tabs")
            info["ext_id_runtime"] = page.evaluate("() => (chrome && chrome.runtime && chrome.runtime.id) || null")
        except Exception as e:
            info["runtime_err"] = str(e)

        info["network"] = net
        info["console"] = console

        shot = r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\项目导航\logs\_diag_popup.png"
        try:
            page.screenshot(path=shot, full_page=True)
            info["shot"] = shot
        except Exception as e:
            info["shot_err"] = str(e)

        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(info, f, ensure_ascii=False, indent=2)

        print(json.dumps({k: v for k, v in info.items() if k in ("foot", "probe9199", "has_chrome_tabs", "ext_id_runtime")},
                         ensure_ascii=False, indent=2))
        print("\n--- network (9199 相关) ---")
        for n in net:
            if "9199" in n.get("url", "") or n["phase"] == "FAIL":
                print(n)
        print("\n--- console ---")
        for c in console[:20]:
            print(c)
        try:
            page.close()
        except Exception:
            pass


if __name__ == "__main__":
    main()
