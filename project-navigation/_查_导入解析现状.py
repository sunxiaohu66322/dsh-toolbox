# -*- coding: utf-8 -*-
import json, sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.path.insert(0, r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\项目导航")
import 导航库 as NL

# 一份"任务书式"的完整目标书：包含任务书第三节要求的全部 9 类内容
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
print("=== 解析结果（现状）===")
for k in ("name", "goal", "success_criteria", "forbidden_scope"):
    v = r.get(k) or ""
    print(f"  {k:20} = {v[:60]!r}{'…' if len(v) > 60 else ''}")
print(f"  stages               = {len(r['stages'])} 个")
for s in r["stages"]:
    print(f"      {s}")
print()
print("=== warnings ===")
for w in r.get("warnings", []):
    print("  ·", w)
print()
print("=== 丢失字段检查（任务书要求 vs 实际）===")
checks = {
    "阶段依赖关系": "阶段依赖",
    "每阶段任务": "任务：",
    "每阶段交付物": "交付物",
    "每阶段验收清单": "验收：",
    "当前阶段": "当前阶段",
    "已验证进度": "已验证进度",
    "阻塞问题": "阻塞问题",
    "待决事项": "待决事项",
}
blob = json.dumps(r, ensure_ascii=False)
for label, probe in checks.items():
    got = probe in blob
    print(f"  {'✓' if got else '✗ 丢失'}  {label}")
