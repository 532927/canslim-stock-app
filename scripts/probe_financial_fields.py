#!/usr/bin/env python3
"""Probe Eastmoney financial report schemas directly; never treats missing fields as pass."""
import json
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

BASE = "https://datacenter.eastmoney.com/securities/api/data/v1/get"
STOCKS = {"600519": "600519.SH", "000538": "000538.SZ"}
REPORTS = [
    "RPT_F10_FINANCE_GINCOME",
    "RPT_F10_FINANCE_MAINFINADATA",
    "RPT_F10_FINANCE_DUPONT",
    "RPT_F10_FINANCE_GCASHFLOW",
]
KEY_TERMS = ("REPORT", "PROFIT", "DEDUCT", "ROE", "ROIC", "EQY", "MULT",
             "CASH", "OPERATE", "CONSTRUCT", "ASSET", "FCF", "SECUCODE")
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131 Safari/537.36",
    "Referer": "https://emweb.securities.eastmoney.com/",
    "Accept": "application/json, text/plain, */*",
}

def fetch(code, report):
    params = {
        "reportName": report, "columns": "ALL",
        "filter": f'(SECUCODE="{code}")',
        "pageNumber": "1", "pageSize": "40",
        "sortTypes": "-1", "sortColumns": "REPORT_DATE",
        "source": "HSF10", "client": "PC",
    }
    url = BASE + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=25) as response:
        raw = response.read()
        status = response.status
    obj = json.loads(raw.decode("utf-8-sig"))
    result = obj.get("result") or {}
    rows = result.get("data")
    if rows is None and isinstance(obj.get("data"), dict):
        rows = obj["data"].get("data")
    if rows is None and isinstance(obj.get("data"), list):
        rows = obj["data"]
    if not isinstance(rows, list):
        raise RuntimeError("unexpected response shape: " + json.dumps(obj, ensure_ascii=False)[:500])
    return status, rows

def report_date(row):
    raw = str(row.get("REPORT_DATE") or row.get("REPORTDATE") or row.get("REPORT_DATE_NAME") or "")
    return raw[:10]

def main():
    output = {
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "source": BASE,
        "method": "Direct HTTPS request from GitHub Actions; no browser CORS proxy",
        "tests": [],
    }
    failures = 0
    for code, secucode in STOCKS.items():
        for report in REPORTS:
            item = {"code": code, "secucode": secucode, "reportName": report}
            try:
                status, rows = fetch(secucode, report)
                years = sorted({report_date(r) for r in rows if report_date(r).startswith("20")})
                keys = sorted({k for row in rows[:8] for k in row.keys()})
                relevant = [k for k in keys if any(term in k.upper() for term in KEY_TERMS)]
                item.update({"httpStatus": status, "rowCount": len(rows),
                             "reportDates": years[:12], "fieldNames": relevant,
                             "sampleRows": rows[:2]})
                if not rows:
                    failures += 1
            except Exception as exc:
                failures += 1
                item["error"] = f"{type(exc).__name__}: {exc}"
            output["tests"].append(item)
            print(json.dumps(item, ensure_ascii=False))
            time.sleep(0.35)
    output["summary"] = {
        "tests": len(output["tests"]),
        "successfulNonEmpty": sum(1 for x in output["tests"] if x.get("rowCount", 0) > 0),
        "failuresOrEmpty": failures,
    }
    print("FINANCIAL_PROBE_RESULT=" + json.dumps(output, ensure_ascii=False))
    if failures:
        raise SystemExit(f"Probe incomplete: {failures}/{len(output['tests'])} report requests failed or empty")

if __name__ == "__main__":
    main()
