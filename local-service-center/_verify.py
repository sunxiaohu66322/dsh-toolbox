import sys
from pathlib import Path
BASE = Path(r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\本地服务控制中心")
sys.path.insert(0, str(BASE))
from app import store, scanner

reg = store.load_registry()
st = store.load_settings()
snap = scanner.scan(reg, st, manual=True)
print("登记总数:", len(reg), " summary:", snap.summary)
print()
ctl = [s for s in snap.services if s.rec.get("start_mode") in ("scheduled_task", "command")]
print(f"--- 可控 {len(ctl)} 个 ---")
for s in ctl:
    print(f"  {s.rec['port']:<6} {s.rec['name']:<26} {s.status:<14} listening={s.listening}")
bad = [s for s in ctl if s.status not in ("healthy", "listening")]
print(f"  异常 {len(bad)} 个: " + ", ".join(f"{s.rec['port']}({s.status})" for s in bad))
print()
mon = [s for s in snap.services if s.rec.get("kind") == "monitor_only"]
print(f"--- 仅监控 {len(mon)} 个 ---")
print("  其中 unhealthy: " + (", ".join(f"{s.rec['port']}" for s in mon if s.status=="unhealthy") or "无"))
print()
print("系统端口（折叠区）:", len(snap.system_ports))
print("自动发现（仍未登记）:", len(snap.discovered))
for l in snap.discovered[:20]:
    print(f"  {l.port:<6} {l.name}")
