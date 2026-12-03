import json, io, sys
from pathlib import Path
BASE = Path(r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\本地服务控制中心")
paths = [BASE/"data"/"services.json", BASE/"dist"/"本地服务控制中心"/"data"/"services.json"]
for p in paths:
    recs = json.loads(p.read_text(encoding="utf-8"))
    n = 0
    for r in recs:
        if int(r.get("port", 0)) == 8765:
            r["health_url"] = "http://127.0.0.1:8765/health"
            r["web_url"] = "http://127.0.0.1:8765/health"
            r["notes"] = (r.get("notes","") + " 健康检查走 /health（根路径返回 404，不能用作探活）。").strip()
            n += 1
    p.write_text(json.dumps(recs, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{p}  修改 {n} 条")
