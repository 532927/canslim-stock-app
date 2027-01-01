#!/usr/bin/env python3
"""Compact cross-source schema and annual-value probe; never produces screening passes."""
import json
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "financial_source_probe.json"
STOCKS = {
    "000333": "000333.SZ", "000063": "000063.SZ", "000157": "000157.SZ",
    "000858": "000858.SZ", "002594": "002594.SZ", "300750": "300750.SZ",
    "600900": "600900.SH", "601318": "601318.SH", "600036": "600036.SH",
    "600030": "600030.SH", "600276": "600276.SH", "000538": "000538.SZ",
    "600519": "600519.SH", "601899": "601899.SH", "600309": "600309.SH",
    "000001": "000001.SZ", "601012": "601012.SH", "002415": "002415.SZ",
    "600585": "600585.SH", "600660": "600660.SH",
}
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36"
HEADERS = {"User-Agent": UA, "Accept": "application/json,text/plain,*/*"}
REPORTS = {
    "income": ("RPT_F10_FINANCE_GINCOME", ("DEDUCT_PARENT_NETPROFIT", "PARENT_NETPROFIT")),
    "main": ("RPT_F10_FINANCE_MAINFINADATA", ("ROEJQ", "ROIC")),
    "dupont": ("RPT_F10_FINANCE_DUPONT", ("EQUITY_MULTIPLIER",)),
    "cashflow": ("RPT_F10_FINANCE_GCASHFLOW", ("NETCASH_OPERATE", "CONSTRUCT_LONG_ASSET")),
}

def get(url, headers=None, timeout=25):
    req = urllib.request.Request(url, headers={**HEADERS, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read(), r.headers.get("Content-Type", "")

def eastmoney(secucode, report, wanted):
    params = {"reportName": report, "columns": "ALL", "filter": f'(SECUCODE="{secucode}")',
              "pageNumber": "1", "pageSize": "40", "sortTypes": "-1",
              "sortColumns": "REPORT_DATE", "source": "HSF10", "client": "PC"}
    url = "https://datacenter.eastmoney.com/securities/api/data/v1/get?" + urllib.parse.urlencode(params)
    status, raw, ctype = get(url, {"Referer": "https://emweb.securities.eastmoney.com/"})
    obj = json.loads(raw.decode("utf-8-sig"))
    result = obj.get("result") or {}
    rows = result.get("data")
    if rows is None and isinstance(obj.get("data"), dict):
        rows = obj["data"].get("data")
    if rows is None and isinstance(obj.get("data"), list):
        rows = obj["data"]
    if not isinstance(rows, list):
        raise RuntimeError("unexpected Eastmoney response shape")
    annual = {}
    all_fields = set()
    for row in rows:
        all_fields.update(row.keys())
        date = str(row.get("REPORT_DATE") or row.get("REPORTDATE") or "")[:10]
        if len(date) == 10 and date[5:] == "12-31":
            annual[date[:4]] = {k: row.get(k) for k in wanted}
    return {"http": status, "contentType": ctype, "rowCount": len(rows),
            "annualCount": len(annual), "hasFields": [k for k in wanted if k in all_fields],
            "annual": {y: annual[y] for y in sorted(annual)[-5:]}}

def ths_number(value):
    if value is None or value is False:
        return None
    s = str(value).strip().replace(",", "")
    if not s or s in ("-", "--", "N/A"):
        return None
    multiplier = 1.0
    if s.endswith("亿"):
        multiplier, s = 1e8, s[:-1]
    elif s.endswith("万"):
        multiplier, s = 1e4, s[:-1]
    elif s.endswith("%"):
        return float(s[:-1]) / 100
    try:
        return float(s) * multiplier
    except ValueError:
        return None

def tonghuashun(code):
    url = f"https://basic.10jqka.com.cn/api/stock/finance/{code}_main.json"
    status, raw, ctype = get(url, {"Referer": f"https://basic.10jqka.com.cn/{code}/finance.html"})
    obj = json.loads(raw.decode("utf-8-sig"))
    flash = obj.get("flashData")
    if isinstance(flash, str):
        flash = json.loads(flash)
    if not isinstance(flash, dict):
        raise RuntimeError("Tonghuashun flashData missing or unrecognized")
    titles = flash.get("title") or []
    years = flash.get("year") or []
    labels = {x[0]: i for i, x in enumerate(titles) if isinstance(x, list) and x}
    year_values = years[0] if years and isinstance(years[0], list) else []
    mapping = {
        "netProfit": "净利润",
        "deductParentNetProfit": "扣非净利润",
        "deductGrowth": "扣非净利润同比增长率",
        "roe": "净资产收益率",
        "roeDiluted": "净资产收益率-摊薄",
        "equityDebtRatio": "产权比率",
        "debtAssetRatio": "资产负债率",
    }
    parent_labels = (
        "归属于母公司股东的净利润",
        "归属于母公司所有者的净利润",
        "归属于母公司普通股股东的净利润",
    )
    parent_idx = next((labels[label] for label in parent_labels if label in labels), None)
    annual = {}
    for col, year in enumerate(year_values):
        row = {}
        for out_key, label in mapping.items():
            idx = labels.get(label)
            values = years[idx] if idx is not None and idx < len(years) else []
            raw_value = values[col] if col < len(values) else None
            row[out_key] = {"raw": raw_value, "value": ths_number(raw_value)}
        parent_values = years[parent_idx] if parent_idx is not None and parent_idx < len(years) else []
        parent_raw = parent_values[col] if col < len(parent_values) else None
        row["parentNetProfit"] = {"raw": parent_raw, "value": ths_number(parent_raw)}
        annual[str(year)] = row
    return {"http": status, "contentType": ctype, "bytes": len(raw),
            "titleCount": len(titles), "yearCount": len(year_values),
            "availableMetrics": list(mapping.values()) + ([parent_labels[list(parent_labels).index(next(label for label in parent_labels if label in labels))]] if parent_idx is not None else []),
            "titleLabels": [x[0] for x in titles if isinstance(x, list) and x],
            "parentNetProfitComparable": parent_idx is not None,
            "annual": {y: annual[y] for y in sorted(annual)[-5:]}}

def tencent_quote(code):
    prefix = "sh" if code.startswith(("6", "9")) else "sz"
    status, raw, ctype = get(f"https://qt.gtimg.cn/q={prefix}{code}", {"Referer": "https://finance.qq.com/"})
    text = raw.decode("gbk", errors="replace")
    payload = text.split('"', 2)[1] if '"' in text else text
    fields = payload.split("~")
    return {"http": status, "contentType": ctype, "fieldCount": len(fields),
            "quoteName": fields[1] if len(fields) > 1 else None,
            "quoteCode": fields[2] if len(fields) > 2 else None,
            "lastPrice": fields[3] if len(fields) > 3 else None,
            "quoteOnly": True}

def compare(ths, em):
    out = {}
    for year, t in ths.get("annual", {}).items():
        e = em.get("income", {}).get("annual", {}).get(year, {})
        m = em.get("main", {}).get("annual", {}).get(year, {})
        pairs = {
            "deductParentNetProfit": (t.get("deductParentNetProfit", {}).get("value"), e.get("DEDUCT_PARENT_NETPROFIT")),
            "parentNetProfit": (t.get("parentNetProfit", {}).get("value"), e.get("PARENT_NETPROFIT")),
            "ROE": (t.get("roe", {}).get("value"), (float(m.get("ROEJQ")) / 100 if m.get("ROEJQ") is not None else None)),
        }
        metrics = {}
        for key, (a, b) in pairs.items():
            try:
                av, bv = float(a), float(b)
                diff = abs(av - bv) / max(abs(bv), 1e-9)
                metrics[key] = {"ths": av, "eastmoney": bv, "relativeDiff": round(diff, 8),
                                "within1pct": diff <= 0.01}
            except (TypeError, ValueError):
                metrics[key] = {"ths": a, "eastmoney": b, "within1pct": None}
        out[year] = metrics
    return out

def main():
    report = {"generatedAt": datetime.now(timezone.utc).isoformat(),
              "purpose": "compact source availability, schema and same-year value cross-check; not screening data",
              "stocks": {}}
    for code, secucode in STOCKS.items():
        item = {"eastmoney": {}, "tonghuashun": None, "tencent": None}
        for key, (name, fields) in REPORTS.items():
            try:
                item["eastmoney"][key] = eastmoney(secucode, name, fields)
            except Exception as exc:
                item["eastmoney"][key] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
            time.sleep(0.2)
        try:
            item["tonghuashun"] = tonghuashun(code)
        except Exception as exc:
            item["tonghuashun"] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
        try:
            item["tencent"] = tencent_quote(code)
        except Exception as exc:
            item["tencent"] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
        item["crossCheck"] = compare(item["tonghuashun"] or {}, item["eastmoney"])
        report["stocks"][code] = item
        print(json.dumps({"code": code, "crossCheck": item["crossCheck"],
                          "ths": {k: v for k, v in (item["tonghuashun"] or {}).items() if k != "annual"},
                          "tencent": item["tencent"]}, ensure_ascii=False))
        time.sleep(0.3)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({"output": str(OUT), "bytes": OUT.stat().st_size}, ensure_ascii=False))

if __name__ == "__main__":
    main()
