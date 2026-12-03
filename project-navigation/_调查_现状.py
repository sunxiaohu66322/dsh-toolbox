# -*- coding: utf-8 -*-
"""本批调查：读取 graph.db 真实现状（只读）"""
import sqlite3, json, os, sys

DB = r'G:\Users\Administrator\Documents\deepseek-harness\default-workspace\任务图谱\graph.db'
NAV = r'G:\Users\Administrator\Documents\deepseek-harness\default-workspace\项目导航'

c = sqlite3.connect(DB); c.row_factory = sqlite3.Row

print('=== projects 列 ===')
print([r[1] for r in c.execute('PRAGMA table_info(projects)')])

print('\n=== projects 行 ===')
for r in c.execute('SELECT * FROM projects'):
    d = dict(r)
    keep = {k: d.get(k) for k in ('id','name','overall','current_stage','stage_plan',
            'goal_version','roadmap_version','revision','public_slug','visibility') if k in d}
    print(json.dumps(keep, ensure_ascii=False))
    print('  stage_plan 原文:', str(d.get('stage_plan'))[:400])
    print('  goal:', str(d.get('goal'))[:300])

print('\n=== nodes 按项目归属 ===')
for r in c.execute("SELECT COALESCE(NULLIF(project_id,''),'(空)') p, COUNT(*) n FROM nodes GROUP BY p ORDER BY n DESC"):
    print(dict(r))

print('\n=== nodes 按状态 ===')
for r in c.execute('SELECT status, COUNT(*) n FROM nodes GROUP BY status'):
    print(dict(r))

print('\n=== 本项目节点明细 ===')
rows = list(c.execute("SELECT id,title,status,stage_no,task_type,substr(COALESCE(updated_at,''),1,19) u FROM nodes WHERE project_id='p-b0e5dcc0' ORDER BY COALESCE(stage_no,-1), id"))
if not rows:
    rows = list(c.execute("SELECT id,title,status,stage_no,task_type,substr(COALESCE(updated_at,''),1,19) u FROM nodes WHERE title LIKE 'g-nav%' ORDER BY COALESCE(stage_no,-1), id"))
for r in rows:
    print(dict(r))
print('合计', len(rows))

print('\n=== 资料清单文件结构 ===')
for f in ('资料清单.json','换脸资料索引.json','抖音资料清单.json','上货台资料清单.json'):
    p = os.path.join(NAV, f)
    if not os.path.exists(p):
        print(f, '不存在'); continue
    j = json.load(open(p, encoding='utf-8'))
    if isinstance(j, dict):
        print(f, '→ dict keys:', list(j.keys())[:8], '| project_id:', j.get('project_id'))
        items = j.get('files') or j.get('docs') or j.get('items') or []
    else:
        items = j
        print(f, '→ list')
    print('   项数:', len(items), '| 样例:', (items[0].get('name') if items and isinstance(items[0], dict) else items[:1]))
