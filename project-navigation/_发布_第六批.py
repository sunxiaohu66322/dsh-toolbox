# -*- coding: utf-8 -*-
"""第六批：发布 7 份文档 + 回读验证 + 回填协议链接"""
import os, sys, json, urllib.request, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import 资料发布 as PUB

PID = 'p-b0e5dcc0'
BASE = 'https://nav.1319766413.lifestyle'
UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) DSH-Nav/1.0'}

def fetch(url, timeout=25):
    req = urllib.request.Request(url, headers=UA)
    # 禁用系统代理（Cloudflare 会拦无 UA；本机代理会把请求带出国）
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with op.open(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()

def norm(s):
    return ''.join(s.split())

def publish_one(fname, name, stage_no=-1, category='text'):
    p = os.path.join(HERE, fname)
    r = PUB.publish(PID, p, category=category, stage_no=stage_no, name=name)
    return r

print('=== 1) 发布协议 ===')
r1 = publish_one('CHATGPT_NAVIGATOR_PROTOCOL.md', 'ChatGPT 导航员工作协作协议 V1', category='text')
print(json.dumps(r1, ensure_ascii=False)[:300])
did = r1.get('document_id') or (r1.get('doc') or {}).get('document_id') or ''
print('protocol doc_id =', did)

proto_url = f'{BASE}/api/public/docs/{did}/text' if did else ''

print('\n=== 2) 回填 brief 的 navigator_protocol_url ===')
bp = os.path.join(HERE, 'CHATGPT_NAV_BRIEF.md')
txt = open(bp, encoding='utf-8').read()
if proto_url:
    txt = txt.replace('navigator_protocol_url: （见资料索引中「ChatGPT 导航员工作协议 V1」）',
                      f'navigator_protocol_url: {proto_url}')
    open(bp, 'w', encoding='utf-8', newline='\n').write(txt)
    print('已回填:', proto_url)
else:
    print('未拿到 doc_id，跳过回填')

print('\n=== 3) 发布其余 6 份 ===')
JOBS = [
    ('NAV_CURRENT_STATE.md',   '导航系统当前真实状态',   -1, 'text'),
    ('GOAL_ROADMAP_AUDIT.md',  '目标与十阶段路线校准报告', -1, 'text'),
    ('SESSION_BINDING_AUDIT.md','进度插件会话绑定调查',   -1, 'text'),
    ('NAV_REPORT_VERIFY.md',   '自动报告发布与回读验证',   -1, 'text'),
    ('V3_PHASE1_PLAN.md',      'V3 第一批实施方案',        -1, 'text'),
    ('CHATGPT_NAV_BRIEF.md',   'ChatGPT 导航摘要',         -1, 'text'),
]
results = {}
for fn, nm, st, cat in JOBS:
    r = publish_one(fn, nm, st, cat)
    d = r.get('document_id') or (r.get('doc') or {}).get('document_id') or ''
    results[fn] = {'ok': r.get('ok'), 'doc_id': d, 'version': r.get('version') or (r.get('doc') or {}).get('version'),
                   'err': r.get('error')}
    print(f'{fn:26} ok={r.get("ok")} doc_id={d} v={results[fn]["version"]} {r.get("error") or ""}')

print('\n=== 4) 公网回读验证 ===')
all_ok = True
targets = [('CHATGPT_NAVIGATOR_PROTOCOL.md', did)] + [(fn, results[fn]['doc_id']) for fn, *_ in JOBS]
for fn, d in targets:
    if not d:
        print(f'{fn:26} 跳过（无 doc_id）'); all_ok = False; continue
    st, body = fetch(f'{BASE}/api/public/docs/{d}/text')
    local = open(os.path.join(HERE, fn), encoding='utf-8').read()
    same = norm(local) == norm(body.decode('utf-8', 'replace'))
    print(f'{fn:26} HTTP {st}  回读一致={same}  {len(body)}B')
    if st != 200 or not same:
        all_ok = False

print('\n=== 5) 资料索引总量 ===')
st, body = fetch(f'{BASE}/api/public/projects/{PID}/docs')
try:
    j = json.loads(body)
    print('HTTP', st, '| count =', j.get('count'))
except Exception as e:
    print('解析失败', e, body[:200])

print('\n=== 6) 项目状态快照 ===')
st, body = fetch(f'{BASE}/api/public/projects/{PID}/status')
print('HTTP', st, body[:400].decode('utf-8', 'replace'))

print('\n汇总: 全部通过' if all_ok else '\n汇总: 有失败项，见上')
json.dump({'protocol_url': proto_url, 'results': results}, open(os.path.join(HERE, '_发布结果.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
