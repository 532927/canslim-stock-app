#!/usr/bin/env python3
"""Probe candidate Eastmoney fields for supplementary financial metrics.

Discovery run refreshed 2027-01-02.

This is discovery-only: it records raw field names and sample values, and does
not mark any candidate as production-valid without later reconciliation.
"""
import json
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "supplementary_metric_field_probe.json"
BASE = "https://datacenter.eastmoney.com/securities/api/data/v1/get"
SAMPLES = ["600519.SH", "600900.SH", "601318.SH", "000001.SZ", "000538.SZ", "920160.BJ"]
REPORTS = {
    "balance": "RPT_F10_FINANCE_GBALANCE",
    "income": "RPT_F10_FINANCE_GINCOME",
    "cashflow": "RPT_F10_FINANCE_GCASHFLOW",
    "dividend_a": "RPT_SHAREBONUS_DET",
    "dividend_b": "RPT_F10_DIVIDEND",
}
KEYWORDS = (
    "ASSET", "LIABIL", "DEBT", "LOAN", "BORROW", "BOND", "CASH", "MONETARY",
    "CASH_EQUIVALENT", "EBITDA", "EBIT", "INTEREST", "TAX", "DEPRECIATION",
    "AMORTIZE", "OPERATE_INCOME", "OPERATE_PROFIT", "TOTAL_PROFIT", "REVENUE",
    "RD", "RESEARCH", "DEVELOP", "EQUITY", "PARENT", "DIVIDEND", "BONUS", "CASHBONUS", "EXRIGHT", "DIVIDENT", "ASSIGN_PROGRESS", "IMPL_PLAN_PROFILE", "NOTICE_DATE", "PLAN_NOTICE_DATE",
    "REPORT_DATE", "TOTAL_SHARES", "SHARE_CAPITAL", "PER_SHARE", "NETCASH", "BASIC_EPS",
)
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131 Safari/537.36",
    "Referer": "https://emweb.securities.eastmoney.com/",
    "Accept": "application/json, text/plain, */*",
}


def fetch(code, report):
    params = {
        "reportName": report, "columns": "ALL",
        "filter": f'(SECUCODE="{code}")',
        "pageNumber": "1", "pageSize": "60" if report == "RPT_SHAREBONUS_DET" else "8",
        "sortTypes": "-1", "sortColumns": "REPORT_DATE",
        "source": "HSF10", "client": "PC",
    }
    url = BASE + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=18) as response:
        obj = json.loads(response.read().decode("utf-8-sig"))
    result = obj.get("result") or {}
    rows = result.get("data")
    if rows is None and isinstance(obj.get("data"), dict):
        rows = obj["data"].get("data")
    if rows is None and isinstance(obj.get("data"), list):
        rows = obj["data"]
    if not isinstance(rows, list):
        return []
    return rows


def main():
    evidence = {}
    for code in SAMPLES:
        evidence[code] = {}
        for kind, report in REPORTS.items():
            try:
                rows = fetch(code, report)
                fields = sorted({key for row in rows for key in row})
                matches = [key for key in fields if any(word in key.upper() for word in KEYWORDS)]
                sample_rows = []
                for row in rows[:3]:
                    sample_rows.append({
                        key: row.get(key) for key in matches
                        if key in row and row.get(key) is not None
                    })
                annual_rows = [
                    row for row in rows
                    if str(row.get("REPORT_DATE") or row.get("REPORTDATE") or "")[:10].endswith("-12-31")
                ]
                annual_samples = []
                for row in annual_rows[:4]:
                    annual_samples.append({
                        key: row.get(key) for key in matches
                        if key in row and row.get(key) is not None
                    })
                evidence[code][kind] = {
                    "reportName": report, "rowCount": len(rows),
                    "candidateFields": matches, "sampleRows": sample_rows,
                    "annualRowCount": len(annual_rows), "annualSamples": annual_samples,
                    "status": "response" if rows else "empty",
                }
            except Exception as exc:
                evidence[code][kind] = {
                    "reportName": report, "status": "error",
                    "error": f"{type(exc).__name__}: {exc}"[:250],
                }
            time.sleep(0.15)
    payload = {
        "schemaVersion": 1,
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "purpose": "field discovery only; not production validated",
        "samples": SAMPLES,
        "reports": REPORTS,
        "evidence": evidence,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "generatedAt": payload["generatedAt"],
        "sampleCount": len(SAMPLES),
        "responses": sum(1 for stock in evidence.values() for item in stock.values() if item["status"] == "response"),
        "empty": sum(1 for stock in evidence.values() for item in stock.values() if item["status"] == "empty"),
        "errors": sum(1 for stock in evidence.values() for item in stock.values() if item["status"] == "error"),
        "output": str(OUT),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
