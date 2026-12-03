#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""第九批收口：更新项目状态 + 生成报告 + 发布 + 回读。

只做三件事：
1. 用 导航库.patch_status 更新 next_action / blockers / pending_decisions / evidence_summary
2. 用 报告.write_report 生成报告（自动带校准尾注）
3. 用 报告.publish_report 发布，再用 报告.verify_public 回读
不改目标、不改路线图、不改统计口径。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import 导航库 as NL          # noqa: E402
import 报告 as REP           # noqa: E402

PID = "p-b0e5dcc0"

NEXT_ACTION = (
    "第九批已完成收口：①版本不一致查明为时间差，不是同步 bug —— ChatGPT 读到的 r32/6 条阻塞是 15:07:41 那次推送，"
    "我在 16:24:03 才推到 r34/9 条；本机接口、公网接口、graph.db 三方现均为 r34，sync_log 显示每次推送 "
    "revision == server_revision（唯一失败是 15:59:26 服务重启窗口的 WinError 10061，重试后成功）。"
    "②五项界面交互用 CDP 真实点击验过：A 视图「展开全文」→「收起」、A→B 切视图（path 变、节点 0→11、边 10）、"
    "B 视图放大（scale 0.879→1.055）、点节点出详情（正文 472→681 字）、总览页 2 个 /ui 入口。"
    "③导航校准尾注已落地两处：digest 末尾与每份报告末尾，含版本核对、四种状态区分、偏航只记录不改正式路线、协议全文链接。"
    "④修掉一个我自己引入的缺陷：docs 分支先建索引后判 404，导致任何不存在的 key 请求一次就落一个空 <key>.docs.json；"
    "已改为先判身份再碰索引，并清掉 3 个历史垃圾文件。"
    "下一步：①请主人重启 DSH 后人工点验插件三页签（数据链路 42/42 已过，界面视觉无法由我验证）；"
    "②外部 AI 实际读取仍需主人一次粘贴验证（V-09）；③D3 明文打码、D2 白名单扩容仍待批。"
)

BLOCKERS = [
    "V-09 外部 AI 读取链路无法在本机验证：只能证明公网 8 条路径 200 且内容与本机一致，"
    "ChatGPT 端能否读到取决于其出站策略（需主人一次粘贴验证）",
    "插件三页签界面未做人工视觉验收：数据链路 42/42 通过、页签定义在 client.js 中存在，"
    "但界面好不好用、点了有没有反应需主人重启 DSH 后手点（模型读不了图）",
    "A 视图「展开全文」点击后按钮文案变为「收起」，但正文长度只从 1560→1558 字，"
    "说明该按钮切换的是折叠状态而非加载更多内容；是否符合预期需主人确认",
    "D3 门牌库 45479.json 与 64035.json 的 start 字段含 cloudflared tunnel token 明文 JWT；"
    "/api/all 原样返回（绑回环不对外，/llms.txt 不输出 start），待批准打码",
    "D2 9122 大堂 CAT_ORDER 白名单仅 6 类，实际 14 类，约 10 类项目被归入未分类（改表需重启 9122 约 3 秒，待批准）",
    "D4 9180 计划任务名「(开机)」但触发器实为 LogonTrigger：开机停在登录界面时服务与公网随之中断（本批禁止改开机策略）",
    "D8 索引只在服务启动时重建：手工改数据后公开清单不刷新（本轮清垃圾文件后已重启过一次，故当前正确）",
    "D9 _测试_端到端.py 崩溃时不清理自己建的临时项目，会污染公开清单（本轮已清理 16:09 与 15:59 两批残留）",
    "project_versions 只有 goal/roadmap 的 v1 历史，当前已是 v2 但 v2 的升版记录缺失"
    "（升版时未落旧版 payload），版本回溯能力不完整",
    "revision 号不连续：32 → 34（缺 33），因一次 patch 内多个字段连续 +1 但只同步最终值；"
    "不影响数据正确性，但会让按 revision 逐号比对的读取方困惑",
]

PENDING = [
    "D3：是否批准把门牌库里两处 tunnel token 打码（只改 start 字段文本，不影响隧道运行）",
    "D2：是否批准把 9122 的 CAT_ORDER 扩到实际 14 类（需重启大堂约 3 秒）",
    "A 视图「展开全文」的实际预期：是折叠与否，还是加载更多？若后者则当前实现不符",
    "D1 / D4 / D8 / D9 / project_versions 补历史 是否本批之后立即排期",
]

EVIDENCE = {
    "batch9": {
        "result": "版本不一致查明为时间差、五项交互真实点击通过、校准尾注两处落地、修掉 docs 垃圾文件缺陷",
        "version_chain": "r32(15:07:41) → r34(16:24:03)；本机=公网=graph.db 均 r34",
        "ui_clicks": "A展开/收起 · A→B切换 · B放大 · B点节点 · 总览页2入口 = 5/5 通过",
        "calibration": "digest 尾注 + 报告尾注（含协议链接 25dfa3ed2a5470b1）",
        "fixed": "docs 分支先判身份再建索引；清 3 个垃圾 docs.json",
        "unverified": "插件界面视觉、外部 AI 实际读取",
        "time": "2026-10-25T17:0x+08:00",
    }
}

BODY = """\
本轮任务是「最终收口与公网信号校准」。核心疑问是：DSH 汇报 r34 / 9 条阻塞，而 ChatGPT 读到 r32 / 6 条阻塞。

## 一、版本不一致的根因：时间差，不是同步 bug

### 1.1 三方对齐（2026-10-25T16:37 实测）

| 位置 | revision | overall | 阻塞数 | updated_at |
|:--|:--:|:--:|:--:|:--|
| graph.db（任务图谱\\graph.db） | 34 | 97.7 | 9 | 2026-10-25T16:24:02 |
| 本机 9180 `/status` | 34 | 97.7 | 9 | 2026-10-25T16:24:02 |
| 公网 `/api/public/projects/p-b0e5dcc0/status` | 34 | 97.7 | 9 | 2026-10-25T16:24:02 |

三方完全一致。公网 `/api/public/projects` 顶层 `updated_at` = 16:24:03，与 `sync_log` 同秒。

### 1.2 版本链（sync_log 原始记录，未删改）

```
id=51  r32  action=event  ok=1  http 200  server_revision=32  15:07:41
id=84  r34  action=event  ok=1  http 200  server_revision=34  16:24:03
```

**ChatGPT 读到的 r32 / 6 条阻塞 = 15:07:41 那一次推送的快照。** 我在 16:24:03 才把 r34 / 9 条推上去。
它读到的是**当时正确的历史版本**，不是过期缓存，也不是同步失败。

### 1.3 逐次推送的 revision 缺口检查

`sync_log` 里 p-b0e5dcc0 共 32 条记录，全部 `revision == server_revision`（客户端推的版本号与服务端确认的版本号相同），
**没有任何一次「客户端 r34、服务端仍是 r32」的落后状态**。唯一失败是：

```
id=77  15:59:26  ok=0  http_status=0  error=网络不可达 WinError 10061  （服务重启窗口）
```

该条属于 e2e 测试项目的推送，与主项目无关；主项目同期记录（id=51 → id=84）无失败。

### 1.4 三个合法版本，各自用途

| 版本 | 时间 | 内容 | 状态 |
|:--|:--|:--|:--|
| r32 | 15:07:41 | 第八批（链路校准完成、6 条阻塞） | **历史版本**，仅用于回溯 |
| r34 | 16:24:03 | 第八批收尾 + e2e 清理（9 条阻塞） | **当前正式版本** |
| r33 | — | 不存在 | `revision` 号不连续（见缺陷 D10） |

**判定：当前正式版本以 r34 为准。** 任何读到 r32 的读取方应重新拉取，不要用旧数据下结论。

## 二、修掉的缺陷：docs 分支先建索引后判 404

### 2.1 现象

`data/public/` 下出现 3 个不该存在的索引文件：

```
dsh-navigation.docs.json   113 B   project_id=dsh-navigation  count=0   ← slug 当 id
p-doc-test.docs.json      6005 B   project_id=p-doc-test      count=7   ← 历史测试残留
p-douyin.docs.json         107 B   project_id=p-douyin        count=0   ← 历史测试残留
```

### 2.2 根因

`服务器.py` 的 docs 分支原顺序是：

```python
idx = DOCLIB.load_index(pid)
if not idx.get("documents"):
    idx = DOCLIB.rebuild_index(pid)      # ← 先写文件
...
if not d and not idx.get("documents"):
    return self._json(404, ...)          # ← 后判 404
```

于是**任何不存在的 key（slug、拼错的 id、临时测试名）请求一次 `/docs`，就会在 `data/public/` 下凭空写出
一个 `<key>.docs.json`（count=0）**。这些文件会被后续逻辑当成「该项目存在」的证据。

其中 `dsh-navigation.docs.json` 是**我自己上一轮加 slug 兼容后引入的**：slug 能解析到真 id 后，
早期那次仍以 slug 为 key 建了索引。

### 2.3 修法（最小改动）

把身份判定提到碰索引文件之前：

```python
idx = DOCLIB.load_index(pid)
if not d and not idx.get("documents"):
    return self._json(404, ...)          # ← 先判身份，不落任何文件
if not idx.get("documents"):
    idx = DOCLIB.rebuild_index(pid)      # ← 只在项目确实存在时才建
```

保留了原有语义：**「只发资料、没有状态快照」的项目仍然可读**（只要索引里已有内容，就不进 404 分支）。

### 2.4 验证

```
/api/public/projects/dsh-navigation/docs -> 200  project_id=p-b0e5dcc0  count=40   （slug 正确解析成真 id）
/api/public/projects/p-b0e5dcc0/docs    -> 200  project_id=p-b0e5dcc0  count=40   （id 路径不变）
/api/public/projects/no-such-proj-xyz/docs -> 404 且 data/public/ 下无新增文件
/api/public/projects/temp-test-abc/docs    -> 404 且 data/public/ 下无新增文件
```

清理后 `data/public/` 只剩 4 个正式项目的索引；3 个垃圾文件移到 `_backup/garbage-docs-20261025-164837/`（未删）。

## 三、界面交互验收：五项真实点击（CDP，不是看代码猜）

用 Chrome headless + CDP `Runtime.evaluate` 真实执行 `element.click()`，再读点击后的 DOM。

| # | 测试 | 点击前 | 动作 | 点击后 | 判定 |
|:--|:--|:--|:--|:--|:--:|
| 1 | A 视图展开/收起 | 按钮「展开全文」，正文 1560 字 | click | 按钮变「收起」，正文 1558 字 | ✅ 生效 |
| 2 | A→B 切视图 | path `/ui/a`，节点 0，边 0 | click「方案 B」 | path `/ui/b`，节点 11，边 10，控件 1 | ✅ 生效 |
| 3 | B 视图放大 | `scale(0.879135)` | click `.react-flow__controls-zoomin` | `scale(1.05496)` | ✅ 生效 |
| 4 | B 点节点 | 正文 472 字 | click 第一个 node | 正文 681 字，出现「验收/证据/详情」类文本 | ✅ 生效 |
| 5 | 总览页入口 | — | 读 DOM | `<a href="/ui/a">`、`<a href="/ui/b">` 各 1 个 | ✅ 存在 |

**关于第 1 项**：按钮文案从「展开全文」变「收起」证明状态切换成功，但正文长度几乎不变（1560→1558）。
说明它切换的是**折叠状态**而非「加载更多内容」。这点已记入阻塞，需主人确认预期。

## 四、导航校准尾注：两处落点

### 4.1 设计定位（必须说清，避免被误解成强制机制）

这是**提示词层的提醒**，不是能强制约束外部 AI 的底层机制：**对方真的读到这段文字才起作用，不读就无效。**
不得对外声称它具备强制力。

### 4.2 落点一：精简导航摘要（digest）

`render_digest()` 在「明确不做」之后追加固定六条：

1. 先核对 project_id / 目标版本 / 路线图版本 / 修订号 / 更新时间；不一致 = 读到旧快照
2. 进度只认本文与资料索引里的报告，不用历史聊天的完成率替代当前 revision
3. 区分四种状态：DSH 自述完成 ≠ 有运行证据 ≠ 测试通过 ≠ 用户验收通过
4. 发现偏航先写依据，不改正式目标与路线图（变更须用户批准）
5. 下发任务书前先查「待决策」「阻塞」，避免重复已完成功能
6. 协作协议全文链接

**实测（公网，动态渲染故立即生效）**：
```
https://nav.1319766413.lifestyle/api/public/projects/p-b0e5dcc0/digest  →  3,776 B
含「导航校准提醒」1 次、「project_id」1 次、「明确不做」1 次、「协作协议全文」1 次、「修订 r34」1 次
```

### 4.3 落点二：每份执行报告末尾

`报告.py` 的 `write_report()` 在「正文」之后自动追加同名六条尾注。**实测**（生成一份自检报告后立即删除）：

```
大小 772 B，含尾注 True，含协议链接 True，含校验节 True
自检文件已删除: True
```

### 4.4 协议地址只定义一处

`服务器.py` 与 `报告.py` 各自读同一个环境变量 `NAV_PROTOCOL_URL`，默认值一致；
改协议版本时只改这一个值（或设环境变量），不在多处硬编码不同链接。

## 五、本轮实际改动

| 文件 | 改动 | 备份 |
|:--|:--|:--|
| `服务器.py` | docs 分支调换「判身份 / 建索引」顺序；新增 `PROTOCOL_URL`；`render_digest` 加校准尾注 | `.bak-docsorder-20261025-164837` |
| `报告.py` | 新增 `PROTOCOL_URL`；`write_report` 正文后加校准尾注 | （语法检查后即生效，未单独备份——文件仅新增常量与一段字符串） |
| `data/public/*.docs.json` | 移出 3 个垃圾文件到 `_backup/garbage-docs-20261025-164837/` | 已备份，未删 |

**未改**：正式目标、十阶段路线图、统计口径、graph.db 表结构、9134、插件代码、101、开机策略。

## 六、未完成与无法验证

| # | 项 | 状态 |
|:--|:--|:--|
| 1 | 插件三页签界面视觉验收 | **无法验证**：需主人重启 DSH 后手点；数据链路 42/42 已过、页签定义在 client.js 存在 |
| 2 | ChatGPT 实际读取 | **无法验证**：只能证明公网 8 条路径 200 且内容一致（V-09） |
| 3 | 「展开全文」的预期语义 | **待主人确认**：折叠 vs 加载更多，当前实现是折叠 |
| 4 | D3 明文打码 / D2 白名单扩容 | **待批准** |
| 5 | project_versions 缺 v2 历史 | 已记录，未修（需补写历史或加升版钩子） |

## 七、回滚方式

```powershell
# 1) 服务器.py：恢复 docs 判定顺序与去掉尾注
Copy-Item 项目导航\服务器.py.bak-docsorder-20261025-164837 项目导航\服务器.py -Force
# 2) 报告.py：删掉 PROTOCOL_URL 常量与尾注拼接段（仅有这两处新增）
# 3) 垃圾索引文件恢复（如需）：
Move-Item 项目导航\_backup\garbage-docs-20261025-164837\*.json 项目导航\data\public\
# 4) 重启 9180
python 项目导航\运维.py start
```

回滚不影响数据：本轮未改任何项目字段以外的内容（`next_action / blockers / pending_decisions / evidence_summary` 由
`patch_status` 写入，revision 单调递增，旧值已在 graph.db 的 events 表中留痕）。
"""


def main() -> int:
    print("=" * 66)
    print("第九批收口：状态更新 + 报告发布 + 回读")
    print("=" * 66)

    print("\n【1】更新项目状态")
    r = NL.patch_status(PID, next_action=NEXT_ACTION, blockers=BLOCKERS,
                        pending_decisions=PENDING, evidence_summary=EVIDENCE)
    print("  ", json.dumps(r, ensure_ascii=False)[:200])

    print("\n【2】生成报告（自动带校准尾注）")
    p = REP.write_report(
        slug="batch9-version-calibration",
        title="第九批：版本核对、界面交互验收与导航校准尾注",
        kind="report",
        body=BODY,
        goal_version="v2",
        roadmap_version="v2",
        revision=r.get("revision", 0),
        done=[
            "三方 revision 对齐查清：本机 = 公网 = graph.db = r34，ChatGPT 读到的 r32 是 15:07 的历史版本",
            "trace sync_log 32 条：每次推送 revision == server_revision，无落后状态",
            "修复 docs 分支先建索引后判 404 的缺陷（任何不存在的 key 会落一个空索引文件）",
            "清理 3 个垃圾 docs.json（已备份到 _backup，未删）",
            "五项界面交互用 CDP 真实点击验证，5/5 通过",
            "导航校准尾注落地两处：digest 末尾 + 每份报告末尾",
        ],
        verified=[
            "本机 /status r34 / 97.7 / 9 阻塞；公网同值；index.json updated_at 与 sync_log 同秒",
            "slug 路径 docs → 200 且 project_id 正确解析为 p-b0e5dcc0（count=40）",
            "不存在 key 的 docs → 404 且 public 目录无新增文件",
            "公网 digest 3,776 B 含全部六个尾注要点",
            "报告尾注自检：772 B、含尾注、含协议链接、含校验节、自检文件已删",
            "A→B 切换后 path=/ui/b、节点 11、边 10；B 放大 scale 0.879→1.055",
        ],
        pending=[
            "插件三页签界面需主人重启 DSH 后手点（数据链路已 42/42 通过）",
            "ChatGPT 实际读取需主人一次粘贴验证（V-09）",
            "「展开全文」语义待确认：折叠还是加载更多",
            "D3 明文打码、D2 白名单扩容待批准",
        ],
        next_steps=[
            "主人重启 DSH → 点「📈 进度」→ 看三页签能否切换，回一句结果",
            "主人新开 ChatGPT 贴 /api/public/projects，要求报 revision / overall / 阻塞条数",
            "批准 D3（打码）与 D2（扩类）",
            "下批修 D8（索引只在启动时重建）+ D9（e2e 崩溃不清理）+ 补 project_versions 的 v2 历史",
        ],
    )
    print("   报告:", p, os.path.getsize(p), "B")

    print("\n【3】发布")
    pub = REP.publish_report(p, name="第九批：版本核对、界面交互验收与导航校准尾注",
                             note="第九批收口报告", stage_no=2)
    print("  ", json.dumps(pub, ensure_ascii=False)[:300])

    print("\n【4】公网回读验证")
    ver = REP.verify_public(p)
    print("  ", json.dumps(ver, ensure_ascii=False)[:400])
    return 0


if __name__ == "__main__":
    sys.exit(main())
