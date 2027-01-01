#!/usr/bin/env python3
"""Build current SW 2021 L2/L3 membership from the official SW XLS files."""
import json
import os
import ssl
import tempfile
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import xlrd

BASE = "https://www.swsresearch.com/swindex/pdf/SwClass2021"
FILES = {
    "codes": f"{BASE}/SwClassCode_2021.xls",
    "stocks": f"{BASE}/StockClassifyUse_stock.xls",
}
ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT = DATA / "sw_industry_members.json"
CROSSWALK = DATA / "sw_index_code_crosswalk.csv"


def download(url, path):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 CANSLIM-PWA"})
    with urllib.request.urlopen(req, timeout=60, context=ssl._create_unverified_context()) as response, path.open("wb") as target:
        target.write(response.read())


def clean(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def sheet_rows(path):
    book = xlrd.open_workbook(str(path))
    if not book.nsheets:
        raise RuntimeError(f"No sheet in {path.name}")
    sheet = book.sheet_by_index(0)
    headers = [clean(v) for v in sheet.row_values(0)]
    return headers, (sheet.row_values(i) for i in range(1, sheet.nrows))


def col(headers, name):
    try:
        return headers.index(name)
    except ValueError:
        raise RuntimeError(f"Required column missing: {name}; got {headers}") from None


def ticker(code):
    code = clean(code).zfill(6)
    if code.startswith("6"):
        return code + ".SH"
    if code.startswith(("0", "3")):
        return code + ".SZ"
    if code.startswith(("4", "8", "9")):
        return code + ".BJ"
    return ""


def main():
    DATA.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        code_file, stock_file = tmp / "codes.xls", tmp / "stocks.xls"
        download(FILES["codes"], code_file)
        download(FILES["stocks"], stock_file)

        crosswalk = {}
        for line in CROSSWALK.read_text(encoding="utf-8").splitlines()[1:]:
            fields = line.strip().split()
            if len(fields) >= 3 and fields[0].isdigit() and fields[2].isdigit():
                crosswalk[fields[0]] = fields[2]

        h, rows = sheet_rows(code_file)
        ci, c1, c2, c3 = (col(h, x) for x in ("行业代码", "一级行业名称", "二级行业名称", "三级行业名称"))
        code_map = {}
        for row in rows:
            code = clean(row[ci])
            if code:
                code_map[code] = (clean(row[c1]), clean(row[c2]), clean(row[c3]))

        h, rows = sheet_rows(stock_file)
        si, di, ii = (col(h, x) for x in ("股票代码", "计入日期", "行业代码"))
        latest = {}
        for row in rows:
            code = clean(row[si]).zfill(6)
            industry_code = clean(row[ii])
            if len(code) != 6 or industry_code not in code_map:
                continue
            try:
                date_key = float(row[di])
            except (TypeError, ValueError):
                date_key = -1
            if code not in latest or date_key > latest[code][0]:
                latest[code] = (date_key, industry_code)

        industries = defaultdict(set)
        stocks = {}
        for code, (_, industry_code) in latest.items():
            _, l2, l3 = code_map[industry_code]
            sw_index_code = crosswalk.get(industry_code, "")
            symbol = ticker(code)
            if not symbol or not sw_index_code or not l2 or not l3:
                continue
            industries[(industry_code, sw_index_code, l2, l3)].add(symbol)
            stocks[symbol] = {"l2": l2, "l3": l3}

        groups = [
            {"industryCode": industry_code, "swCode": sw_code, "l2": l2, "l3": l3, "codes": sorted(codes), "count": len(codes)}
            for (industry_code, sw_code, l2, l3), codes in sorted(industries.items())
        ]
        if len(groups) < 150 or len(stocks) < 3000:
            raise RuntimeError(f"Coverage check failed: {len(groups)} L3 groups / {len(stocks)} stocks")

        payload = {
            "schemaVersion": 1,
            "updatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "source": "申万研究站 SwClass2021 官方行业分类与成分；指数代码为历史交叉表候选值，后续以申万官方指数成分核验",
            "stockCount": len(stocks),
            "industryCount": len(groups),
            "indexCodeMappedCount": sum(1 for x in groups if x["swCode"]),
            "stocks": stocks,
            "industries": groups,
        }
        temp = OUT.with_suffix(".json.tmp")
        temp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
        temp.replace(OUT)
        print(f"Built {OUT}: {len(stocks)} stocks, {len(groups)} L3 industries")


if __name__ == "__main__":
    main()
