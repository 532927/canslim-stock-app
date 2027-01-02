#!/usr/bin/env python3
"""Validate the evidence and units of the retail SSS growth dataset."""
import json
import re
import sys
from pathlib import Path

path = Path("data/retail_sss.json")
data = json.loads(path.read_text(encoding="utf-8"))
if data.get("schemaVersion") != 2 or not isinstance(data.get("records"), dict):
    raise SystemExit("Invalid SSS dataset schema")

errors = []
count = 0
for stock_code, years in data["records"].items():
    if not re.fullmatch(r"\d{6}\.(SH|SZ|BJ)", stock_code):
        errors.append(f"{stock_code}: invalid stock code")
        continue
    if not isinstance(years, dict):
        errors.append(f"{stock_code}: records must be an object")
        continue
    for year, row in years.items():
        count += 1
        if not re.fullmatch(r"20\d{2}", str(year)) or not isinstance(row, dict):
            errors.append(f"{stock_code}/{year}: invalid year/record")
            continue
        growth = row.get("growth")
        if isinstance(growth, bool) or not isinstance(growth, (int, float)):
            errors.append(f"{stock_code}/{year}: growth must be numeric percent")
        elif not (-100 <= growth <= 1000):
            errors.append(f"{stock_code}/{year}: implausible growth percent {growth}")
        if not str(row.get("sourceUrl", "")).startswith("https://"):
            errors.append(f"{stock_code}/{year}: HTTPS sourceUrl required")
        for field in ("sourceTitle", "reportPeriod", "comparableStoreScope", "methodology"):
            if not str(row.get(field, "")).strip():
                errors.append(f"{stock_code}/{year}: {field} required")
        if row.get("metricType") not in ("comparable_store_sales", "comparable_store_revenue"):
            errors.append(f"{stock_code}/{year}: metricType must distinguish sales vs revenue")
        if row.get("growthBasis") != "year_over_year":
            errors.append(f"{stock_code}/{year}: growthBasis must be year_over_year")

if errors:
    print("\n".join(errors))
    raise SystemExit(1)
print(f"SSS evidence validation passed: {count} disclosed records; empty dataset is allowed.")
