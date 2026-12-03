# -*- coding: utf-8 -*-
import sys, io, json, os, traceback
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ROOT = r"F:\Users\Administrator\Documents\deepseek-harness\default-workspace\本地服务控制中心"
sys.path.insert(0, ROOT)
os.chdir(ROOT)

print("="*68)
print("一、模块存在性（能力载体）")
print("="*68)
mods = ["scanner","ports","domains","doorplate","svcmap","assets","control","store","paths","dshwatch"]
loaded = {}
for m in mods:
    try:
        mod = __import__(f"app.{m}", fromlist=["*"])
        loaded[m] = mod
        fns = [n for n in dir(mod) if not n.startswith("_") and callable(getattr(mod, n))]
        print(f"  [OK] app.{m:10}  公开函数 {len(fns)} 个")
    except Exception as e:
        print(f"  [!!] app.{m:10}  {type(e).__name__}: {e}")

print()
print("="*68)
print("二、端口调查能力（实测，真调函数）")
print("="*68)
S = loaded.get("scanner"); P = loaded.get("ports")
if S:
    try:
        ls = S.collect_listeners()
        print(f"  collect_listeners()        → {len(ls)} 个监听")
        svc = [l for l in ls if getattr(l, "pid", None)]
        print(f"    其中能取到 pid 的        → {len(svc)} 个")
    except Exception as e:
        print(f"  collect_listeners() 失败  → {e}")
    for fn, args in [("free_port_ranges", (9100, 9399, set())), ("tcp_check", ("127.0.0.1", 9180, 1.0))]:
        try:
            r = getattr(S, fn)(*args)
            n = len(r) if isinstance(r, (list, dict)) else r
            print(f"  {fn:26} → {n}")
        except Exception as e:
            print(f"  {fn:26} → 失败 {type(e).__name__}: {e}")

if P:
    try:
        regs = loaded["store"].load_registry()
        ls = S.collect_listeners() if S else []
        rows = P.build_rows(regs, ls) if hasattr(P, "build_rows") else None
        if rows is None:
            cand = [n for n in dir(P) if not n.startswith("_") and "row" in n.lower()]
            print(f"  [!] 没有 build_rows，候选：{cand}")
        else:
            st = P.summary(rows)
            print(f"  ports.summary()            → {json.dumps(st, ensure_ascii=False)[:200]}")
        print(f"  ports.conflicts(regs)      → {len(P.conflicts(regs))} 个端口写重")
        print(f"  ports.load_reserved()      → {len(P.load_reserved())} 条预留")
    except Exception as e:
        print(f"  ports 组合调用失败          → {type(e).__name__}: {e}")

print()
print("="*68)
print("三、服务登记与域名（数据量）")
print("="*68)
st_ = loaded.get("store")
if st_:
    regs = st_.load_registry()
    print(f"  服务登记                   → {len(regs)} 条")
    pins = sum(1 for r in regs if r.get("pinned"))
    auto_ = sum(1 for r in regs if r.get("auto_recover"))
    print(f"    置顶 {pins} 条 · 开启自动恢复 {auto_} 条")
D = loaded.get("domains")
if D:
    fns = [n for n in dir(D) if not n.startswith("_") and callable(getattr(D, n))]
    print(f"  domains 公开函数           → {', '.join(fns[:14])}")
    for fn in ("load","discover","snapshot","list_domains"):
        if hasattr(D, fn):
            try:
                r = getattr(D, fn)()
                if isinstance(r, dict):
                    print(f"    {fn}() → dict keys={list(r.keys())[:8]}")
                    for k in ("domains","items","rows","ingress"):
                        if k in r and isinstance(r[k], (list, dict)):
                            print(f"       {k} = {len(r[k])}")
                elif isinstance(r, list):
                    print(f"    {fn}() → list {len(r)}")
            except Exception as e:
                print(f"    {fn}() → {type(e).__name__}: {e}")

print()
print("="*68)
print("四、门牌 / 服务地图（自动分配的基础）")
print("="*68)
for name, key in (("doorplate","doorplate"), ("svcmap","svcmap")):
    M = loaded.get(key)
    if not M: continue
    fns = [n for n in dir(M) if not n.startswith("_") and callable(getattr(M, n))]
    print(f"  {name:9} 公开函数 {len(fns)}: {', '.join(fns[:12])}")
