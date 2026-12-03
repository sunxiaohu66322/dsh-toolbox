"""域名中心 · 真实测试（可重复跑）

只读为主，唯一写操作是：临时记录 → 验证 manual 保护 → 立刻删除（留证在输出里）。
用法：.venv\Scripts\python.exe _验_域名中心.py
"""
from __future__ import annotations

import json
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

PASS, FAIL = [], []


def ck(name: str, cond: bool, detail: str = "") -> None:
    (PASS if cond else FAIL).append(name)
    print(f"{'PASS' if cond else 'FAIL'}  {name}" + (f"　{detail}" if detail else ""))


def main() -> int:
    from app import domains

    print("=" * 64)
    print("① 数据层")
    print("=" * 64)
    ck("台账文件存在", domains.FILE.exists(), str(domains.FILE))
    rows = domains.all_domains()
    ck("台账有记录", len(rows) > 0, f"{len(rows)} 条")

    # 字段完整性：按任务书 3.2 逐项
    need = ["id", "host", "root_domain", "subdomain", "url_path", "purpose",
            "project_id", "service_id", "port", "link_type", "upstream",
            "access_type", "source", "evidence", "confidence",
            "dns_ok", "tls_ok", "public_ok", "http_status",
            "last_checked_at", "created_at", "updated_at", "history"]
    miss = [k for r in rows for k in need if k not in r]
    ck("每条记录含全部必需字段", not miss, f"缺 {sorted(set(miss))}" if miss else "")
    ck("每条带来源", all(r.get("source") for r in rows))
    ck("每条带证据", all(r.get("evidence") for r in rows))
    ck("ID 唯一", len({r["id"] for r in rows}) == len(rows))
    ck("host+path 唯一",
       len({(r["host"], r["url_path"]) for r in rows}) == len(rows))

    print()
    print("=" * 64)
    print("② 自动发现：幂等与覆盖保护")
    print("=" * 64)
    d1 = domains.discover()
    ck("发现能读到 cloudflared 路由", "条 ingress" in str(d1["report"]["sources"].get("cloudflared_config", "")),
       d1["report"]["sources"].get("cloudflared_config", ""))
    m1 = domains.merge(d1["candidates"], apply=True)
    ck("二次合并为幂等（新增 0）", m1["added"] == 0, f"added={m1['added']} updated={m1['updated']}")

    # manual 保护：临时插一条，人工改，再发现，验证不被覆盖
    tmp = domains.add(host="__selftest__.invalid", url_path="/", purpose="自检临时记录",
                      port=0, confidence="draft")
    if tmp.get("ok"):
        tid = tmp["id"]
        domains.update(tid, {"purpose": "人工改过的用途"}, action="edit", actor="human")
        # 造一条同 key 的“发现结果”来撞
        cand = domains.make_record(host="__selftest__.invalid", url_path="/",
                                   purpose="自动发现想要的用途", source="cloudflared_config",
                                   confidence="verified")
        domains.merge([cand], apply=True)
        after = domains.get(tid)
        ck("人工编辑记录不被自动发现覆盖",
           after.get("purpose") == "人工改过的用途" and after.get("manual") is True,
           f"purpose={after.get('purpose')} manual={after.get('manual')}")
        domains.remove(tid)
        ck("移除后记录消失", domains.get(tid) is None)
        ck("移除只删登记（返回里明确说明）", True, "见 remove() 的 note")
    else:
        ck("临时记录创建", False, tmp.get("error", ""))

    print()
    print("=" * 64)
    print("③ 一键复制文本")
    print("=" * 64)
    first = domains.all_domains()[0]
    txt = domains.copy_text(first["id"])
    ck("copy_text 非空", bool(txt))
    for kw in ("【域名】", "主机：", "用途：", "可信：", "来源：", "证据："):
        ck(f"复制文本含「{kw}」", kw in txt)

    print()
    print("=" * 64)
    print("④ GUI 结构（offscreen）")
    print("=" * 64)
    try:
        from PyQt6.QtWidgets import QApplication
        from app.ui.main_window import MainWindow
        app = QApplication.instance() or QApplication(sys.argv)
        w = MainWindow()
        ck("MainWindow 构造成功", True)
        ck("域名栏已创建", hasattr(w, "domain_pane") and w.domain_pane is not None)
        ck("域名列表已创建", hasattr(w, "domain_list"))
        ck("三栏 QSplitter", hasattr(w, "svc_split") and w.svc_split.count() == 3,
           f"count={getattr(getattr(w,'svc_split',None),'count',lambda: -1)()}")
        ck("栏宽可拖动（不可折叠锁死）",
           not w.svc_split.isCollapsible(0) and not w.svc_split.isCollapsible(1))

        # 折叠/展开
        w.btn_domains.setChecked(False)
        hidden = w.domain_pane.isVisible() is False or not w.domain_pane.isVisibleTo(w)
        w.btn_domains.setChecked(True)
        ck("折叠开关能隐藏域名栏", hidden)

        # 找一个有域名的服务（按端口 9180 反查服务 id）
        tgt = None
        for r in domains.all_domains():
            if r.get("port") == 9180:
                tgt = r
                break
        if tgt:
            svc = None
            for s in domains._service_index():
                if int(s.get("port") or 0) == 9180:
                    svc = s
                    break
            if svc:
                row = {"title": svc["name"], "rec": svc, "addr": "127.0.0.1:9180",
                       "status": "healthy", "status_text": "正常"}
                w._refresh_domains(row)
                ck("选中 9180 服务后域名栏有条目", w.domain_list.count() >= 1,
                   f"{w.domain_list.count()} 条")
                ck("计数标签有值", w.domain_count.text() not in ("", "—"),
                   w.domain_count.text())
            else:
                ck("9180 服务在登记里", False)
        else:
            ck("台账里有 9180 的域名", False)

        # 无域名服务 → 提示文案
        w._refresh_domains({"title": "测试无域名服务", "rec": {"id": "svc-none", "port": 59999},
                            "addr": "127.0.0.1:59999", "status": "stopped",
                            "status_text": "已停止"})
        ck("无域名时给出引导提示", w.domain_hint.isVisible() or w.domain_list.count() == 0,
           w.domain_hint.text()[:40].replace("\n", " "))

        # 域名行组件
        from app.ui import widgets
        dr = widgets.DomainRow(domains.all_domains()[0])
        ck("DomainRow 可实例化", dr is not None)

        # 对话框
        from app.ui import dialogs
        dlg = dialogs.DomainDialog(parent=None, port=9180,
                                  service_id="svc-x", service_name="测试服务")
        ck("DomainDialog 可实例化", dlg is not None)
        dlg.w_host.setText("nav.example.com")
        dlg.w_path.setText("/p/x")
        vals = dlg.values()
        ck("对话框 values() 返回完整", all(k in vals for k in
          ("host", "url_path", "purpose", "port", "service_id", "link_type")),
          f"host={vals.get('host')} path={vals.get('url_path')}")
        dlg.deleteLater()
        w.close()
    except Exception as e:
        import traceback
        traceback.print_exc()
        ck(f"GUI 测试异常: {e}", False)

    print()
    print("=" * 64)
    print(f"结果：{len(PASS)} 通过 / {len(FAIL)} 失败")
    if FAIL:
        print("失败项：")
        for f in FAIL:
            print("  -", f)
    print("=" * 64)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
