#!/usr/bin/env python3
"""Build a static, auditable annual-financial dataset from Eastmoney's public API.

A stock is marked complete only when all four reports contain the same latest
three complete fiscal-year records and every required source field is numeric.
Missing data remains unknown; this builder never infers a pass.
"""
import concurrent.futures
import json
import math
import subprocess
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
OPTIONAL_REPORTS = {
    "balance": "RPT_F10_FINANCE_GBALANCE",
}
SUPPLEMENTARY_FIELDS = {
    "income": ("RESEARCH_EXPENSE", "OPERATE_INCOME", "TOTAL_OPERATE_INCOME"),
    "balance": ("SHARE_CAPITAL", "TOTAL_ASSETS", "TOTAL_LIABILITIES", "TOTAL_PARENT_EQUITY", "TOTAL_EQUITY"),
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
WORKERS = 4
RETRIES = 2
CHECKPOINT_EVERY = 50
COMMIT_EVERY = 100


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


def fetch_report(secucode, report_name, annual_only=True):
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
            with urllib.request.urlopen(req, timeout=20) as response:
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
            return annual_rows(rows) if annual_only else rows
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            if attempt + 1 < RETRIES:
                time.sleep(0.8 * (attempt + 1))
    raise RuntimeError(last_error or "request failed")


def compact_row(row, fields):
    out = {}
    for field in fields:
        value = row.get(field)
        out[field] = float(value) if finite(value) else None
    out["REPORT_DATE"] = str(row.get("REPORT_DATE") or row.get("REPORTDATE") or "")[:10]
    return out


def is_heavy_asset_industry(meta):
    meta = meta if isinstance(meta, dict) else {}
    industry = " ".join(str(meta.get(k, "")) for k in ("l3", "l2"))
    return any(term in industry for term in (
        "钢铁", "有色金属", "煤炭", "石油石化", "基础化工", "化学原料",
        "化学制品", "化学纤维", "建筑材料", "建筑装饰", "电力", "公用事业",
        "交通运输", "港口", "航运", "航空机场", "铁路", "房地产", "机械设备",
        "工程机械", "专用设备", "通用设备", "汽车", "造纸", "环保", "能源金属",
        "小金属", "工业金属", "贵金属", "通信设备", "电网设备", "电力设备",
        "水泥", "玻璃", "航空航天"
    ))


def financial_report_prefix(meta):
    meta = meta if isinstance(meta, dict) else {}
    industry = " ".join(str(meta.get(k, "")) for k in ("l2", "l3"))
    if "银行" in industry:
        return "B"
    if "保险" in industry:
        return "I"
    if "证券" in industry:
        return "S"
    return "G"


def process_stock(item):
    code, meta = item
    code = str(code)
    secucode = code if code.endswith((".SH", ".SZ", ".BJ")) else ""
    if not secucode:
        return code, {"status": "unknown", "error": "invalid security code"}
    result = {"industry": meta if isinstance(meta, dict) else {}}
    heavy = is_heavy_asset_industry(meta)
    return_field = "ROIC" if heavy else "ROEJQ"
    result["returnField"] = return_field
    try:
        raw_rows = {}
        prefix = financial_report_prefix(meta)
        report_names = dict(REPORTS)
        report_names["income"] = f"RPT_F10_FINANCE_{prefix}INCOME"
        report_names["cashflow"] = f"RPT_F10_FINANCE_{prefix}CASHFLOW"
        for key, report_name in report_names.items():
            if key == "income":
                full_rows = fetch_report(secucode, report_name, annual_only=False)
                rows = annual_rows(full_rows)
                dated = sorted(full_rows, key=lambda row: str(row.get("REPORT_DATE") or row.get("REPORTDATE") or ""), reverse=True)
                result["valuationIncome"] = [
                    compact_row(row, ("PARENT_NETPROFIT", "DEDUCT_PARENT_NETPROFIT", "OPERATE_INCOME"))
                    for row in dated[:8]
                ]
            else:
                rows = fetch_report(secucode, report_name)
            raw_rows[key] = rows
            time.sleep(0.12)
            fields = REQUIRED[key]
            result[key] = {
                year: compact_row(row, fields)
                for year, row in rows.items()
            }
        # Supplementary disclosures are optional: missing fields must not
        # downgrade the established annual-quality coverage or pass any filter.
        optional_rows = {}
        optional_status = {}
        optional_reports = {"balance": f"RPT_F10_FINANCE_{prefix}BALANCE"}
        for key, report_name in optional_reports.items():
            try:
                if key == "balance":
                    full_balance_rows = fetch_report(secucode, report_name, annual_only=False)
                    optional_rows[key] = annual_rows(full_balance_rows)
                    dated_balance = sorted(full_balance_rows, key=lambda row: str(row.get("REPORT_DATE") or row.get("REPORTDATE") or ""), reverse=True)
                    result["valuationBalance"] = [
                        compact_row(row, ("TOTAL_PARENT_EQUITY", "TOTAL_EQUITY", "TOTAL_ASSETS", "TOTAL_LIABILITIES", "SHARE_CAPITAL"))
                        for row in dated_balance[:8]
                    ]
                    result["valuationBalanceStatus"] = "source_rows_available"
                else:
                    optional_rows[key] = fetch_report(secucode, report_name)
                optional_status[key] = "available"
            except Exception as exc:
                optional_rows[key] = {}
                optional_status[key] = f"unavailable: {type(exc).__name__}: {exc}"[:180]
            time.sleep(0.12)
        supplementary = {}
        all_supplementary_years = set(raw_rows["income"]) | set(optional_rows.get("balance", {}))
        for year in sorted(all_supplementary_years):
            row = {}
            for key, fields in SUPPLEMENTARY_FIELDS.items():
                source_row = (raw_rows.get(key) or optional_rows.get(key) or {}).get(year)
                for field in fields:
                    value = source_row.get(field) if source_row else None
                    row[field] = float(value) if finite(value) else None
            row["REPORT_DATE"] = f"{year}-12-31"
            supplementary[year] = row
        result["valuationDataVersion"] = 1
        result["supplementary"] = supplementary
        result["supplementaryStatus"] = optional_status
        year_sets = [set(result[key]) for key in REPORTS]
        common = sorted(set.intersection(*year_sets))[-3:] if year_sets else []
        consecutive = len(common) == 3 and int(common[1]) == int(common[0]) + 1 and int(common[2]) == int(common[1]) + 1
        required_missing = any(
            not all(result[k].get(y, {}).get(field) is not None for field in REQUIRED[k])
            for k in ("income", "dupont", "cashflow") for y in common
        )
        selected_return_missing = any(
            result["main"].get(y, {}).get(return_field) is None for y in common
        )
        if not consecutive or required_missing or selected_return_missing:
            result["status"] = "partial"
            result["commonYears"] = common
            result["error"] = "three consecutive annual rows or industry-selected return/required fields missing"
        else:
            result["status"] = "complete"
            result["commonYears"] = common
    except Exception as exc:
        result["status"] = "unknown"
        result["error"] = str(exc)[:300]
    return code, result


def save_checkpoint(stocks, universe_count, state):
    complete_count = sum(1 for x in stocks.values() if x.get("status") == "complete")
    payload = {
        "schemaVersion": 3,
        "buildState": state,
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "source": BASE,
        "method": "GitHub Actions direct HTTPS; four Eastmoney financial report tables; checkpointed; no browser CORS proxy",
        "universeCount": universe_count,
        "processedCount": len(stocks),
        "completeCount": complete_count,
        "partialOrUnknownCount": len(stocks) - complete_count,
        "coveragePct": round(complete_count / universe_count * 100, 2) if universe_count else 0,
        "requiredFields": REQUIRED,
        "stocks": stocks,
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    temp = OUTPUT.with_suffix(".json.tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    temp.replace(OUTPUT)
    return payload


def commit_checkpoint():
    subprocess.run(["git", "add", str(OUTPUT.relative_to(ROOT))], cwd=ROOT, check=True)
    changed = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=ROOT)
    if changed.returncode == 0:
        return
    subprocess.run(["git", "commit", "-m", "Checkpoint annual financial data build"], cwd=ROOT, check=True)
    for attempt in range(1, 4):
        subprocess.run(["git", "fetch", "origin", "main"], cwd=ROOT, check=True)
        rebase = subprocess.run(["git", "rebase", "origin/main"], cwd=ROOT)
        if rebase.returncode != 0:
            subprocess.run(["git", "rebase", "--abort"], cwd=ROOT, check=False)
            raise RuntimeError("Checkpoint rebase conflicted with a newer remote financial dataset; refusing to overwrite it")
        pushed = subprocess.run(["git", "push", "origin", "HEAD:main"], cwd=ROOT)
        if pushed.returncode == 0:
            return
        print(f"Checkpoint push attempt {attempt}/3 failed; refetched main and will retry", flush=True)
    raise RuntimeError("Could not push annual financial checkpoint after 3 fetch/rebase retries")


def main():
    members = json.loads(MEMBERS.read_text(encoding="utf-8"))
    universe = members.get("stocks") or {}
    if len(universe) < 3000:
        raise RuntimeError(f"SW universe mapping incomplete: {len(universe)} stocks")
    tasks = sorted(universe.items())

    # Resume only fully validated stock records. Partial/unknown records are retried.
    results = {}
    if OUTPUT.exists():
        try:
            previous = json.loads(OUTPUT.read_text(encoding="utf-8"))
            if previous.get("universeCount") == len(tasks) and isinstance(previous.get("stocks"), dict):
                results = {
                    code: value for code, value in previous["stocks"].items()
                    if code in universe and value.get("status") == "complete"
                }
                print(f"Resuming from checkpoint: {len(results)} validated annual stocks retained; supplementary fields are backfilled separately")
        except Exception as exc:
            print(f"Ignoring unreadable checkpoint: {type(exc).__name__}: {exc}")

    pending = [(code, meta) for code, meta in tasks if code not in results]
    failures = []
    done = 0
    print(f"Building annual financial dataset: universe={len(tasks)}, pending={len(pending)}, workers={WORKERS}")
    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {pool.submit(process_stock, item): item[0] for item in pending}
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
            if done % 25 == 0 or done == len(pending):
                complete = sum(1 for x in results.values() if x.get("status") == "complete")
                print(f"Progress {len(results)}/{len(tasks)}; this_run={done}/{len(pending)}; complete={complete}; incomplete={len(results)-complete}")

            if done and done % CHECKPOINT_EVERY == 0:
                save_checkpoint(results, len(tasks), "in_progress")
            # Avoid concurrent GitHub pushes while the workflow is building.
            # Keep local checkpoints and publish the final dataset once.
            if done and done % COMMIT_EVERY == 0:
                save_checkpoint(results, len(tasks), "in_progress")
                print(f"Local checkpoint saved at {len(results)}/{len(tasks)} stocks")

    for code, _meta in tasks:
        results.setdefault(code, {"status": "unknown", "error": "not processed"})
    payload = save_checkpoint(results, len(tasks), "complete")
    failures = [
        {"code": code, "status": value.get("status"), "error": value.get("error", "")}
        for code, value in results.items() if value.get("status") != "complete"
    ]
    print(json.dumps({
        "buildState": payload["buildState"],
        "generatedAt": payload["generatedAt"],
        "universeCount": payload["universeCount"],
        "processedCount": payload["processedCount"],
        "completeCount": payload["completeCount"],
        "partialOrUnknownCount": payload["partialOrUnknownCount"],
        "coveragePct": payload["coveragePct"],
        "failureSamples": failures[:20],
        "outputBytes": OUTPUT.stat().st_size,
    }, ensure_ascii=False, indent=2))
    commit_checkpoint()
    if payload["completeCount"] < 1:
        raise SystemExit("No complete annual financial records generated")


if __name__ == "__main__":
    main()
