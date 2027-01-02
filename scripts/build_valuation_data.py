#!/usr/bin/env python3
"""Incrementally attach quarterly income and latest balance rows for valuation metrics."""
import concurrent.futures
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

DATA_PATH = "data/financial_annual_quality.json"
BASE = "https://datacenter.eastmoney.com/securities/api/data/v1/get"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131 Safari/537.36",
    "Referer": "https://emweb.securities.eastmoney.com/",
    "Accept": "application/json, text/plain, */*",
}
WORKERS = 4
RETRIES = 2
PAGE_SIZE = 16
INCOME_FIELDS = ("PARENT_NETPROFIT", "DEDUCT_PARENT_NETPROFIT", "OPERATE_INCOME", "TOTAL_OPERATE_INCOME", "RESEARCH_EXPENSE", "OPERATE_PROFIT", "EBIT", "EBITDA", "INTEREST_EXPENSE", "FINANCE_EXPENSE")
BALANCE_FIELDS = ("TOTAL_PARENT_EQUITY", "TOTAL_EQUITY", "PARENT_EQUITY_BALANCE", "TOTAL_ASSETS", "TOTAL_LIABILITIES", "SHARE_CAPITAL", "MONETARYFUNDS", "SHORT_LOAN", "LONG_LOAN", "BOND_PAYABLE", "SHORT_BOND_PAYABLE", "BORROW_FUND", "LEASE_LIABILITIES", "LEASE_LIAB", "TOTAL_INTEREST_BEARING_DEBT", "INTEREST_BEARING_DEBT")
CASHFLOW_FIELDS = ("NETCASH_OPERATE", "CONSTRUCT_LONG_ASSET", "IA_AMORTIZE", "LPE_AMORTIZE", "USERIGHT_ASSET_AMORTIZE", "DEFER_INCOME_AMORTIZE", "DEPRECIATION", "DEPRECIATION_EXPENSE", "FIXED_ASSET_DEPRECIATION", "DEPRECIATION_AMORTIZATION")
DIVIDEND_FIELDS = ("SECURITY_CODE", "REPORT_DATE", "PRETAX_BONUS_RMB", "TOTAL_SHARES", "ASSIGN_PROGRESS", "EX_DIVIDEND_DATE", "EQUITY_RECORD_DATE", "NOTICE_DATE", "PLAN_NOTICE_DATE", "IMPL_PLAN_PROFILE")


def finite(value):
    try:
        number = float(value)
        return number == number and abs(number) != float("inf")
    except (TypeError, ValueError):
        return False


def request_json(url, attempts=3):
    encoded = urllib.parse.quote(url, safe="")
    candidates = [
        url,
        "https://datacenter.eastmoney.com/api/data/v1/get?" + url.split("?", 1)[1],
        "https://datacenter-web.eastmoney.com/api/data/v1/get?" + url.split("?", 1)[1],
        "https://api.allorigins.win/raw?url=" + encoded,
        "https://corsproxy.io/?url=" + encoded,
    ]
    last_error = "request failed"
    for candidate in candidates:
        for attempt in range(attempts if candidate == url else 1):
            try:
                request = urllib.request.Request(candidate, headers=HEADERS)
                with urllib.request.urlopen(request, timeout=25) as response:
                    if response.status != 200:
                        raise RuntimeError(f"HTTP {response.status}")
                    payload = json.loads(response.read().decode("utf-8-sig"))
                if not isinstance(payload, dict):
                    raise RuntimeError("unexpected JSON payload")
                return payload
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                if attempt + 1 < attempts:
                    time.sleep(min(2 ** attempt, 4))
    raise RuntimeError(last_error)


def fetch_rows(secucode, report_name):
    params = {
        "reportName": report_name,
        "columns": "ALL",
        "filter": f'(SECUCODE="{secucode}")',
        "pageNumber": "1",
        "pageSize": str(PAGE_SIZE),
        "sortTypes": "-1",
        "sortColumns": "REPORT_DATE",
        "source": "HSF10",
        "client": "PC",
    }
    url = BASE + "?" + urllib.parse.urlencode(params)
    payload = request_json(url, attempts=RETRIES + 1)
    result = payload.get("result") or {}
    rows = result.get("data")
    if rows is None and isinstance(payload.get("data"), dict):
        rows = payload["data"].get("data")
    if rows is None and isinstance(payload.get("data"), list):
        rows = payload["data"]
    if not isinstance(rows, list) or not rows:
        raise RuntimeError("empty or unexpected response")
    clean = []
    for row in rows:
        report_date = str(row.get("REPORT_DATE") or row.get("REPORTDATE") or "")[:10]
        if not re.match(r"^20\d{2}-\d{2}-\d{2}$", report_date):
            continue
        clean.append((report_date, row))
    clean.sort(key=lambda item: item[0], reverse=True)
    unique = {}
    for report_date, row in clean:
        unique.setdefault(report_date, row)
    field_set = (
        INCOME_FIELDS if report_name.endswith(("GINCOME", "BINCOME", "IINCOME", "SINCOME"))
        else CASHFLOW_FIELDS if report_name.endswith(("GCASHFLOW", "BCASHFLOW", "ICASHFLOW", "SCASHFLOW"))
        else BALANCE_FIELDS
    )
    return [
        {**{field: (float(row[field]) if finite(row.get(field)) else None) for field in field_set},
         "REPORT_DATE": report_date}
        for report_date, row in list(unique.items())[:16]
    ]


def fetch_dividends(secucode):
    code = secucode.split(".")[0]
    params = {
        "reportName": "RPT_SHAREBONUS_DET", "columns": "ALL",
        "filter": f'(SECURITY_CODE="{code}")', "pageNumber": "1",
        "pageSize": "100", "sortTypes": "-1", "sortColumns": "EX_DIVIDEND_DATE",
        "source": "HSF10", "client": "PC",
    }
    url = BASE + "?" + urllib.parse.urlencode(params)
    payload = request_json(url, attempts=RETRIES + 1)
    result = payload.get("result") or {}
    rows = result.get("data")
    if rows is None and isinstance(payload.get("data"), dict):
        rows = payload["data"].get("data")
    if rows is None and isinstance(payload.get("data"), list):
        rows = payload["data"]
    if not isinstance(rows, list):
        raise RuntimeError("empty or unexpected dividend response")
    out = []
    for row in rows:
        ex_date = str(row.get("EX_DIVIDEND_DATE") or "")[:10]
        if not re.match(r"^20\d{2}-\d{2}-\d{2}$", ex_date):
            continue
        out.append({
            "REPORT_DATE": str(row.get("REPORT_DATE") or "")[:10],
            "EX_DIVIDEND_DATE": ex_date,
            "EQUITY_RECORD_DATE": str(row.get("EQUITY_RECORD_DATE") or "")[:10],
            "NOTICE_DATE": str(row.get("NOTICE_DATE") or "")[:10],
            "PLAN_NOTICE_DATE": str(row.get("PLAN_NOTICE_DATE") or "")[:10],
            "PRETAX_BONUS_RMB": float(row["PRETAX_BONUS_RMB"]) if finite(row.get("PRETAX_BONUS_RMB")) else None,
            "DIVIDENT_RATIO": float(row["DIVIDENT_RATIO"]) if finite(row.get("DIVIDENT_RATIO")) else None,
            "TOTAL_SHARES": float(row["TOTAL_SHARES"]) if finite(row.get("TOTAL_SHARES")) else None,
            "ASSIGN_PROGRESS": str(row.get("ASSIGN_PROGRESS") or ""),
            "IMPL_PLAN_PROFILE": str(row.get("IMPL_PLAN_PROFILE") or ""),
        })
    return out


def fetch_stock(item):
    code, stock_meta = item
    code = str(code)
    if not re.match(r"^\d{6}\.(SH|SZ|BJ)$", code):
        return code, None, None, None, None, "invalid security code"
    meta = stock_meta.get("industry") if isinstance(stock_meta, dict) else {}
    meta = meta if isinstance(meta, dict) else {}
    industry = " ".join(str(meta.get(k, "")) for k in ("l2", "l3"))
    prefix = "B" if "银行" in industry else "I" if "保险" in industry else "S" if "证券" in industry else "G"
    income = balance = cashflow = dividends = None
    errors = []
    for label, report, setter in (
        ("income", f"RPT_F10_FINANCE_{prefix}INCOME", "income"),
        ("balance", f"RPT_F10_FINANCE_{prefix}BALANCE", "balance"),
        ("cashflow", f"RPT_F10_FINANCE_{prefix}CASHFLOW", "cashflow"),
    ):
        try:
            rows = fetch_rows(code, report)
            if setter == "income": income = rows
            elif setter == "balance": balance = rows
            else: cashflow = rows
        except Exception as exc:
            errors.append(label + ": " + str(exc)[:100])
        time.sleep(0.08)
    try:
        dividends = fetch_dividends(code)
    except Exception as exc:
        errors.append("dividend: " + str(exc)[:100])
    return code, income, balance, cashflow, dividends, "; ".join(errors) if errors else None


def has_ttm_input(rows, fields):
    dated = sorted(
        [row for row in (rows or []) if re.match(r"^20\d{2}-\d{2}-\d{2}$", str(row.get("REPORT_DATE", "")))],
        key=lambda row: row["REPORT_DATE"], reverse=True
    )
    if not dated:
        return False
    latest = dated[0]
    date = latest["REPORT_DATE"]
    year, month = int(date[:4]), int(date[5:7])
    if month == 12:
        return any(finite(latest.get(field)) for field in fields)
    annual = next((row for row in dated if row["REPORT_DATE"] == f"{year-1}-12-31"), None)
    prior = next((row for row in dated if row["REPORT_DATE"] == f"{year-1}{date[4:]}"), None)
    if annual is None or prior is None:
        return False
    # A fallback is valid only when the same source field exists for all three
    # comparable periods; never mix revenue/profit fields across reports.
    return any(all(finite(row.get(field)) for row in (latest, annual, prior)) for field in fields)


def should_refresh_valuation(stock, now=None):
    now = now or datetime.now(timezone.utc)
    stamp = str(stock.get("valuationRefreshedAt") or "")
    try:
        refreshed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if refreshed.tzinfo is None:
            refreshed = refreshed.replace(tzinfo=timezone.utc)
    except ValueError:
        return True
    unavailable = (
        stock.get("valuationDataVersion") != 1
        or stock.get("valuationIncomeStatus") != "available"
        or stock.get("valuationBalanceStatus") != "available"
        or stock.get("valuationCashflowStatus") != "available"
        or stock.get("dividendEventsStatus") != "available"
    )
    retry_days = 7 if unavailable else 30
    return (now - refreshed).total_seconds() >= retry_days * 86400


def save_dataset_atomic(dataset):
    directory = os.path.dirname(DATA_PATH) or "."
    os.makedirs(directory, exist_ok=True)
    fd, temporary_path = tempfile.mkstemp(prefix=".financial-valuation-", suffix=".json", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(dataset, handle, ensure_ascii=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, DATA_PATH)
    except Exception:
        try:
            os.unlink(temporary_path)
        except OSError:
            pass
        raise


def commit_valuation_checkpoint():
    subprocess.run(["git", "add", DATA_PATH], check=True)
    changed = subprocess.run(["git", "diff", "--cached", "--quiet"])
    if changed.returncode == 0:
        return
    subprocess.run(["git", "commit", "-m", "Checkpoint quarterly valuation data build"], check=True)
    for attempt in range(1, 4):
        subprocess.run(["git", "fetch", "origin", "main"], check=True)
        rebase = subprocess.run(["git", "rebase", "origin/main"])
        if rebase.returncode != 0:
            subprocess.run(["git", "rebase", "--abort"], check=False)
            raise RuntimeError("Valuation checkpoint rebase conflict; refusing to overwrite newer data")
        pushed = subprocess.run(["git", "push", "origin", "HEAD:main"])
        if pushed.returncode == 0:
            return
        print(f"Valuation checkpoint push attempt {attempt}/3 failed; retrying", flush=True)
    raise RuntimeError("Could not push valuation checkpoint after 3 attempts")


def main():
    with open(DATA_PATH, "r", encoding="utf-8") as handle:
        dataset = json.load(handle)
    stocks = dataset.get("stocks")
    if not isinstance(stocks, dict):
        raise RuntimeError("financial dataset has no stocks object")

    tasks = [(code, stock) for code, stock in stocks.items() if should_refresh_valuation(stock)]
    print(f"Valuation records already complete: {len(stocks) - len(tasks)}/{len(stocks)}", flush=True)
    updated = 0
    failed = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {pool.submit(fetch_stock, item): item[0] for item in tasks}
        for done, future in enumerate(concurrent.futures.as_completed(futures), 1):
            code, income, balance, cashflow, dividends, error = future.result()
            stock = stocks[code]
            if income is not None:
                stock["valuationIncome"] = income
            if balance is not None:
                stock["valuationBalance"] = balance
            if cashflow is not None:
                stock["valuationCashflow"] = cashflow
            if dividends is not None:
                stock["dividendEvents"] = dividends
            stock["valuationIncomeStatus"] = "available" if income else "unavailable"
            stock["valuationBalanceStatus"] = "available" if balance else "unavailable"
            stock["valuationCashflowStatus"] = "available" if cashflow else "unavailable"
            stock["dividendEventsStatus"] = "available" if dividends is not None else "unavailable"
            stock["valuationRefreshedAt"] = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
            # Backfill annual supplementary metrics from the same consolidated
            # income/balance rows; preserve any previously populated non-null values.
            annual_income = {
                row["REPORT_DATE"][:4]: row for row in (stock.get("valuationIncome") or [])
                if str(row.get("REPORT_DATE", "")).endswith("-12-31")
            }
            annual_balance = {
                row["REPORT_DATE"][:4]: row for row in (stock.get("valuationBalance") or [])
                if str(row.get("REPORT_DATE", "")).endswith("-12-31")
            }
            annual_cashflow = {
                row["REPORT_DATE"][:4]: row for row in (stock.get("valuationCashflow") or [])
                if str(row.get("REPORT_DATE", "")).endswith("-12-31")
            }
            supplementary = stock.get("supplementary") if isinstance(stock.get("supplementary"), dict) else {}
            for year in set(annual_income) | set(annual_balance):
                existing = supplementary.get(year) if isinstance(supplementary.get(year), dict) else {}
                merged = dict(existing)
                for field in ("RESEARCH_EXPENSE", "OPERATE_INCOME", "TOTAL_OPERATE_INCOME"):
                    value = annual_income.get(year, {}).get(field)
                    if value is not None:
                        merged[field] = value
                for field in ("TOTAL_PARENT_EQUITY", "TOTAL_EQUITY", "PARENT_EQUITY_BALANCE", "TOTAL_ASSETS", "TOTAL_LIABILITIES", "SHARE_CAPITAL", "MONETARYFUNDS", "SHORT_LOAN", "LONG_LOAN", "BOND_PAYABLE", "SHORT_BOND_PAYABLE", "BORROW_FUND"):
                    value = annual_balance.get(year, {}).get(field)
                    if value is not None:
                        merged[field] = value
                for field in ("NETCASH_OPERATE", "CONSTRUCT_LONG_ASSET"):
                    value = annual_cashflow.get(year, {}).get(field)
                    if value is not None:
                        merged[field] = value
                merged["REPORT_DATE"] = year + "-12-31"
                supplementary[year] = merged
            stock["supplementary"] = supplementary
            if income is not None and len(income) > 0:
                stock["valuationBalance"] = balance if balance is not None else (stock.get("valuationBalance") or [])
                stock["valuationDataVersion"] = 1
                stock["valuationDataStatus"] = "source_rows_available" if balance is not None and len(balance) > 0 else "income_available_balance_unavailable"
                updated += 1
                if balance is None or not len(balance):
                    failed.append({"code": code, "error": error or "balance statement unavailable; PE/PS/PEG remain usable when inputs exist, PB stays unknown"})
            else:
                stock["valuationDataVersion"] = 0
                stock["valuationDataStatus"] = "income_unavailable"
                failed.append({"code": code, "error": error or "income statement unavailable"})
            if done % 50 == 0 or done == len(tasks):
                dataset["valuationProgress"] = {
                    "completed": done, "scheduled": len(tasks), "usableIncome": updated,
                    "unavailable": len(failed),
                    "updatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
                }
                save_dataset_atomic(dataset)
                if done % 250 == 0:
                    commit_valuation_checkpoint()
                print(f"Valuation data progress {done}/{len(tasks)}; usable={updated}; unavailable={len(failed)}; checkpoint saved", flush=True)

    dataset["schemaVersion"] = max(int(dataset.get("schemaVersion") or 0), 3)
    dataset["valuationGeneratedAt"] = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    dataset["valuationSource"] = BASE
    income_total = sum(1 for stock in stocks.values() if isinstance(stock.get("valuationIncome"), list) and len(stock.get("valuationIncome") or []) > 0)
    balance_total = sum(1 for stock in stocks.values() if isinstance(stock.get("valuationBalance"), list) and len(stock.get("valuationBalance") or []) > 0)
    complete_total = sum(
        1 for stock in stocks.values()
        if isinstance(stock.get("valuationIncome"), list) and len(stock.get("valuationIncome") or []) > 0
        and isinstance(stock.get("valuationBalance"), list) and len(stock.get("valuationBalance") or []) > 0
    )
    cashflow_total = sum(1 for stock in stocks.values() if isinstance(stock.get("valuationCashflow"), list) and len(stock.get("valuationCashflow") or []) > 0)
    dividend_total = sum(1 for stock in stocks.values() if isinstance(stock.get("dividendEvents"), list) and stock.get("dividendEventsStatus") == "available")
    fcf_ttm_inputs = sum(1 for stock in stocks.values() if has_ttm_input(stock.get("valuationCashflow"), ("NETCASH_OPERATE",)) and has_ttm_input(stock.get("valuationCashflow"), ("CONSTRUCT_LONG_ASSET",)))
    fcf_coverage_inputs = sum(1 for stock in stocks.values() if has_ttm_input(stock.get("valuationCashflow"), ("NETCASH_OPERATE",)) and has_ttm_input(stock.get("valuationCashflow"), ("CONSTRUCT_LONG_ASSET",)) and stock.get("dividendEventsStatus") == "available")
    ev_ebitda_inputs = sum(1 for stock in stocks.values() if has_ttm_input(stock.get("valuationIncome"), ("EBITDA",)) and (stock.get("valuationBalance") or []) and finite((stock.get("valuationBalance") or [])[0].get("TOTAL_INTEREST_BEARING_DEBT")) and finite((stock.get("valuationBalance") or [])[0].get("MONETARYFUNDS")))
    roe_inputs = sum(1 for stock in stocks.values() if any(finite(row.get("ROEJQ")) for row in (stock.get("main") or {}).values()))
    roic_inputs = sum(1 for stock in stocks.values() if any(finite(row.get("ROIC")) for row in (stock.get("main") or {}).values()))
    fcf_annual_inputs = sum(1 for stock in stocks.values() if any(
        finite((stock.get("cashflow") or {}).get(year, {}).get("NETCASH_OPERATE")) and
        finite((stock.get("cashflow") or {}).get(year, {}).get("CONSTRUCT_LONG_ASSET"))
        for year in (stock.get("commonYears") or [])
    ))
    ncfps_annual_inputs = sum(1 for stock in stocks.values() if any(
        finite((stock.get("cashflow") or {}).get(year, {}).get("NETCASH_OPERATE")) and
        finite((stock.get("supplementary") or {}).get(year, {}).get("SHARE_CAPITAL")) and
        float((stock.get("supplementary") or {}).get(year, {}).get("SHARE_CAPITAL") or 0) > 0
        for year in (stock.get("commonYears") or [])
    ))
    pe_inputs = sum(1 for stock in stocks.values() if has_ttm_input(stock.get("valuationIncome"), ("PARENT_NETPROFIT",)))
    ps_inputs = sum(1 for stock in stocks.values() if has_ttm_input(stock.get("valuationIncome"), ("TOTAL_OPERATE_INCOME", "OPERATE_INCOME")))
    pb_inputs = sum(1 for stock in stocks.values() if (stock.get("valuationBalance") or []) and
        finite((stock.get("valuationBalance") or [])[0].get("TOTAL_PARENT_EQUITY")) and
        float((stock.get("valuationBalance") or [])[0]["TOTAL_PARENT_EQUITY"]) > 0)
    def has_rd_inputs(stock):
        for row in (stock.get("supplementary") or {}).values():
            revenue = row.get("TOTAL_OPERATE_INCOME")
            if not finite(revenue):
                revenue = row.get("OPERATE_INCOME")
            if finite(row.get("RESEARCH_EXPENSE")) and finite(revenue) and float(revenue) > 0:
                return True
        return False
    rd_inputs = sum(1 for stock in stocks.values() if has_rd_inputs(stock))
    adr_inputs = sum(1 for stock in stocks.values() if (stock.get("valuationBalance") or []) and
        finite((stock.get("valuationBalance") or [])[0].get("TOTAL_ASSETS")) and
        float((stock.get("valuationBalance") or [])[0]["TOTAL_ASSETS"]) > 0 and
        finite((stock.get("valuationBalance") or [])[0].get("TOTAL_LIABILITIES")))
    cashflow_available = sum(1 for stock in stocks.values() if isinstance(stock.get("valuationCashflow"), list) and len(stock.get("valuationCashflow") or []) > 0)
    dividend_available = sum(1 for stock in stocks.values() if stock.get("dividendEventsStatus") in ("available", "empty"))
    fcf_inputs = sum(1 for stock in stocks.values() if any(
        finite(row.get("NETCASH_OPERATE")) and finite(row.get("CONSTRUCT_LONG_ASSET"))
        for row in (stock.get("valuationCashflow") or [])
    ))
    def coverage(count):
        return round(count / len(stocks) * 100, 2) if stocks else 0
    dataset["valuationCoverage"] = {
        "universeCount": len(stocks),
        "incomeAvailableCount": income_total,
        "incomeCoveragePct": coverage(income_total),
        "balanceAvailableCount": balance_total,
        "balanceCoveragePct": coverage(balance_total),
        "completeCount": complete_total,
        "completeCoveragePct": coverage(complete_total),
        "cashflowAvailableCount": cashflow_total,
        "cashflowCoveragePct": coverage(cashflow_total),
        "dividendEventsAvailableCount": dividend_total,
        "dividendEventsCoveragePct": coverage(dividend_total),
        "fcfTtmInputCount": fcf_ttm_inputs,
        "fcfTtmInputCoveragePct": coverage(fcf_ttm_inputs),
        "fcfCoverageInputCount": fcf_coverage_inputs,
        "fcfCoverageInputCoveragePct": coverage(fcf_coverage_inputs),
        "evEbitdaInputCount": ev_ebitda_inputs,
        "evEbitdaInputCoveragePct": coverage(ev_ebitda_inputs),
        "roeInputCount": roe_inputs,
        "roeInputCoveragePct": coverage(roe_inputs),
        "roicInputCount": roic_inputs,
        "roicInputCoveragePct": coverage(roic_inputs),
        "fcfAnnualInputCount": fcf_annual_inputs,
        "fcfAnnualInputCoveragePct": coverage(fcf_annual_inputs),
        "ncfpsAnnualInputCount": ncfps_annual_inputs,
        "ncfpsAnnualInputCoveragePct": coverage(ncfps_annual_inputs),
        "partialOrUnavailableCount": len(stocks) - complete_total,
        "peTtmInputCount": pe_inputs,
        "peTtmInputCoveragePct": coverage(pe_inputs),
        "psTtmInputCount": ps_inputs,
        "psTtmInputCoveragePct": coverage(ps_inputs),
        "pbInputCount": pb_inputs,
        "pbInputCoveragePct": coverage(pb_inputs),
        "rdRatioInputCount": rd_inputs,
        "rdRatioInputCoveragePct": coverage(rd_inputs),
        "adrInputCount": adr_inputs,
        "adrInputCoveragePct": coverage(adr_inputs),
        "cashflowAvailableCount": cashflow_available,
        "cashflowCoveragePct": coverage(cashflow_available),
        "fcfInputCount": fcf_inputs,
        "fcfInputCoveragePct": coverage(fcf_inputs),
        "dividendEventsAvailableCount": dividend_available,
        "dividendEventsCoveragePct": coverage(dividend_available),
        "refreshedThisRun": updated,
    }
    dataset["valuationFailuresSample"] = failed[:100]
    directory = os.path.dirname(DATA_PATH) or "."
    fd, temporary = tempfile.mkstemp(prefix="financial_valuation_", suffix=".json", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(dataset, handle, ensure_ascii=False, separators=(",", ":"))
        os.replace(temporary, DATA_PATH)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    print(json.dumps(dataset["valuationCoverage"], ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
