# -*- coding: utf-8 -*-
"""生成「资产 ↔ 服务」对照表：data\\assets\\svc_map.json + 一份人看的 md/csv。

跑法（在 本地服务控制中心 目录）：
    .venv\\Scripts\\python.exe _建映射.py
    .venv\\Scripts\\python.exe _建映射.py --all     # 连「只有弱名称重合」的也打出来看
"""
import csv
import json
import sys

sys.path.insert(0, __file__.rsplit("\\", 1)[0])

from app import assets as A          # noqa: E402
from app import svcmap as M          # noqa: E402
from app import store                # noqa: E402
from app.paths import APP_DIR        # noqa: E402


def live_listeners() -> dict:
    out = {}
    try:
        import psutil
        for c in psutil.net_connections(kind="inet"):
            if c.status == psutil.CONN_LISTEN and c.laddr and c.pid:
                out.setdefault(c.laddr.port, c.pid)
    except Exception as e:
        print("监听表读不到（映射仍会只用计划任务与登记路径）：", e)
    return out


def main() -> int:
    a_data = A.load()
    assets = a_data.get("assets") or []
    services = store.load_registry()
    live = live_listeners()
    print(f"资产 {len(assets)} 条 · 服务 {len(services)} 条 · 在听端口 {len(live)} 个")

    data = M.build(assets, services, live, only_high_mid="--all" not in sys.argv)
    M.save_map(data)
    st = data["stats"]
    print("=" * 60)
    print(f"候选对照 {st['links']} 条：高 {st['high']} · 中 {st['mid']} · 低 {st.get('low', 0)}")
    print(f"涉及的资产 {st['assets_hit']} / {st['assets_total']} 条；"
          f"服务侧有真实路径证据 {st['services_with_path_proof']} / {st['services_total']} 条")
    print(f"被剔除 {st['dropped']} 条（主机不同 / 只有弱名称重合）")

    svc_by_id = {str(s.get("id") or s.get("port")): s for s in services}
    ast_by_id = {str(a.get("id")): a for a in assets}

    # 人看的表
    md = ["# 资产 ↔ 服务 对照表", "",
          f"生成时间：{data['generated_text']}　｜　资产 {st['assets_total']} 条　服务 {st['services_total']} 条",
          "", "依据说明：`path` 服务真实 exe/工作目录与资产路径包含（强）；`port` 资产文字里写着该端口（强）；"
          "`name` 名称实义词重合（中/弱）。主机不同（101 资产 vs 本机服务）一律剔除，不硬凑。", ""]
    if not data["links"]:
        md.append("_没有高/中置信度的候选。_")
    else:
        md += ["| 置信 | 分 | 资产 | 服务 | 端口 | 依据 |", "|:--|--:|:--|:--|--:|:--|"]
        for l in data["links"]:
            a = ast_by_id.get(l["asset_id"], {})
            md.append("| {c} | {s} | {aid} {an} | {sn} | {p} | {ev} |".format(
                c=l["confidence"], s=l["score"], aid=l["asset_id"],
                an=(a.get("cn_name") or a.get("name") or "")[:26],
                sn=(l["service_name"] or "")[:26], p=l.get("port") or "",
                ev="；".join(e["detail"][:60] for e in l["evidence"])))
    if data["dropped"]:
        md += ["", "## 被剔除的（不当作对照，只留痕）", ""]
        for d in data["dropped"][:80]:
            a = ast_by_id.get(d["asset_id"], {})
            s = svc_by_id.get(d["service_id"], {})
            md.append(f"- {d['asset_id']} {a.get('name','')[:20]} × {s.get('name','')[:22]}"
                      f"（{s.get('port','')}）：{d['why']}")
    out_md = APP_DIR / "docs" / "资产-服务对照表.md"
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text("\n".join(md), encoding="utf-8")

    out_csv = APP_DIR / "docs" / "资产-服务对照表.csv"
    with open(out_csv, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["置信", "分数", "资产ID", "资产名", "服务ID", "服务名", "端口", "依据"])
        for l in data["links"]:
            a = ast_by_id.get(l["asset_id"], {})
            w.writerow([l["confidence"], l["score"], l["asset_id"],
                        a.get("cn_name") or a.get("name") or "", l["service_id"],
                        l["service_name"], l.get("port") or "",
                        "；".join(e["detail"] for e in l["evidence"])])

    print(f"已写：{M.MAP_PATH}")
    print(f"已写：{out_md}")
    print(f"已写：{out_csv}")
    print("-" * 60)
    for l in data["links"][:40]:
        a = ast_by_id.get(l["asset_id"], {})
        print(f"  [{l['confidence']:4}] {l['asset_id']} {(a.get('cn_name') or a.get('name') or '')[:22]:22}"
              f" <-> {l.get('port')} {l['service_name'][:24]}  "
              f"({l['evidence'][0]['detail'][:44]})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
