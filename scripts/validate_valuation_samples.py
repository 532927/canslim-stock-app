#!/usr/bin/env python3
"""Live sample validation for PE(TTM), PS(TTM), PB and PEG on representative A-shares."""
import json
import math
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

BASE = "https://datacenter.eastmoney.com/securities/api/data/v1/get"
SAMPLES = {
    "600519.SH": "贵州茅台",
    "000538.SZ": "云南白药",
    "601318.SH": "中国平安",
}
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131 Safari/537.36",
    "Referer": "https://emweb.securities.eastmoney.com/",
    "Accept": "application/json, text/plain, */*",
}


def get_json(url, attempts=5):
    last_error = None
    for attempt in range(attempts):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=35) as response:
                if response.status != 200:
                    raise RuntimeError(f"HTTP {response.status}")
                payload = json.loads(response.read().decode("utf-8-sig"))
                if not isinstance(payload, dict):
                    raise RuntimeError("unexpected JSON response")
                return payload
        except Exception as exc:
            last_error = exc
            if attempt + 1 < attempts:
                time.sleep(min(2 ** attempt, 12))
    raise RuntimeError(f"source unavailable after {attempts} attempts: {last_error}")


def num(row, *keys):
    for key in keys:
        value = row.get(key)
        try:
            result = float(value)
            if math.isfinite(result):
                return result
        except (TypeError, ValueError):
            pass
    return None


def quote(code):
    market, ticker = code.split(".")
    secid = ("1" if market == "SH" else "0") + "." + ticker
    params = urllib.parse.urlencode({
        "secids": secid, "fltt": "2", "invt": "2",
        "fields": "f2,f12,f14,f20,f23,f115,f116,f162,f164,f167",
    })
    payload = get_json("https://push2.eastmoney.com/api/qt/ulist.np/get?" + params)
    rows = (payload.get("data") or {}).get("diff") or []
    if not rows:
        raise RuntimeError("quote list endpoint returned no rows")
    data = rows[0]
    return {
        "code": data.get("f12"), "name": data.get("f14"),
        "price": num(data, "f2"), "totalMarketCap": num(data, "f116", "f20"),
        "peTtmReported": num(data, "f164", "f115"), "peDynamicReported": num(data, "f162"),
        "pbReported": num(data, "f167", "f23"),
        "endpoint": "push2 /qt/ulist.np/get",
    }

def statement_rows(code, suffix):
    errors = []
    industry_prefixes = ["G", "B", "I", "S"]
    for prefix in industry_prefixes:
        report_name = "RPT_F10_FINANCE_" + prefix + suffix
        params = urllib.parse.urlencode({
            "reportName": report_name, "columns": "ALL",
            "filter": f'(SECUCODE="{code}")',
            "pageNumber": "1", "pageSize": "12",
            "sortTypes": "-1", "sortColumns": "REPORT_DATE",
            "source": "HSF10", "client": "PC",
        })
        try:
            payload = get_json(BASE + "?" + params)
            result = payload.get("result") or {}
            rows = result.get("data")
            if rows is None and isinstance(payload.get("data"), dict):
                rows = payload["data"].get("data")
            if isinstance(rows, list):
                rows = [r for r in rows if len(str(r.get("REPORT_DATE", ""))) >= 10]
                if rows:
                    rows.sort(key=lambda r: str(r.get("REPORT_DATE", "")), reverse=True)
                    return report_name, rows, errors
            errors.append(report_name + ": no rows")
        except Exception as exc:
            errors.append(report_name + ": " + str(exc)[:180])
        time.sleep(0.15)
    return None, [], errors


def ttm(rows, fields):
    rows = sorted(rows, key=lambda r: str(r.get("REPORT_DATE", "")), reverse=True)
    if not rows:
        return None, None
    latest = rows[0]
    date = str(latest.get("REPORT_DATE", ""))[:10]
    if len(date) != 10:
        return None, date
    year, month = int(date[:4]), int(date[5:7])
    if month == 12:
        return num(latest, *fields), date
    annual = next((r for r in rows if str(r.get("REPORT_DATE", ""))[:10] == f"{year-1}-12-31"), None)
    prior = next((r for r in rows if str(r.get("REPORT_DATE", ""))[:10] == f"{year-1}{date[4:]}"), None)
    if annual is None or prior is None:
        return None, date
    for field in fields:
        values = [num(r, field) for r in (latest, annual, prior)]
        if all(v is not None for v in values):
            return values[1] + values[0] - values[2], date
    return None, date


def validate(code, name):
    q = quote(code)
    income_name, income, income_errors = statement_rows(code, "INCOME")
    balance_name, balance, balance_errors = statement_rows(code, "BALANCE")
    profit, income_period = ttm(income, ("PARENT_NETPROFIT",))
    revenue, _ = ttm(income, ("TOTAL_OPERATE_INCOME", "OPERATE_INCOME"))
    latest_balance = balance[0] if balance else {}
    equity = num(latest_balance, "TOTAL_PARENT_EQUITY", "PARENT_EQUITY_BALANCE")
    annual = [r for r in income if str(r.get("REPORT_DATE", "")).endswith("-12-31")]
    annual.sort(key=lambda r: str(r.get("REPORT_DATE", "")), reverse=True)
    growth = None
    if len(annual) >= 2:
        current = num(annual[0], "DEDUCT_PARENT_NETPROFIT")
        previous = num(annual[1], "DEDUCT_PARENT_NETPROFIT")
        if current is not None and previous is not None and current > 0 and previous > 0:
            growth = (current / previous - 1) * 100
    cap = q["totalMarketCap"]
    return {
        "name": name, "code": code, "quote": q,
        "incomeReport": income_name, "balanceReport": balance_name,
        "incomeReportDates": [r.get("REPORT_DATE") for r in income],
        "balanceLatestDate": latest_balance.get("REPORT_DATE"),
        "fieldPresence": {
            "PARENT_NETPROFIT": any("PARENT_NETPROFIT" in r for r in income),
            "DEDUCT_PARENT_NETPROFIT": any("DEDUCT_PARENT_NETPROFIT" in r for r in income),
            "TOTAL_OPERATE_INCOME": any("TOTAL_OPERATE_INCOME" in r for r in income),
            "OPERATE_INCOME": any("OPERATE_INCOME" in r for r in income),
            "TOTAL_PARENT_EQUITY": "TOTAL_PARENT_EQUITY" in latest_balance,
            "PARENT_EQUITY_BALANCE": "PARENT_EQUITY_BALANCE" in latest_balance,
        },
        "computed": {
            "ttmPeriod": income_period,
            "ttmParentNetProfit": profit,
            "ttmRevenue": revenue,
            "latestParentEquity": equity,
            "peTtm": cap / profit if cap and profit and profit > 0 else None,
            "psTtm": cap / revenue if cap and revenue and revenue > 0 else None,
            "pb": cap / equity if cap and equity and equity > 0 else None,
            "annualAdjustedProfitGrowthPct": growth,
            "peg": (cap / profit) / growth if cap and profit and profit > 0 and growth and growth > 0 else None,
        },
        "errors": income_errors + balance_errors,
    }


def main():
    results = {}
    for code, name in SAMPLES.items():
        try:
            results[code] = validate(code, name)
        except Exception as exc:
            results[code] = {"name": name, "code": code, "error": str(exc)}
    report = {
        "schemaVersion": 1,
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": "Eastmoney quote stock/get + F10 income/balance statements",
        "formula": {
            "PE_TTM": "total market cap / (prior FY + current YTD - prior-year same-period YTD parent net profit)",
            "PS_TTM": "total market cap / same-period TTM operating revenue",
            "PB": "total market cap / latest reported consolidated parent equity",
            "PEG": "PE_TTM / latest two complete annual adjusted parent net-profit growth percentage",
        },
        "samples": results,
    }
    Path("data/valuation_sample_validation.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    failed = [code for code, row in results.items() if row.get("error") or not row.get("quote", {}).get("totalMarketCap")]
    if failed:
        raise SystemExit("sample validation failed for: " + ", ".join(failed))


if __name__ == "__main__":
    main()
