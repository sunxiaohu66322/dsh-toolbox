# -*- coding: utf-8 -*-
import sys, io, json, os
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ROOT = r"F:\Users\Administrator\Documents\deepseek-harness\default-workspace\本地服务控制中心"
sys.path.insert(0, ROOT); os.chdir(ROOT)

from app import scanner as S, ports as P, store

print("="*68); print("一、ports.py 真实公开函数"); print("="*68)
print("  " + ", ".join(n for n in dir(P) if not n.startswith("_") and callable(getattr(P,n))))

print()
print("="*68); print("二、端口台账数据文件（不是页面算的，是落盘的）"); print("="*68)
f = os.path.join(ROOT, "data", "端口占用台账.json")
d = json.load(open(f, encoding="utf-8"))
print(f"  顶层类型 {type(d).__name__}  keys={list(d)[:10] if isinstance(d,dict) else 'list'}")
if isinstance(d, dict):
    for k, v in d.items():
        if isinstance(v, list): print(f"    {k}: list {len(v)}")
        elif isinstance(v, dict): print(f"    {k}: dict {len(v)}")
        else: print(f"    {k}: {str(v)[:60]}")
    for key in ("ports","items","rows","ledger"):
        if key in d and isinstance(d[key], list) and d[key]:
            print(f"\n  第一条样例（{key}）：")
            print("   ", json.dumps(d[key][0], ensure_ascii=False)[:300])
            states = {}
            for r in d[key]:
                s = r.get("state") or r.get("status") or "?"
                states[s] = states.get(s,0)+1
            print(f"  状态分布：{states}")

print()
print("="*68); print("三、预留清单（自动分配要用）"); print("="*68)
rsv = P.load_reserved()
print(f"  load_reserved() → {len(rsv)} 条")
import glob
for cand in ("端口预留.json","预留端口.json","ports_reserved.json"):
    p = os.path.join(ROOT,"data",cand)
    print(f"  {'[有]' if os.path.exists(p) else '[无]'} data\\{cand}")

print()
print("="*68); print("四、空闲端口分配（真算）"); print("="*68)
ls = S.collect_listeners()
taken = {l.port for l in ls if getattr(l,"port",None)}
segs = S.free_port_ranges(9100, 9399, taken)
print(f"  9100-9399 空闲段 {len(segs)} 段：{segs[:8]}")
segs2 = S.free_port_ranges(8000, 9999, taken)
print(f"  8000-9999 空闲段 {len(segs2)} 段")

print()
print("="*68); print("五、服务登记里跟「导航」有关的条目"); print("="*68)
regs = store.load_registry()
hit = [r for r in regs if any(k in json.dumps(r, ensure_ascii=False).lower() for k in ("导航","nav","9180","9134"))]
print(f"  命中 {len(hit)} 条：")
for r in hit[:12]:
    print(f"    {r.get('id','')[:16]:18} {str(r.get('name') or r.get('cn_name'))[:28]:30} port={r.get('port')} enabled={r.get('enabled')} exec={str(r.get('exe'))[:40]}")
