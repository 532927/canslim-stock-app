#!/usr/bin/env python3
"""Probe independent A-share data sources before adding them to production calculations.

This is a schema/availability test only. It does not mark any CAN SLIM rule as passed.
"""
import json
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "financial_source_probe.json"
STOCKS = {"600519": "600519.SH", "000538": "000538.SZ"}
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36"
HEADERS = {"User-Agent": UA, "Accept": "application/json,text/plain,*/*"}

def get(url, headers=None, timeout=25):
    req = urllib.request.Request(url, headers={**HEADERS, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        return r.status, raw, r.headers.get("Content-Type", "")

def eastmoney(secucode, report):
    params = {
        "reportName": report, "columns": "ALL",
        "filter": f'(SECUCODE="{secucode}")',
        "pageNumber": "1", "pageSize": "40",
        "sortTypes": "-1", "sortColumns": "REPORT_DATE",
        "source": "HSF10", "client": "PC",
    }
    url = "https://datacenter.eastmoney.com/securities/api/data/v1/get?" + urllib.parse.urlencode(params)
    status, raw, ctype = get(url, {"Referer": "https://emweb.securities.eastmoney.com/"})
    obj = json.loads(raw.decode("utf-8-sig"))
    result = obj.get("result") or {}
    rows = result.get("data")
    if rows is None and isinstance(obj.get("data"), dict):
        rows = obj["data"].get("data")
    if rows is None and isinstance(obj.get("data"), list):
        rows = obj["data"]
    rows = rows if isinstance(rows, list) else []
    annual = [x for x in rows if str(x.get("REPORT_DATE") or x.get("REPORTDATE") or "")[5:10] == "12-31"]
    return {"http": status, "contentType": ctype, "rowCount": len(rows),
            "annualCount": len(annual), "fieldNames": sorted({k for x in rows[:5] for k in x}),
            "annualSamples": annual[:2]}

def tonghuashun(code):
    url = f"https://basic.10jqka.com.cn/api/stock/finance/{code}_main.json"
    status, raw, ctype = get(url, {"Referer": f"https://basic.10jqka.com.cn/{code}/finance.html"})
    text = raw.decode("utf-8-sig", errors="replace")
    try:
        obj = json.loads(text)
    except Exception:
        # Some responses may be wrapped as a JavaScript assignment.
        match = re.search(r"(\\{.*\\})", text, re.S)
        obj = json.loads(match.group(1)) if match else None
    def find_keys(value, depth=0):
        found = set()
        if depth > 5:
            return found
        if isinstance(value, dict):
            found.update(value.keys())
            for child in list(value.values())[:30]:
                found.update(find_keys(child, depth + 1))
        elif isinstance(value, list):
            for child in value[:10]:
                found.update(find_keys(child, depth + 1))
        return found
    return {"http": status, "contentType": ctype, "bytes": len(raw),
            "rootType": type(obj).__name__, "fieldNames": sorted(find_keys(obj)),
            "sample": obj if isinstance(obj, (dict, list)) else text[:1500]}

def tencent_quote(code):
    prefix = "sh" if code.startswith(("6", "9")) else "sz"
    url = f"https://qt.gtimg.cn/q={prefix}{code}"
    status, raw, ctype = get(url, {"Referer": "https://gu.qq.com/"})
    text = raw.decode("gbk", errors="replace")
    payload = text.split('"', 2)[1] if '"' in text else text
    fields = payload.split("~")
    return {"http": status, "contentType": ctype, "fieldCount": len(fields),
            "sampleFields": fields[:12], "quoteOnly": True}

def main():
    report = {"generatedAt": datetime.now(timezone.utc).isoformat(),
              "purpose": "source availability/schema probe; not production screening data",
              "stocks": {}}
    for code, secucode in STOCKS.items():
        item = {}
        for name, fn in (
            ("eastmoney_income", lambda: eastmoney(secucode, "RPT_F10_FINANCE_GINCOME")),
            ("eastmoney_main", lambda: eastmoney(secucode, "RPT_F10_FINANCE_MAINFINADATA")),
            ("eastmoney_dupont", lambda: eastmoney(secucode, "RPT_F10_FINANCE_DUPONT")),
            ("eastmoney_cashflow", lambda: eastmoney(secucode, "RPT_F10_FINANCE_GCASHFLOW")),
            ("tonghuashun_main", lambda: tonghuashun(code)),
            ("tencent_quote", lambda: tencent_quote(code)),
        ):
            try:
                item[name] = fn()
            except Exception as exc:
                item[name] = {"error": f"{type(exc).__name__}: {exc}"[:500]}
            time.sleep(0.25)
        report["stocks"][code] = item
        print(json.dumps({"code": code, "results": {k: {x:y for x,y in v.items() if x not in ("annualSamples","sample","sampleFields")} for k,v in item.items()}}, ensure_ascii=False))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({"output": str(OUT), "bytes": OUT.stat().st_size}, ensure_ascii=False))

if __name__ == "__main__":
    main()
