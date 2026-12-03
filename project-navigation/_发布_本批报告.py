# -*- coding: utf-8 -*-
"""发布本批次（第四批：视觉原型 + 职责分离 + V3 登记 + 报告链路）执行报告。"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import 报告 as R  # noqa: E402

BODY = """
### 交付物位置

| 交付物 | 路径 / 地址 |
|:--|:--|
| 方案 A 纵向主线 | `/ui/a`（本机 9180，公网 https://nav.1319766413.lifestyle/ui/a） |
| 方案 B Flow 图谱 | `/ui/b`（同上域名） |
| 前端源码 | `项目导航/web/src/App.jsx`（18.5KB）、`styles.css`（11.7KB） |
| 验收脚本 | `项目导航/web/_验_视觉.mjs`（25 项断言） |
| 截图 | `项目导航/web/_验收/`（A / B / B 展开后 / A 窄屏，共 4 张） |
| V3 交接 | `项目导航/V3_HANDOFF.md`（12 节） |
| 报告发布器 | `项目导航/报告.py` |
| 控制文档 | `项目导航/PROJECT_NAVIGATION_SYSTEM.md` 新增第十五章 |

### 技术选型结论（本机实测，非推测）

- **React Flow（@xyflow/react 12.11.0）已装可用**：`任务图谱/web` 已依赖，本轮用 junction 复用其
  `node_modules`，**零新增依赖下载**，构建 2.4 秒。
- **draw.io / next-ai-draw-io / flowmaker：本机不存在**（Everything 全域搜 `drawio.exe`、`flowmaker*`、
  `next-ai-draw-io` 无结果）。
- **"阿克发 / ACF" 未找到同名工具**；最接近的是 **`archify` 技能**（v2.14，MIT），但它是
  **静态自包含 HTML + 内联 SVG** 的架构图生成器，不能做可展开的交互节点画布，定位不同，故未采用。
  若用户确认"阿克发"即指它，直接用它另出一张架构图页即可，与本原型并列。
- **Xmind 26.2.4171 已安装**：桌面应用，无法嵌网页，只能作为本地另存参考。

### 布局关键实测

Flow 用 **LR** 而非 TB：TB 下 10 个阶段横排约 2200px 宽，`fitView` 被压到 `minZoom=0.25`
（13px 字 → 3px，不可读）；改 LR 后初始 **scale 0.822**、有效字号 **10.7px**、21 个节点全部在可视区内。

### 职责分离（本批次确立）

- **插件** = 本对话局部导航（当前阶段/局部任务/下一步/异常/同步状态/跳总网页入口）。
- **总网页** = 项目全局（锁定目标/总体路线/总体进度/阶段依赖/各对话汇总/历史资料）。
- 现有三页签（资料/暂缓池/同步）属项目级 → V3 迁往 `/ui/`，浮窗只留局部。

### V3 登记

`graph.db` 新增 1 行 `g-nav-v3`：`status=PLANNED`、`stage_no=-1`、`pending=1`。
未建子任务、未改路线图、未改其它任务进度、未改表结构（`integrity_check=ok`）。
登记后同步器 2 秒内把公网快照 r17 → **r18**（实证自动同步在工作）。

### 如实标注的偏差与未完成

1. 任务书写"七个阶段"，**真实路线图是 10 个阶段** —— 原型按真实数据渲染，未伪造 7 个。
2. 插件三页签**视觉未点验**（需 DSH 重启）；本批次只验证了服务端数据链路。
3. 公网 `/ui/*` 本机只能证明"经 Cloudflare 边缘回源成功"，无法自证第三方网络可达；
   建议用手机 4G 打开一次作最终确认。
4. `status='PLANNED'` 不在四值内，只认四值的统计应视为 INBOX，不得计入已完成。
"""

TO = "/ui/a 纵向主线（10 阶段，点开可看验收标准与任务）、/ui/b Flow 图谱（默认只显示目标与阶段）"
URLS = [
    "本机 http://127.0.0.1:9180/ui/a、/ui/b",
    "公网 https://nav.1319766413.lifestyle/ui/a、/ui/b",
]

path = R.write_report(
    slug="visual-prototype",
    title="第四批交付：导航网页视觉原型、职责分离与 V3 登记",
    kind="execution",
    body=BODY,
    goal_version="v2",
    roadmap_version="v2",
    revision=18,
    done=[
        "两种动态网页视觉方案建成（A 纵向主线 / B Flow 图谱），数据全部来自真接口",
        "服务器.py 新增 /ui/* 静态路由（含目录穿越防护）",
        "报告生成与发布器 报告.py（元数据 + 四节 + sha256 + 回读校验）",
        "V3 规划在 graph.db 登记 1 行（PLANNED / stage_no=-1 / pending=1）",
        "控制文档新增第十五章（视觉方案、职责分离、V3 登记、待确认项）",
        "V3_HANDOFF.md（12 节）写入并发布",
    ],
    verified=[
        "视觉原型 25 项真浏览器断言全过（展开/收起/缩放/平移/可读性/无溢出）",
        "/ui 路由 4 条 200、assets 200、目录穿越 404",
        "公网域名 /ui/a、/ui/b、/docs 索引均可访问",
        "自动同步实证：新增 V3 任务后公网快照 r17 → r18",
        "公开资料 22 份，新增 7 份（V3 交接、报告器、前端、验收脚本、2 张截图）",
        "graph.db integrity_check = ok，未改表结构",
    ],
    pending=[
        "插件三页签视觉点验（需 DSH 重启窗口）",
        "两种方案由人眼比较后选定正式界面",
        "公网 /ui/* 的第三方网络确认（建议手机 4G）",
        "\"七个阶段\" vs 真实 10 个阶段的差异待用户裁定",
    ],
    next_steps=[
        "重启 DSH 点验插件三页签，并把阶段 3 置 100%",
        "按职责分离改造插件：浮窗只留本对话局部导航 + 跳总网页入口",
        "在 /ui/ 增加\"对话→项目绑定\"汇总视图（数据已在 session_bind）",
        "修保护器抖动与放行覆盖两个缺陷，再考虑从观察模式转拦截",
    ],
)

print("写入:", path, os.path.getsize(path), "字节")

res = R.publish_report(path, name="第四批交付报告（视觉原型 + V3 登记）",
                       note="方案地址、技术选型、实测数据、未完成项", stage_no=2)
print("发布:", json.dumps(res, ensure_ascii=False)[:900])

if res.get("ok"):
    v = R.verify_public(path)
    print("回读校验:", json.dumps(v, ensure_ascii=False)[:500])

