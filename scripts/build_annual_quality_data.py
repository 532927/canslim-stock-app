#!/usr/bin/env python3
"""Build a static, auditable annual-financial dataset from Eastmoney's public API.

A stock is marked complete only when all four reports contain the same latest
three complete fiscal-year records and every required source field is numeric.
Missing data remains unknown; this builder never infers a pass.
"""
import concurrent.futures
import json
import math
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MEMBERS = ROOT / "data" / "sw_industry_members.json"
OUTPUT = ROOT / "data" / "financial_annual_quality.json"
BASE = "https://datacenter.eastmoney.com/securities/api/data/v1/get"
REPORTS = {
    "income": "RPT_F10_FINANCE_GINCOME",
    "main": "RPT_F10_FINANCE_MAINFINADATA",
    "dupont": "RPT_F10_FINANCE_DUPONT",
    "cashflow": "RPT_F10_FINANCE_GCASHFLOW",
}
REQUIRED = {
    "income": ("DEDUCT_PARENT_NETPROFIT", "PARENT_NETPROFIT"),
    "main": ("ROEJQ", "ROIC"),
    "dupont": ("EQUITY_MULTIPLIER",),
    "cashflow": ("NETCASH_OPERATE", "CONSTRUCT_LONG_ASSET"),
}
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131 Safari/537.36",
    "Referer": "https://emweb.securities.eastmoney.com/",
    "Accept": "application/json, text/plain, */*",
}
WORKERS = 6
RETRIES = 3


def finite(value):
    try:
        n = float(value)
        return math.isfinite(n)
    except (TypeError, ValueError):
        return False


def annual_rows(rows):
    selected = {}
    for row in rows:
        raw = str(row.get("REPORT_DATE") or row.get("REPORTDATE") or "")
        if len(raw) < 10 or raw[5:10] != "12-31":
            continue
        year = raw[:4]
        if year.isdigit():
            selected[year] = row
    return {year: selected[year] for year in sorted(selected)[-3:]}


def fetch_report(secucode, report_name):
    params = {
        "reportName": report_name,
        "columns": "ALL",
        "filter": f'(SECUCODE="{secucode}")',
        "pageNumber": "1",
        "pageSize": "40",
        "sortTypes": "-1",
        "sortColumns": "REPORT_DATE",
        "source": "HSF10",
        "client": "PC",
    }
    url = BASE + "?" + urllib.parse.urlencode(params)
    last_error = None
    for attempt in range(RETRIES):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=30) as response:
                if response.status != 200:
                    raise RuntimeError(f"HTTP {response.status}")
                obj = json.loads(response.read().decode("utf-8-sig"))
            result = obj.get("result") or {}
            rows = result.get("data")
            if rows is None and isinstance(obj.get("data"), dict):
                rows = obj["data"].get("data")
            if rows is None and isinstance(obj.get("data"), list):
                rows = obj["data"]
            if not isinstance(rows, list) or not rows:
                raise RuntimeError("empty or unexpected response")
            return annual_rows(rows)
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            if attempt + 1 < RETRIES:
                time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(last_error or "request failed")


def compact_row(row, fields):
    out = {}
    for field in fields:
        value = row.get(field)
        out[field] = float(value) if finite(value) else None
    out["REPORT_DATE"] = str(row.get("REPORT_DATE") or row.get("REPORTDATE") or "")[:10]
    return out


def process_stock(item):
    code, meta = item
    code = str(code)
    secucode = code if code.endswith((".SH", ".SZ", ".BJ")) else ""
    if not secucode:
        return code, {"status": "unknown", "error": "invalid security code"}
    result = {"industry": meta if isinstance(meta, dict) else {}}
    try:
        for key, report_name in REPORTS.items():
            rows = fetch_report(secucode, report_name)
            time.sleep(0.12)
            fields = REQUIRED[key]
            result[key] = {
                year: compact_row(row, fields)
                for year, row in rows.items()
            }
        year_sets = [set(result[key]) for key in REPORTS]
        common = sorted(set.intersection(*year_sets))[-3:] if year_sets else []
        if len(common) < 3 or any(
            not all(result[k].get(y, {}).get(field) is not None for field in REQUIRED[k])
            for k in REPORTS for y in common
        ):
            result["status"] = "partial"
            result["commonYears"] = common
            result["error"] = "three consecutive annual rows or required fields missing"
        else:
            result["status"] = "complete"
            result["commonYears"] = common
    except Exception as exc:
        result["status"] = "unknown"
        result["error"] = str(exc)[:300]
    return code, result


def main():
    members = json.loads(MEMBERS.read_text(encoding="utf-8"))
    stocks = members.get("stocks") or {}
    if len(stocks) < 3000:
        raise RuntimeError(f"SW universe mapping incomplete: {len(stocks)} stocks")
    tasks = sorted(stocks.items())
    results = {}
    failures = []
    done = 0
    print(f"Building annual financial dataset for {len(tasks)} stocks with {WORKERS} workers")
    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {pool.submit(process_stock, item): item[0] for item in tasks}
        for future in concurrent.futures.as_completed(futures):
            code = futures[future]
            try:
                key, value = future.result()
                results[key] = value
                if value.get("status") != "complete":
                    failures.append({"code": key, "status": value.get("status"), "error": value.get("error", "")})
            except Exception as exc:
                results[code] = {"status": "unknown", "error": str(exc)[:300]}
                failures.append({"code": code, "status": "unknown", "error": str(exc)[:300]})
            done += 1
            if done % 100 == 0 or done == len(tasks):
                complete = sum(1 for x in results.values() if x.get("status") == "complete")
                print(f"Progress {done}/{len(tasks)}; complete={complete}; unknown_or_partial={done-complete}")

    complete_count = sum(1 for x in results.values() if x.get("status") == "complete")
    payload = {
        "schemaVersion": 1,
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "source": BASE,
        "method": "GitHub Actions direct HTTPS; four Eastmoney financial report tables; no browser CORS proxy",
        "universeCount": len(tasks),
        "completeCount": complete_count,
        "partialOrUnknownCount": len(tasks) - complete_count,
        "coveragePct": round(complete_count / len(tasks) * 100, 2),
        "requiredFields": REQUIRED,
        "stocks": results,
        "failureSamples": failures[:100],
    }
    temp = OUTPUT.with_suffix(".json.tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    temp.replace(OUTPUT)
    print(json.dumps({
        "generatedAt": payload["generatedAt"],
        "universeCount": payload["universeCount"],
        "completeCount": payload["completeCount"],
        "partialOrUnknownCount": payload["partialOrUnknownCount"],
        "coveragePct": payload["coveragePct"],
        "failureSamples": failures[:20],
        "outputBytes": OUTPUT.stat().st_size,
    }, ensure_ascii=False, indent=2))
    if complete_count < 1:
        raise SystemExit("No complete annual financial records generated")


if __name__ == "__main__":
    main()
