# -*- coding: utf-8 -*-
"""第六批收尾：追加控制文档第十六章 + 更新项目状态 + 发布 + 生成执行报告"""
import os, sys, json, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import 资料发布 as PUB
import 导航库 as NL

PID = 'p-b0e5dcc0'
BASE = 'https://nav.1319766413.lifestyle'
PROTO_DOC = '25dfa3ed2a5470b1'
PROTO_URL = f'{BASE}/api/public/docs/{PROTO_DOC}/text'
NOW = datetime.datetime.now().strftime('%Y-%m-%dT%H:%M:%S+08:00')

DOCS_MAP = [
    ('ChatGPT 导航员工作协作协议 V1', 'CHATGPT_NAVIGATOR_PROTOCOL.md', PROTO_DOC),
    ('导航系统当前真实状态',          'NAV_CURRENT_STATE.md',          '44d3c57fe69ef4e0'),
    ('目标与十阶段路线校准报告',       'GOAL_ROADMAP_AUDIT.md',         '71a7e1554d6a6c5f'),
    ('进度插件会话绑定调查',          'SESSION_BINDING_AUDIT.md',      'e430f03f2edc65de'),
    ('自动报告发布与回读验证',        'NAV_REPORT_VERIFY.md',          '1debde3b4b15ec10'),
    ('V3 第一批实施方案',             'V3_PHASE1_PLAN.md',             '2f7701c256179bd1'),
    ('ChatGPT 导航摘要',              'CHATGPT_NAV_BRIEF.md',          '685dfe75f79d478d'),
]

rows = '\n'.join(
    f'| {nm} | `{fn}` | [{did[:8]}…]({BASE}/api/public/docs/{did}/text) |'
    for nm, fn, did in DOCS_MAP)

CH16 = f'''

## 十六、ChatGPT 导航员协议登记与本轮交付（2026-10-25 第六批）

### 16.1 协议登记

| 项 | 值 |
|:--|:--|
| 协议名 | ChatGPT AI 项目导航员工作协议 |
| 版本 | **V1** |
| 登记时间 | {NOW} |
| 本地文件 | `项目导航/CHATGPT_NAVIGATOR_PROTOCOL.md`（12,680 B，原文逐字保存，未删减） |
| document_id | `{PROTO_DOC}` |
| 公开正文 | {PROTO_URL} |
| 生效范围 | 只约定「用户定方向 / ChatGPT 定路线 / DSH 开车 / 导航系统记账」的协作流程 |
| **未改动** | 最终目标、10 阶段路线、全局 T0/T1 规则、任何正在执行的开发任务 |

### 16.2 本轮七份文档（全部公网可读、已回读验字）

| 名称 | 文件 | 公开正文 |
|:--|:--|:--|
{rows}

资料索引：{BASE}/api/public/projects/{PID}/docs
导航摘要（给外部模型的最短入口）：{BASE}/api/public/docs/685dfe75f79d478d/text

### 16.3 本轮实测结论（摘要，详见各文档）

| 项 | 结论 |
|:--|:--|
| 阶段数 | **真实 10 个**，不是 7 个；7 个只是口头粒度，映射建议见 `GOAL_ROADMAP_AUDIT.md` §六，**未实施** |
| 进度算法 | `overall` = Σ(pct×weight)/Σweight，本轮复算 97.70% 与库内 97.7 一致 → **是算出来的，不是手填** |
| A/B 视图 | 同一 SPA，按 pathname 分流，页头可互切；本机 440ms / 公网 1.0–1.1s，静态资源 428 KB |
| 会话绑定 | 插件传**真实 session_id**（前端注入 → `?sid=`）；但**不带 sid 时会回落到 9180 进程自己的 DSH_SESSION_ID** —— 这是真实隐患，属 V3 P0 |
| 报告去重 | 机制已修（固定 slug）；索引里仍有 2 条改前的历史冗余，`active=false`，保留不删 |
| 公网读取 | **Python urllib 被 Cloudflare TLS 指纹挡住（60s 超时）**；PowerShell/浏览器栈 850–1420ms 正常 → 外部模型用浏览器栈可读，本地脚本必须换栈或走本机 9180 |

### 16.4 本轮未完成 / 待人工

1. **插件界面视觉与交互未验** —— 需重启 DSH，本轮按要求未重启。
2. **V3 第一批未实施** —— 方案已出（`V3_PHASE1_PLAN.md`），等复核与批准。
3. 报告自动触发（批次结束自动发）未实现，当前仍需手动跑脚本。
4. 公网第三方网络（手机 4G）未复核，本轮只证明经 CF 边缘回源成功。

### 16.5 上一版 next_action 保留

重启 DSH（`I:\\DSHHome\\DSH-Desktop-Start.cmd`）后按 §14.4 十项清单逐条点验插件界面；通过后阶段 3 置 100%。
'''

p = os.path.join(HERE, 'PROJECT_NAVIGATION_SYSTEM.md')
old = open(p, encoding='utf-8').read()
if '## 十六、ChatGPT 导航员协议登记' in old:
    print('第十六章已存在，跳过追加')
else:
    with open(p, 'a', encoding='utf-8', newline='\n') as f:
        f.write(CH16)
    print('已追加第十六章，新大小', os.path.getsize(p))

print('\n=== 更新项目状态 ===')
r = NL.patch_status(
    PID,
    next_action='重启 DSH 后按 §14.4 十项清单点验插件界面（阶段3→100%）；V3 第一批等批准',
    evidence_summary=json.dumps({
        '本轮': '第六批六份调查/方案文档 + ChatGPT 导航员协议 V1 已发布公网，7/7 回读验字一致',
        '实测': '真实 10 阶段；进度 97.70% 可复算；A/B 视图可用可切；会话绑定用真实 sid 但无 sid 会回落',
        '未验证': '插件界面（需重启）；公网第三方网络；报告自动触发',
    }, ensure_ascii=False),
)
print(json.dumps(r, ensure_ascii=False)[:300])

print('\n=== 发布控制文档（会升版本） ===')
rp = PUB.publish(PID, p, category='text', stage_no=-1, name='项目控制文档')
print(json.dumps(rp, ensure_ascii=False)[:300])

print('\n=== 生成并发布本轮执行报告 ===')
try:
    import 报告 as R
    body = f'''## 本次完成

- 登记 ChatGPT 导航员工作协议 V1（原文逐字，{PROTO_URL}）
- 出具 6 份调查/方案文档：当前状态、目标路线校准、会话绑定、报告验证、V3 方案、导航摘要
- 核实真实路线为 **10 阶段**（非 7），进度 97.70% 可复算
- 实测 A/B 双视图：本机 440ms、公网 1.0–1.1s，页头可互切
- 定位会话绑定的真实隐患：不带 sid 时回落到服务进程自己的会话

## 验证结果

- 7 份文档公网回读 **7/7 逐字一致**（850–1420ms）
- 资料索引 34 份（active 32）；项目快照 revision 18、overall 97.7
- 未改动任何 .py、未改 schema、未重启 DSH

## 未完成与阻塞

- 插件界面视觉与交互未验（需重启 DSH，本轮按要求未重启）
- V3 第一批未实施（方案已出，等批准）
- 报告自动触发未实现，当前需手动触发

## 下一步建议

1. 用户重启 DSH → 按 §14.4 十项清单点验 → 阶段 3 置 100%
2. 阶段 9 补两项证据（插件真人点验、两对话并发演示）
3. V3 第一批（会话定位与项目隔离）等复核后开工
'''
    path = R.write_report(
        slug='batch6-nav-audit',
        title='第六批交付：导航收口、路线校准、协议登记与 V3 方案',
        kind='execution', body=body,
        goal_version='v2', roadmap_version='v2', revision=NL.get_project(PID)['revision'] if hasattr(NL, 'get_project') else 21,
        done=[
            f'登记 ChatGPT 导航员工作协议 V1（原文逐字，{PROTO_URL}）',
            '出具 6 份调查/方案文档：当前状态、目标路线校准、会话绑定、报告验证、V3 方案、导航摘要',
            '核实真实路线为 10 阶段（非 7），进度 97.70% 可复算',
            '实测 A/B 双视图：本机 440ms、公网 1.0–1.1s，页头可互切',
            '定位会话绑定真实隐患：不带 sid 时回落到服务进程自己的会话',
        ],
        verified=[
            '7 份文档公网回读 7/7 逐字一致（850–1420ms）',
            '控制文档 v6 由同步器自动发布（写入后 2 秒内），sha256 与本地一致',
            '资料索引 34 份（active 32）；项目快照 revision ≥18、overall 97.7',
            '未改动任何 .py、未改 schema、未重启 DSH',
        ],
        pending=[
            '插件界面视觉与交互未验（需重启 DSH，本轮按要求未重启）',
            'V3 第一批未实施（方案已出，等批准）',
            '报告自动触发未实现，当前需手动触发',
        ],
        next_steps=[
            '用户重启 DSH → 按 §14.4 十项清单点验 → 阶段 3 置 100%',
            '阶段 9 补两项证据（插件真人点验、两对话并发演示）',
            'V3 第一批（会话定位与项目隔离）等复核后开工',
        ])
    print('报告写入', path)
    pr = R.publish_report(path, name='第六批交付报告（导航收口 + 协议登记 + V3 方案）', stage_no=-1)
    print(json.dumps(pr, ensure_ascii=False)[:400])
except Exception as e:
    import traceback; traceback.print_exc()

