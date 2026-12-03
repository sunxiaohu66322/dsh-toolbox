# -*- coding: utf-8 -*-
import sys, io, json
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.path.insert(0, r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\项目导航")
import 导航库 as NL

SAMPLE = """项目名称：DSH 项目导航系统 V3
最终目标：把导航插件做成极简导航仪，用户只输入目标、批准途经点、看 FLOW 图。
成功标准：
1. 主界面四区域，打开即可见当前项目
2. 两个不同对话互不串台
3. FLOW 链接可复制并独立打开
约束条件：不改 DNS，不迁 101，不硬编码项目 ID
禁止事项：不重做已可用的 FLOW 地图

阶段：7 个阶段
1. 前端简化 | 四区域渲染完成 | 20
   任务：删缩略图 / 页签5→2 / 加版本标记
   交付物：taskcenter-client.js
   验收：打开插件只看到四块
2. 会话绑定 | 两对话各显各项目 | 20
3. 目标导入 | 结构化目标书完整落库 | 15
4. FLOW 大图 | 链接可复制可打开 | 15
5. 途经点审批 | 三类判断可用 | 10
6. 日志溯源 | 四态区分完整 | 10
7. 公网同步 | 本机与公网 revision 一致 | 10

阶段依赖：
1 -> 2
2 -> 3, 4
3 -> 5

当前阶段：2
已验证进度：阶段1 完成 100%
阻塞问题：途经点后端无插点接口
待决事项：是否先做 V3 第二批
"""

r = NL.parse_import_text(SAMPLE)
print("=== 任务书第三节 9 类内容 · 逐项核对（结构化判定）===")
st = r["stages"]
rows = [
 ("项目名称",              bool(r["name"]),                    r["name"]),
 ("最终目标",              bool(r["goal"]),                    r["goal"][:40]),
 ("详细目标说明+成功验收标准", bool(r["success_criteria"]),       f"{len(r['success_criteria'])} 字 / {len(r['success_criteria'].splitlines())} 行"),
 ("约束条件",              bool(r["constraints"]),             r["constraints"][:40]),
 ("禁止事项",              bool(r["forbidden_scope"]),         r["forbidden_scope"][:40]),
 ("7~10 阶段及各阶段目标",  len(st) >= 7,                       f"{len(st)} 个阶段"),
 ("阶段依赖关系",           bool(r["dependencies"]),            r["dependencies"]),
 ("每阶段任务",            all(s.get("tasks") for s in st[:1]) and any(s.get("tasks") for s in st), f"{sum(1 for s in st if s.get('tasks'))} 个阶段有"),
 ("每阶段交付物",           any(s.get("deliverables") for s in st), f"{sum(1 for s in st if s.get('deliverables'))} 个阶段有"),
 ("每阶段验收清单",         any(s.get("acceptance") for s in st),  f"{sum(1 for s in st if s.get('acceptance'))} 个阶段有"),
 ("当前阶段",              r["current_stage"] is not None,      f"输入={r['current_stage']}（1 基）→ 存 {r['current_stage']-1 if r['current_stage'] else None}（0 基）"),
 ("已验证进度",            bool(r["progress_note"]),            r["progress_note"][:30]),
 ("阻塞问题",              bool(r["blockers"]),                 r["blockers"]),
 ("待决事项",              bool(r["pending_decisions"]),        r["pending_decisions"]),
]
okcnt = 0
for label, ok, val in rows:
    okcnt += 1 if ok else 0
    print(f"  {'✓' if ok else '✗'}  {label:22} {val}")
print(f"\n  合计 {okcnt}/{len(rows)} 项已落进结构化字段")
print()
print("=== 未识别字段（必须显式报告）===")
print("  unrecognized =", r["unrecognized"] or "（无）")
print("  unsupported_fields =", r["unsupported_fields"] or "（无）")
print()
print("=== warnings ===")
for w in r["warnings"]: print("  ·", w)
print()
print("=== 阶段 1 完整对象（额外字段是否保留）===")
print(" ", json.dumps(st[0], ensure_ascii=False))
print("=== depends_on 分布 ===")
print(" ", [(i+1, s.get("depends_on")) for i, s in enumerate(st)])
