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
                annual_rows = [r for r in rows if report_date(r)[5:10] == "12-31"]
                item.update({"httpStatus": status, "rowCount": len(rows),
                             "reportDates": years[:12], "fieldNames": relevant,
                             "sampleRows": rows[:2], "annualRows": annual_rows[-3:]})
                if not rows:
                    failures += 1
            except Exception as exc:
                failures += 1
                item["error"] = f"{type(exc).__name__}: {exc}"
            output["tests"].append(item)
            print(json.dumps(item, ensure_ascii=False))
            time.sleep(0.35)
    # Cross-check annual fields used by the current A implementation.
    by_stock = {}
    for code in STOCKS:
        reports = {x["reportName"]: x for x in output["tests"] if x["code"] == code}
        def annual_map(report):
            return {str(r.get("REPORT_DATE", ""))[:4]: r
                    for r in reports.get(report, {}).get("annualRows", [])}
        income = annual_map("RPT_F10_FINANCE_GINCOME")
        main = annual_map("RPT_F10_FINANCE_MAINFINADATA")
        dupont = annual_map("RPT_F10_FINANCE_DUPONT")
        cash = annual_map("RPT_F10_FINANCE_GCASHFLOW")
        common = sorted(set(income) & set(main) & set(dupont) & set(cash))[-3:]
        rows = []
        for year in common:
            inc, mn, dp, cf = income[year], main[year], dupont[year], cash[year]
            deduct, parent = inc.get("DEDUCT_PARENT_NETPROFIT"), inc.get("PARENT_NETPROFIT")
            ocf, capex = cf.get("NETCASH_OPERATE"), cf.get("CONSTRUCT_LONG_ASSET")
            fcf = ocf - abs(capex) if isinstance(ocf, (int, float)) and isinstance(capex, (int, float)) else None
            rows.append({
                "year": year, "deductParentNetProfit": deduct, "parentNetProfit": parent,
                "ROEJQ": mn.get("ROEJQ"), "ROIC": mn.get("ROIC"),
                "ROE_Dupont": dp.get("ROE"), "equityMultiplier": dp.get("EQUITY_MULTIPLIER"),
                "netCashOperate": ocf, "constructLongAsset": capex, "FCF": fcf,
                "FCF_to_parentNetProfit_pct": fcf / parent * 100 if isinstance(fcf, (int, float)) and isinstance(parent, (int, float)) and parent > 0 else None,
            })
        growth = []
        for idx in range(1, len(rows)):
            prev, cur = rows[idx-1], rows[idx]
            a, b = prev.get("deductParentNetProfit"), cur.get("deductParentNetProfit")
            growth.append({"from": prev["year"], "to": cur["year"],
                           "growthPct": (b / a - 1) * 100 if isinstance(a, (int, float)) and isinstance(b, (int, float)) and a > 0 else None})
        by_stock[code] = {"annualData": rows, "consecutiveAnnualAdjustedProfitGrowth": growth}
    output["annualCrossCheck"] = by_stock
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
