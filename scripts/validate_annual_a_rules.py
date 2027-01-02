#!/usr/bin/env python3
"""Apply the user's two-consecutive-year A-quality rules to the static annual dataset.

This produces an auditable validation report only. It does not create a watchlist
or label any security as an investment recommendation. Missing inputs are UNKNOWN.
"""
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "data" / "financial_annual_quality.json"
OUTPUT = ROOT / "data" / "annual_a_rule_validation.json"
NAME_SOURCE = ROOT / "data" / "stock_names.json"
MIN_GROWTH = 20.0
MIN_RETURN = 17.0
MIN_FCF_RATIO = 90.0
MAX_EM = 1.5


def number(value):
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def evaluate_stock(stock):
    years = stock.get("commonYears") or []
    if len(years) < 3:
        return {"status": "unknown", "reason": "需要连续三个完整年度数据"}
    years = sorted(str(y) for y in years)[-3:]
    if not all(int(years[i + 1]) == int(years[i]) + 1 for i in range(2)):
        return {"status": "unknown", "reason": "年度不连续"}
    return_field = stock.get("returnField")
    if return_field not in ("ROEJQ", "ROIC"):
        return {"status": "unknown", "reason": "未指定有效回报率字段"}
    details, unknown = [], []
    for index in (1, 2):
        year, previous = years[index], years[index - 1]
        income = stock.get("income", {}).get(year, {})
        prior_income = stock.get("income", {}).get(previous, {})
        main = stock.get("main", {}).get(year, {})
        dupont = stock.get("dupont", {}).get(year, {})
        cashflow = stock.get("cashflow", {}).get(year, {})
        profit = number(income.get("DEDUCT_PARENT_NETPROFIT"))
        prior_profit = number(prior_income.get("DEDUCT_PARENT_NETPROFIT"))
        parent_profit = number(income.get("PARENT_NETPROFIT"))
        ret = number(main.get(return_field))
        em = number(dupont.get("EQUITY_MULTIPLIER"))
        ocf = number(cashflow.get("NETCASH_OPERATE"))
        capex = number(cashflow.get("CONSTRUCT_LONG_ASSET"))
        values = {
            "adjustedProfit": profit, "priorAdjustedProfit": prior_profit,
            "parentProfit": parent_profit, "return": ret, "equityMultiplier": em,
            "operatingCashflow": ocf, "capitalExpenditure": capex,
        }
        missing = [key for key, value in values.items() if value is None]
        if missing:
            unknown.append(f"{year} 缺少字段: {','.join(missing)}")
            details.append({"year": year, "status": "unknown", "missing": missing})
            continue
        if prior_profit <= 0:
            unknown.append(f"{year} 上年扣非净利润非正，增长率不可比")
            details.append({"year": year, "status": "unknown", "reason": "prior adjusted profit <= 0"})
            continue
        growth = (profit / prior_profit - 1) * 100
        fcf = ocf - capex
        fcf_ratio = fcf / parent_profit * 100 if parent_profit > 0 else None
        checks = {
            "adjustedProfitGrowthPct": growth >= MIN_GROWTH,
            "returnPct": ret > MIN_RETURN,
            "fcfPositive": fcf > 0,
            "fcfToParentProfitPct": fcf_ratio is not None and fcf_ratio > MIN_FCF_RATIO,
            "equityMultiplier": em <= MAX_EM,
        }
        details.append({
            "year": year, "status": "pass" if all(checks.values()) else "fail",
            "adjustedProfitGrowthPct": round(growth, 4), "returnField": return_field,
            "returnPct": ret, "freeCashFlow": round(fcf, 2),
            "fcfToParentProfitPct": round(fcf_ratio, 4) if fcf_ratio is not None else None,
            "equityMultiplier": em, "checks": checks,
        })
    if unknown:
        return {"status": "unknown", "years": details, "reason": "; ".join(unknown)}
    return {"status": "pass" if all(x["status"] == "pass" for x in details) else "fail",
            "years": details}


def self_test():
    base = {
        "commonYears": ["2023", "2024", "2025"], "returnField": "ROEJQ",
        "income": {
            "2023": {"DEDUCT_PARENT_NETPROFIT": 100, "PARENT_NETPROFIT": 100},
            "2024": {"DEDUCT_PARENT_NETPROFIT": 125, "PARENT_NETPROFIT": 100},
            "2025": {"DEDUCT_PARENT_NETPROFIT": 156.25, "PARENT_NETPROFIT": 100},
        },
        "main": {y: {"ROEJQ": 18} for y in ("2024", "2025")},
        "dupont": {y: {"EQUITY_MULTIPLIER": 1.4} for y in ("2024", "2025")},
        "cashflow": {y: {"NETCASH_OPERATE": 120, "CONSTRUCT_LONG_ASSET": 10}
                     for y in ("2024", "2025")},
    }
    assert evaluate_stock(base)["status"] == "pass"
    base["cashflow"]["2025"]["NETCASH_OPERATE"] = 5
    assert evaluate_stock(base)["status"] == "fail"
    base["income"]["2025"]["DEDUCT_PARENT_NETPROFIT"] = None
    assert evaluate_stock(base)["status"] == "unknown"
    print("A-rule self-tests: 3 passed")


def main():
    if "--self-test" in sys.argv:
        self_test()
        return
    source = json.loads(SOURCE.read_text(encoding="utf-8"))
    stocks, counts = {}, {"pass": 0, "fail": 0, "unknown": 0}
    names = {}
    if NAME_SOURCE.exists():
        name_payload = json.loads(NAME_SOURCE.read_text(encoding="utf-8"))
        names = name_payload.get("names") or {}
    for code, stock in (source.get("stocks") or {}).items():
        result = evaluate_stock(stock)
        counts[result["status"]] += 1
        if result["status"] != "fail":
            stocks[code] = {"name": names.get(code) or stock.get("name"), **result}
    payload = {
        "schemaVersion": 1,
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "purpose": "Two-consecutive-year A-rule validation; research data only, not investment advice.",
        "sourceGeneratedAt": source.get("generatedAt"),
        "sourceUniverseCount": source.get("universeCount"),
        "sourceCompleteCount": source.get("completeCount"),
        "rules": {"adjustedProfitGrowthPct": ">=20% in each of two years",
                  "return": ">17% (ROIC for configured asset-heavy industries, otherwise ROE)",
                  "freeCashFlow": ">0; operating cashflow minus capex",
                  "fcfToParentProfitPct": ">90%", "equityMultiplier": "<=1.5"},
        "counts": counts,
        "status": "validation_only",
        "stocks": stocks,
    }
    OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({"counts": counts, "universe": source.get("universeCount"),
                      "output": str(OUTPUT)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
