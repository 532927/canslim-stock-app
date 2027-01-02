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


def get_json(url, attempts=2):
    last_error = None
    encoded = urllib.parse.quote(url, safe="")
    candidates = [url, "https://api.allorigins.win/raw?url=" + encoded,
        "https://corsproxy.io/?url=" + encoded,
        "https://api.codetabs.com/v1/proxy?quest=" + encoded,
        "https://proxy.cors.dev/" + url]
    for candidate in candidates:
        for attempt in range(attempts):
            try:
                req = urllib.request.Request(candidate, headers=HEADERS)
                with urllib.request.urlopen(req, timeout=25) as response:
                    if response.status != 200:
                        raise RuntimeError(f"HTTP {response.status}")
                    payload = json.loads(response.read().decode("utf-8-sig"))
                    if not isinstance(payload, dict):
                        raise RuntimeError("unexpected JSON response")
                    return payload
            except Exception as exc:
                last_error = exc
                if attempt + 1 < attempts:
                    time.sleep(1 + attempt)
    raise RuntimeError(f"source unavailable after proxy retries: {last_error}")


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
        "secid": secid, "fields": "f43,f57,f58,f86,f116,f164,f167",
    })
    quote_urls = [
        ("https://push2.eastmoney.com/api/qt/stock/get?" + params, "Eastmoney /qt/stock/get"),
        ("https://push2.eastmoney.com/api/qt/ulist.np/get?" + urllib.parse.urlencode({"secids": secid, "fltt": "2", "invt": "2", "fields": "f2,f12,f14,f116,f164,f167"}), "Eastmoney /qt/ulist.np/get"),
    ]
    for url, label in quote_urls:
        try:
            payload = get_json(url)
            data = payload.get("data") or {}
            if isinstance(data.get("diff"), list) and data["diff"]:
                data = data["diff"][0]
                price = num(data, "f2")
                code_value, name_value = data.get("f12"), data.get("f14")
            else:
                price = (num(data, "f43") or 0) / 100
                code_value, name_value = data.get("f57"), data.get("f58")
            cap = num(data, "f116")
            if cap and price:
                return {"code": code_value, "name": name_value, "price": price,
                    "totalMarketCap": cap, "peTtmReported": num(data, "f164"),
                    "pbReported": num(data, "f167"), "endpoint": label}
        except Exception:
            continue

    # Tencent fallback: field 45 (index 44) is total market cap in RMB 100m.
    symbol = ("sh" if market == "SH" else "sz") + ticker
    raw = None
    target = "https://qt.gtimg.cn/q=" + symbol
    encoded = urllib.parse.quote(target, safe="")
    candidates = [target, "https://api.allorigins.win/raw?url=" + encoded,
        "https://corsproxy.io/?url=" + encoded,
        "https://api.codetabs.com/v1/proxy?quest=" + encoded,
        "https://proxy.cors.dev/" + target]
    last_error = None
    for candidate in candidates:
        try:
            req = urllib.request.Request(candidate, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=20) as response:
                raw = response.read().decode("gbk", errors="replace")
            if raw:
                break
        except Exception as exc:
            last_error = exc
    if not raw:
        raise RuntimeError("Eastmoney and Tencent quote endpoints both unavailable: " + str(last_error))
    match = __import__("re").search(r'v_' + symbol + r'="([^"]*)"', raw)
    if not match:
        raise RuntimeError("Eastmoney and Tencent quote endpoints both unavailable")
    fields = match.group(1).split("~")
    if len(fields) < 46 or fields[2] != ticker:
        raise RuntimeError("Tencent quote response has incomplete or mismatched fields")
    cap_yi = num({"v": fields[44]}, "v")
    price = num({"v": fields[3]}, "v")
    if not cap_yi or not price:
        raise RuntimeError("Tencent quote missing price or total market cap")
    return {
        "code": ticker, "name": fields[1], "price": price,
        "totalMarketCap": cap_yi * 100_000_000,
        "peTtmReported": None,
        "pbReported": None,
        "endpoint": "Tencent qt.gtimg.cn fallback (price + total market cap only)",
    }


def statement_rows(code, suffix):
    errors = []
    industry_prefixes = ["G", "B", "I", "S"]
    endpoints = [
        BASE,
        "https://datacenter.eastmoney.com/api/data/v1/get",
        "https://datacenter-web.eastmoney.com/api/data/v1/get",
    ]
    for prefix in industry_prefixes:
        report_name = "RPT_F10_FINANCE_" + prefix + suffix
        params = urllib.parse.urlencode({
            "reportName": report_name, "columns": "ALL",
            "filter": f'(SECUCODE="{code}")',
            "pageNumber": "1", "pageSize": "12",
            "sortTypes": "-1", "sortColumns": "REPORT_DATE",
            "source": "HSF10", "client": "PC",
        })
        for endpoint in endpoints:
            try:
                payload = get_json(endpoint + "?" + params, attempts=2)
                result = payload.get("result") or {}
                rows = result.get("data")
                if rows is None and isinstance(payload.get("data"), dict):
                    rows = payload["data"].get("data")
                if isinstance(rows, list):
                    rows = [r for r in rows if len(str(r.get("REPORT_DATE", ""))) >= 10]
                    if rows:
                        rows.sort(key=lambda r: str(r.get("REPORT_DATE", "")), reverse=True)
                        return report_name, rows, errors
                errors.append(report_name + "@" + endpoint + ": no rows")
            except Exception as exc:
                errors.append(report_name + "@" + endpoint + ": " + str(exc)[:140])
            time.sleep(0.1)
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
        "source": "Eastmoney quote stock/get (Tencent quote fallback) + Eastmoney F10 statement endpoints",
        "formula": {
            "PE_TTM": "total market cap / (prior FY + current YTD - prior-year same-period YTD parent net profit); no Tencent dynamic-PE substitution",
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
