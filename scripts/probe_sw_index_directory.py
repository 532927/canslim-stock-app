#!/usr/bin/env python3
import json, ssl, time, urllib.parse, urllib.request
from datetime import datetime, timezone
from pathlib import Path

BASE = "https://www.swsresearch.com/institute-sw/api/index_publish/current/"
CTX = ssl._create_unverified_context()
UA = "Mozilla/5.0 CANSLIM-PWA SW directory probe/1.0"

def fetch(index_type, page):
    params = urllib.parse.urlencode({"page": page, "page_size": 50, "indextype": index_type})
    req = urllib.request.Request(BASE + "?" + params, headers={
        "User-Agent": UA, "Referer": "https://www.swsresearch.com/institute_sw/allIndex/releasedIndex"
    })
    with urllib.request.urlopen(req, timeout=30, context=CTX) as r:
        return json.loads(r.read().decode("utf-8", errors="replace"))

def main():
    out = {"checkedAt": datetime.now(timezone.utc).isoformat(), "types": []}
    for kind in ("三级行业", "二级行业", "一级行业"):
        try:
            first = fetch(kind, 1)
            data = first.get("data") or {}
            total = int(data.get("count") or 0)
            results = data.get("results") or []
            all_rows = list(results)
            pages = (total + 49) // 50
            for page in range(2, min(pages, 20) + 1):
                time.sleep(0.8)
                obj = fetch(kind, page)
                all_rows.extend((obj.get("data") or {}).get("results") or [])
            out["types"].append({
                "type": kind, "count": total, "pagesFetched": min(pages,20),
                "rowsFetched": len(all_rows),
                "sample": all_rows[:12], "lastSample": all_rows[-5:],
                "all": all_rows if kind == "三级行业" else []
            })
        except Exception as e:
            out["types"].append({"type": kind, "error": type(e).__name__ + ": " + str(e)})
    target = Path("data/sw_index_directory_probe.json")
    target.parent.mkdir(exist_ok=True)
    target.write_text(json.dumps(out, ensure_ascii=False, separators=(",",":")) + "\\n", encoding="utf-8")
    print(json.dumps({k:v for k,v in out.items() if k != "types"} | {"types":[{k:v for k,v in x.items() if k != "all"} for x in out["types"]]}, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
