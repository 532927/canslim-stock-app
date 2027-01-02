#!/usr/bin/env python3
"""Validate selected annual financial rows against published FY2025 figures."""
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path

DATA = Path("data/financial_annual_quality.json")
OUT = Path("data/annual_sample_validation.json")
EXPECTED = {
    "600519.SH": {
        "name": "贵州茅台",
        "DEDUCT_PARENT_NETPROFIT": 82_293_107_655.25,
        "ROEJQ": 32.53,
        "ROIC": 31.424532666193,
        "EQUITY_MULTIPLIER": 1.196392095758,
        "NETCASH_OPERATE": 61_522_204_989.35,
        "CONSTRUCT_LONG_ASSET": 3_127_594_916.41,
    },
    "000538.SZ": {
        "name": "云南白药",
        "DEDUCT_PARENT_NETPROFIT": 4_864_568_403.16,
        "ROEJQ": 13.02,
        "ROIC": 12.775946758829,
        "EQUITY_MULTIPLIER": 1.351729995943,
        "NETCASH_OPERATE": 4_599_693_880.44,
        "CONSTRUCT_LONG_ASSET": 479_661_609.93,
    },
    "601318.SH": {
        "name": "中国平安",
        "DEDUCT_PARENT_NETPROFIT": 143_773_000_000,
        "ROEJQ": 14.0,
        "ROIC": None,
        "EQUITY_MULTIPLIER": 9.815387559782,
        "NETCASH_OPERATE": 658_632_000_000,
        "CONSTRUCT_LONG_ASSET": 8_355_000_000,
    },
}


def finite(value):
    try:
        n = float(value)
        return math.isfinite(n)
    except (TypeError, ValueError):
        return False


def close(actual, expected, rel=1e-7, abs_tol=0.02):
    if expected is None:
        return actual is None
    if not finite(actual):
        return False
    return math.isclose(float(actual), float(expected), rel_tol=rel, abs_tol=abs_tol)


def main():
    dataset = json.loads(DATA.read_text(encoding="utf-8"))
    stocks = dataset.get("stocks") or {}
    report = {
        "schemaVersion": 1,
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "datasetGeneratedAt": dataset.get("generatedAt"),
        "source": dataset.get("source"),
        "sampleCount": len(EXPECTED),
        "samples": {},
    }
    failures = []
    for code, expected in EXPECTED.items():
        stock = stocks.get(code)
        checks = {}
        if not isinstance(stock, dict):
            failures.append(code + ": missing stock record")
            report["samples"][code] = {"name": expected["name"], "status": "missing"}
            continue
        years = stock.get("commonYears") or []
        checks["three_common_years"] = all(y in years for y in ("2023", "2024", "2025"))
        tables = {
            "income": stock.get("income", {}).get("2025", {}),
            "main": stock.get("main", {}).get("2025", {}),
            "dupont": stock.get("dupont", {}).get("2025", {}),
            "cashflow": stock.get("cashflow", {}).get("2025", {}),
        }
        dates = [str(row.get("REPORT_DATE", "")) for row in tables.values()]
        checks["same_fiscal_period"] = all(date == "2025-12-31" for date in dates)
        field_map = {
            "DEDUCT_PARENT_NETPROFIT": tables["income"].get("DEDUCT_PARENT_NETPROFIT"),
            "ROEJQ": tables["main"].get("ROEJQ"),
            "ROIC": tables["main"].get("ROIC"),
            "EQUITY_MULTIPLIER": tables["dupont"].get("EQUITY_MULTIPLIER"),
            "NETCASH_OPERATE": tables["cashflow"].get("NETCASH_OPERATE"),
            "CONSTRUCT_LONG_ASSET": tables["cashflow"].get("CONSTRUCT_LONG_ASSET"),
        }
        for field, expected_value in expected.items():
            if field == "name":
                continue
            checks[field] = close(field_map.get(field), expected_value)
        industry = stock.get("industry") or {}
        industry_text = " ".join(str(industry.get(k, "")) for k in ("l2", "l3"))
        financial_sector = bool(re.search(r"银行|保险|证券", industry_text))
        fcf = None
        fcf_ratio = None
        npcc = None
        parent_profit = tables["income"].get("PARENT_NETPROFIT")
        ocf = tables["cashflow"].get("NETCASH_OPERATE")
        capex = tables["cashflow"].get("CONSTRUCT_LONG_ASSET")
        if not financial_sector and finite(ocf) and finite(capex):
            fcf = float(ocf) - abs(float(capex))
        if not financial_sector and fcf is not None and finite(parent_profit) and float(parent_profit) > 0:
            fcf_ratio = fcf / float(parent_profit) * 100
        if not financial_sector and finite(ocf) and finite(parent_profit) and float(parent_profit) > 0:
            npcc = float(ocf) / float(parent_profit) * 100
        failed_checks = [key for key, ok in checks.items() if not ok]
        if failed_checks:
            failures.append(code + ": " + ", ".join(failed_checks))
        report["samples"][code] = {
            "name": expected["name"],
            "status": "pass" if not failed_checks else "fail",
            "checks": checks,
            "cashFlowMetricApplicability": "not_comparable_financial_sector" if financial_sector else "comparable",
            "derived2025": {
                "FCF_RMB": fcf,
                "FCF_to_parent_net_profit_pct": fcf_ratio,
                "NPCC_pct": npcc,
            },
            "reportDates": dates,
        }
    report["status"] = "pass" if not failures else "fail"
    report["failures"] = failures
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if failures:
        raise SystemExit("annual financial sample validation failed: " + "; ".join(failures))


if __name__ == "__main__":
    main()
