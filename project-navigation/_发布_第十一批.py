# -*- coding: utf-8 -*-
"""第十一批：FLOW 右侧地图接入 + 插件对话隔离修复。发布后回读校验。"""
import sys, os, json, sqlite3
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import 报告 as R, 资料发布 as PUB

PID = "p-b0e5dcc0"
db = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "任务图谱", "graph.db"))
c = sqlite3.connect("file:" + db + "?mode=ro", uri=True)
row = c.execute("SELECT revision,overall,current_stage,goal_version,roadmap_version,updated_at FROM projects WHERE id=?", (PID,)).fetchone()
c.close()
rev, overall, stage, gv, rv, upd = row
print("库内当前:", rev, overall, stage, gv, rv, upd)

body = f"""
本轮任务：让 FLOW 地图成为 DSH 右侧的默认展示内容；修复进度插件的对话隔离。
本轮起点基线 revision = {rev}（goal {gv} / roadmap {rv}）。

## 一、改了什么（三个文件 + 一次前端构建，全部先备份）

| 文件 | 改动 | 备份 |
|:--|:--|:--|
| `web/src/App.jsx` | 项目身份从硬编码改成读 `?project=`；切视图保留该参数 | `App.jsx.bak-projectparam-20261025-182418` |
| `client/taskcenter-client.js` | ① 新增右侧「项目地图」页签（iframe 嵌 `/ui/b`）② 去掉三处跨对话回退 ③ 已绑定时不列别的项目 | `taskcenter-client.js.bak-isolation-20261025-182418` |
| `web/dist/*` | `npm run build` 重新构建（198 modules，2.76s） | 旧 `index-D4WwtZya.js` 仍在 |

**没有改**：后端任何接口（`/api/nav/session` 本来就是对的）、正式目标、十阶段路线、数据库结构、
同步机制、9134、隧道、DNS、101。没有新建第二套数据库。

## 二、第一项：FLOW 能在右侧竖长区域打开

走的是 DSH 自带的 `sidebarRightTabs`（与同机已装并验证可用的 `dsh-memoir` 完全同款写法）：

```
sidebarRightTabs.register({{ id:'dsh-taskcenter-flow', keepMounted:false, title, guide }})
slots.register('sidebar.right.pane.tab',       内容 = FlowPane)
slots.register('sidebar.right.pane.tab.title', 标题 = 项目地图)
```

**FlowPane 的取数逻辑**：拿本对话 `session_id` → `GET /api/taskcenter/nav/session?sid=`
→ 取回该项目 id → `iframe src = http://127.0.0.1:9180/ui/b?project=<id>`。

- 项目一变，iframe 的 **React `key` 一变** → 整张 iframe 重建，旧项目内容不可能残留在新对话里。
- 五种状态分别有明确界面：`loading` / `nosid`（取不到会话）/ `unbound`（未绑定）/
  `ok`（出地图）/ `err`（读取失败，带「重试」按钮）。
- 面板注册任何一步失败都整体回滚，浮窗与输入框按钮照常工作 —— 可选面板不拖垮插件。
- 加载失败**不会静默退回一段文字并假装成功**，而是显示失败原因与重试入口。

**已知限制（必须写明）**：导航服务 9180 只监听回环地址，因此 iframe 用 `127.0.0.1`。
这意味着**右侧地图只有在本机浏览器/本机 DSH 桌面端才能显示**；从别的机器打开 DSH Web 时，
该面板会加载失败并显示错误（不会显示假内容）。要跨机器访问需另做同源代理，本轮未做。

## 三、第二项：对话隔离修好了三处真实回退

原代码三处会拿"别的对话/别的项目"的数据冒充当前对话：

| 位置 | 原来的写法 | 问题 | 现在 |
|:--|:--|:--|:--|
| `loadNav()` | `sidIn \\|\\| currentSessionIdSafe() \\|\\| lastSid.v` | 取不到 sid 就用**上一个对话**的 | 去掉 `lastSid.v` |
| `tick()` | `(sid ? 匹配项 : null) \\|\\| list[0]` | 未绑定就**自动选第一个项目** | 未绑定直接 return，保持未绑定态 |
| `doBind()` | `currentSessionIdSafe() \\|\\| lastSid.v` | 绑定可能记到**上一个对话**名下 | 只用真 sid，取不到就报错 |

另外：项目选择器原来把 `mine + others`（含其他对话的项目名）全列出来，
现在**已绑定时只列本对话自己那一个**，选择器自动不渲染；只有未绑定时才列候选供一次性绑定。

后端 `/api/nav/session` 本轮**未改**，实测四项行为本来就正确（见 §4 ①–④）。

## 四、实测结果（分实测通过 / 无法验证）

### 实测通过

**①–④ 后端会话隔离四项**
```
无 sid      → ok=false「缺少会话标识（请求必须显式带 sid；不回落到服务进程的会话）」
空 sid      → 同上
未知 sid    → ok=false「该会话尚未绑定项目」+ 4 个候选，不自动选
真实 sid    → ok=true  session-4f57cefc… → DSH 项目导航系统 (p-b0e5dcc0)
```

**⑤–⑦ FLOW 项目参数（headless 真实渲染，非只看 200）**
```
/ui/b?project=p-821a9073  → 页头「换脸与人脸资产系统」/ p-821a9073 / 目标v2·路线图v2·r5 / 整体0.0%
                            「DSH 项目导航系统」出现 0 次，「p-b0e5dcc0」出现 0 次  ← 不串台
/ui/b（无参数）           → 回退「DSH 项目导航系统」/ p-b0e5dcc0
/ui/b?project=../../etc/passwd → 回退主项目（非法值不拼进 API 路径）
/ui/b?project=nope             → 回退主项目
```

**⑧ 构建产物已上线**：`index-0d7Ar3w9.js`（429,189 B）200，`index.html` 已引用它。

### 无法验证（本轮不能宣称通过）

**⑨ DSH 右侧实际渲染出地图** —— 插件 client 改动**只在 DSH 启动时加载**，
必须重启 DSH 才生效。本轮**没有重启**（会中断当前对话）。
重启后由主人打开右侧「项目地图」页签确认；若面板未出现，说明 `sidebarRightTabs`
服务名与本机版本不一致，日志里会有 `右侧项目地图面板注册失败`，届时按该报错定位。

**⑩ 对话 A/B 切换后地图与插件同步切换** —— 同样依赖重启后的人工验证。
可复现步骤：对话 A 绑定项目 A、对话 B 绑定项目 B → 分别在两个对话里打开右侧地图 →
检查 A 只显示 A、B 只显示 B、来回切换不串。

**⑪ 半屏/窄栏下节点是否可读** —— 模型读不了图，需人眼看。

## 五、回滚方法

```
# 前端（改回旧构建即可，旧 js 仍在 dist/）
copy web\\src\\App.jsx.bak-projectparam-20261025-182418 web\\src\\App.jsx
cd web && npm run build

# 插件（整份回滚）
copy client\\taskcenter-client.js.bak-isolation-20261025-182418 client\\taskcenter-client.js
# 然后重启 DSH
```
两处都是纯前端/纯插件改动，**不涉及数据**，回滚后重启即恢复原状。

## 六、未改但记录在案的其它问题（本轮不扩大范围）

- `lastSid` 仍有一处赋值（`InputRightBtn` 的 useEffect），但已无任何读取点，不影响隔离；
  为免误删影响其它逻辑，本轮保留。
- 导航服务 9180 只监听回环，导致右侧地图不能跨机器访问（见 §2 已知限制）。
"""
res = R.write_report(
    slug="batch11-flow-right-pane", title="第十一批：FLOW 右侧地图接入 + 插件对话隔离修复",
    kind="report", body=body,
    goal_version=gv, roadmap_version=rv, revision=rev,
    done=[
        "FLOW 前端项目身份从硬编码改为读 ?project=，非法值与缺省均安全回退",
        "切换 A/B 视图保留 ?project=，不会掉回主项目",
        "插件新增右侧「项目地图」页签（DSH 自带 sidebarRightTabs，iframe 嵌 /ui/b）",
        "iframe 用 React key = 项目 id，项目一变整张重建，旧内容不可能残留",
        "去掉三处跨对话回退：lastSid.v（2 处）、list[0]（1 处）",
        "已绑定时不再列出其他对话的项目名，选择器只在未绑定出现",
        "前端重新构建并上线（index-0d7Ar3w9.js 429,189 B，200）",
        "三处改动全部先备份，回滚方式写入报告",
    ],
    verified=[
        "后端会话隔离四项实测：无sid报错/空sid报错/未知sid给候选不自动选/真sid正确返回 p-b0e5dcc0",
        "headless 渲染 /ui/b?project=p-821a9073 → 换脸与人脸资产系统，导航项目出现 0 次",
        "headless 渲染 /ui/b 无参数 → 回退 DSH 项目导航系统",
        "headless 渲染 非法参数(../..//nope) → 均安全回退主项目",
        "构建产物 index-0d7Ar3w9.js 已被 /ui/b 的 index.html 引用且 200",
    ],
    pending=[
        "DSH 右侧「项目地图」页签实际渲染 —— 需重启 DSH 后人工确认（插件改动只在启动时加载）",
        "两对话隔离切换实测 —— 需重启后按报告步骤人工验证",
        "窄栏下节点可读性 —— 需人眼确认（模型读不了图）",
        "9180 只监听回环，右侧地图不能跨机器访问（需另做同源代理，本轮未做）",
    ],
    next_steps=[
        "主人重启 DSH，打开右侧「项目地图」页签确认地图出现",
        "按报告 §4 ⑩ 步骤验证两对话隔离",
        "若页签未出现，按日志「右侧项目地图面板注册失败」定位服务名差异",
    ],
)
print("报告写入:", res)
r = PUB.publish(PID, res, category="report", stage_no=6)
print("发布:", json.dumps(r, ensure_ascii=False))
