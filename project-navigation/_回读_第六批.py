# -*- coding: utf-8 -*-
"""第六批回读验证（修 UA：必须用完整浏览器栈形态，否则 CF 边缘挑战超时）"""
import os, json, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = 'https://nav.1319766413.lifestyle'
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36')
HDR = {'User-Agent': UA, 'Accept': 'text/plain,text/html,*/*',
       'Accept-Language': 'zh-CN,zh;q=0.9'}
op = urllib.request.build_opener(urllib.request.ProxyHandler({}))

def fetch(u, t=45):
    with op.open(urllib.request.Request(u, headers=HDR), timeout=t) as r:
        return r.status, r.read()

targets = [
    ('CHATGPT_NAVIGATOR_PROTOCOL.md', '25dfa3ed2a5470b1'),
    ('NAV_CURRENT_STATE.md',          '44d3c57fe69ef4e0'),
    ('GOAL_ROADMAP_AUDIT.md',         '71a7e1554d6a6c5f'),
    ('SESSION_BINDING_AUDIT.md',      'e430f03f2edc65de'),
    ('NAV_REPORT_VERIFY.md',          '1debde3b4b15ec10'),
    ('V3_PHASE1_PLAN.md',             '2f7701c256179bd1'),
    ('CHATGPT_NAV_BRIEF.md',          '685dfe75f79d478d'),
]

def norm(s):
    return ''.join(s.split())

all_ok = True
print('%-28s %-6s %-9s %s' % ('文件', 'HTTP', '回读一致', '字节'))
print('-' * 62)
for fn, did in targets:
    try:
        st, body = fetch(f'{BASE}/api/public/docs/{did}/text')
        local = open(os.path.join(HERE, fn), encoding='utf-8').read()
        same = norm(local) == norm(body.decode('utf-8', 'replace'))
        print('%-28s %-6s %-9s %s' % (fn, st, '是' if same else '否', len(body)))
        if st != 200 or not same:
            all_ok = False
    except Exception as e:
        print('%-28s 失败: %s' % (fn, e)); all_ok = False

print('\n--- 资料索引 ---')
st, body = fetch(f'{BASE}/api/public/projects/p-b0e5dcc0/docs')
j = json.loads(body)
print('HTTP', st, '| 文档总数', j.get('count'))
mine = [d for d in j['documents'] if d.get('active')]
print('active 文档数', len(mine))

print('\n--- 状态快照 ---')
st, body = fetch(f'{BASE}/api/public/projects/p-b0e5dcc0/status')
sj = json.loads(body)
print('HTTP', st, '| revision', sj.get('revision'), '| overall', sj.get('overall'),
      '| 任务', sj.get('tasks_total'), '| 新鲜度', sj.get('freshness', {}).get('age_hours'), 'h')

print('\n结论：', '全部通过' if all_ok else '有失败项')
