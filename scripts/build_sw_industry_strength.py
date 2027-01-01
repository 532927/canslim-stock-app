#!/usr/bin/env python3
"""Build a freshness-checked SW L3 industry strength ranking."""
import concurrent.futures
import json
import ssl
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MEMBERS_FILE = ROOT / "data" / "sw_industry_members.json"
OUT_FILE = ROOT / "data" / "sw_industry_strength.json"
UA = "Mozilla/5.0 CANSLIM-PWA industry-strength/1.0"
SW_CONTEXT = ssl._create_unverified_context()
SW_BASE = "https://www.swsresearch.com/institute-sw/api/index_publish/trend/"
SW_COMPONENT_BASE = "https://www.swsresearch.com/institute-sw/api/index_publish/details/component_stocks/"
QQ_BASE = "https://proxy.finance.qq.com/cgi/cgi-bin/rank/hs/getBoardRankList"


def get_json(url, referer, context=None, timeout=35):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Referer": referer,
        "Accept": "application/json,text/plain,*/*",
    })
    with urllib.request.urlopen(req, timeout=timeout, context=context) as response:
        return json.loads(response.read().decode("utf-8", errors="replace"))


def sw_history(item):
    code = str(item.get("swCode", "")).strip()
    if not code:
        return code, None, "missing SW code"
    params = urllib.parse.urlencode({"swindexcode": code, "period": "DAY"})
    url = SW_BASE + "?" + params
    for attempt in range(3):
        try:
            obj = get_json(url, "https://www.swsresearch.com/", SW_CONTEXT)
            rows = obj.get("data") or []
            if not isinstance(rows, list):
                raise RuntimeError("history data is not a list")
            rows = sorted(
                (r for r in rows if r.get("bargaindate") and r.get("closeindex") is not None),
                key=lambda r: r["bargaindate"]
            )
            if len(rows) < 61:
                return code, None, f"insufficient history: {len(rows)}"
            latest = rows[-1]
            values = [float(rows[-n]["closeindex"]) for n in (1, 6, 21, 61)]
            if any(v <= 0 for v in values):
                return code, None, "invalid index close"
            result = {
                "tradeDate": latest["bargaindate"],
                "close": values[0],
                "change5d": (values[0] / values[1] - 1) * 100,
                "change20d": (values[0] / values[2] - 1) * 100,
                "change60d": (values[0] / values[3] - 1) * 100,
                "historyRows": len(rows),
            }
            return code, result, None
        except Exception as exc:
            if attempt == 2:
                return code, None, f"{type(exc).__name__}: {exc}"
            time.sleep(1.2 * (attempt + 1))
    return code, None, "unknown error"


def tencent_symbol(stock_code):
    code = str(stock_code).strip().upper()
    if code.endswith(".SH"):
        return "sh" + code[:6]
    if code.endswith(".SZ"):
        return "sz" + code[:6]
    if code.endswith(".BJ"):
        return "bj" + code[:6]
    return ""


def fetch_tencent_quotes():
    offsets = list(range(0, 5600, 200))

    def fetch_page(offset):
        params = urllib.parse.urlencode({
            "_appver": "11.17.0",
            "board_code": "aStock",
            "sort_type": "price",
            "direct": "down",
            "offset": str(offset),
            "count": "200",
        })
        obj = get_json(QQ_BASE + "?" + params, "https://gu.qq.com/", timeout=25)
        data = obj.get("data") or {}
        total = int(data.get("total") or 0)
        rows = data.get("rank_list") or []
        return offset, total, rows

    pages = []
    quotes = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(fetch_page, offset) for offset in offsets]
        for future in concurrent.futures.as_completed(futures):
            offset, total, rows = future.result()
            pages.append((offset, total, len(rows)))
            for row in rows:
                symbol = str(row.get("code", "")).lower()
                try:
                    pct = float(row.get("zdf"))
                except (TypeError, ValueError):
                    continue
                if symbol:
                    quotes[symbol] = pct

    totals = {x[1] for x in pages}
    if len(totals) != 1 or not totals or max(totals) < 5000:
        raise RuntimeError(f"Tencent universe total inconsistent: {sorted(totals)}")
    if len(quotes) < 5000:
        raise RuntimeError(f"Tencent quote coverage too low: {len(quotes)}")
    pages.sort()
    return quotes, {
        "reportedTotal": max(totals),
        "quoteCount": len(quotes),
        "pageRows": [x[2] for x in pages],
    }


def validate_index_mapping(item):
    code = str(item.get("swCode", "")).strip()
    local_codes = {str(x).split(".")[0].zfill(6) for x in (item.get("codes") or [])}
    if not code or len(local_codes) < 5:
        return item, None, "no index code or fewer than five constituents"
    params = urllib.parse.urlencode({"swindexcode": code, "page": "1", "page_size": "10000"})
    try:
        obj = get_json(SW_COMPONENT_BASE + "?" + params, "https://www.swsresearch.com/", SW_CONTEXT)
        node = obj.get("data") or {}
        rows = node.get("results") or []
        official_codes = {str(x.get("stockcode", "")).zfill(6) for x in rows if x.get("stockcode")}
        overlap = len(local_codes & official_codes)
        official_coverage = overlap / len(official_codes) if official_codes else 0
        local_coverage = overlap / len(local_codes) if local_codes else 0
        if len(official_codes) < 5 or official_coverage < 0.70 or local_coverage < 0.50:
            return item, {
                "officialCount": len(official_codes), "localCount": len(local_codes),
                "overlap": overlap, "officialCoverage": round(official_coverage * 100, 2),
                "localCoverage": round(local_coverage * 100, 2),
            }, "official component overlap below validation threshold"
        return item, {
            "officialCount": len(official_codes), "localCount": len(local_codes),
            "overlap": overlap, "officialCoverage": round(official_coverage * 100, 2),
            "localCoverage": round(local_coverage * 100, 2),
        }, None
    except Exception as exc:
        return item, None, f"{type(exc).__name__}: {exc}"


def main():
    members = json.loads(MEMBERS_FILE.read_text(encoding="utf-8"))
    industries = members.get("industries") or []
    if len(industries) < 150:
        raise RuntimeError(f"SW industry map incomplete: {len(industries)}")

    candidates = [x for x in industries if x.get("swCode") and len(x.get("codes") or []) >= 5]
    if len(candidates) < 20:
        raise RuntimeError(f"Too few index-code candidates: {len(candidates)}")

    quotes, quote_meta = fetch_tencent_quotes()
    validated = []
    validation_failures = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        futures = [pool.submit(validate_index_mapping, item) for item in candidates]
        for future in concurrent.futures.as_completed(futures):
            item, meta, error = future.result()
            if error:
                validation_failures.append({"industryCode": item.get("industryCode"),
                    "l3": item.get("l3"), "swCode": item.get("swCode"), "error": error, "validation": meta})
            else:
                validated.append((item, meta))
    if len(validated) < 10:
        raise RuntimeError(f"Only {len(validated)} L3 index mappings passed official constituent validation")

    histories = {}
    failures = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(sw_history, item) for item, _ in validated]
        for future in concurrent.futures.as_completed(futures):
            code, data, error = future.result()
            if data:
                histories[code] = data
            else:
                failures.append({"swCode": code, "error": error})

    if not histories:
        raise RuntimeError("No usable SW industry histories returned")
    trade_date = max(item["tradeDate"] for item in histories.values())
    validation_by_code = {item["swCode"]: meta for item, meta in validated}
    ranked = []
    stale = 0
    low_coverage = 0
    for item, _ in validated:
        code = item["swCode"]
        history = histories.get(code)
        if not history:
            continue
        if history["tradeDate"] != trade_date:
            stale += 1
            continue
        stock_codes = item.get("codes") or []
        matched = []
        for stock_code in stock_codes:
            symbol = tencent_symbol(stock_code)
            if symbol in quotes:
                matched.append(quotes[symbol])
        coverage = len(matched) / len(stock_codes) if stock_codes else 0
        if not stock_codes or coverage < 0.90:
            low_coverage += 1
            continue
        up_count = sum(1 for pct in matched if pct > 0)
        breadth = up_count / len(matched) * 100
        score = (
            history["change5d"] * 0.10
            + history["change20d"] * 0.35
            + history["change60d"] * 0.35
            + breadth * 0.20
        )
        ranked.append({
            "industryCode": item.get("industryCode"),
            "swCode": code,
            "l2": item["l2"],
            "l3": item["l3"],
            "memberCount": len(stock_codes),
            "quoteMatched": len(matched),
            "quoteCoverage": round(coverage * 100, 2),
            "indexComponentValidation": validation_by_code.get(code),
            "upCount": up_count,
            "breadth": round(breadth, 2),
            "change5d": round(history["change5d"], 2),
            "change20d": round(history["change20d"], 2),
            "change60d": round(history["change60d"], 2),
            "score": round(score, 4),
            "tradeDate": trade_date,
        })
    ranked.sort(key=lambda x: x["score"], reverse=True)
    if len(ranked) < 10:
        raise RuntimeError(f"Only {len(ranked)} industries passed freshness and quote coverage checks")

    payload = {
        "schemaVersion": 1,
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "tradeDate": trade_date,
        "source": "申万研究站官方三级行业历史行情 + 官方成分股交叉核验 + 腾讯财经个股涨跌幅",
        "formula": {
            "change5d": 0.10,
            "change20d": 0.35,
            "change60d": 0.35,
            "constituentUpBreadth": 0.20,
            "breadthDefinition": "当日上涨成分股数 / 有效行情成分股数 × 100",
        },
        "coverage": {
            "mappedIndustries": len(industries),
            "indexCodeCandidates": len(candidates),
            "officialComponentValidated": len(validated),
            "componentValidationFailed": len(validation_failures),
            "historyReturned": len(histories),
            "historyFailed": len(failures),
            "staleExcluded": stale,
            "lowQuoteCoverageExcluded": low_coverage,
            "rankedIndustries": len(ranked),
            **quote_meta,
        },
        "validationFailures": validation_failures,
        "failures": failures,
        "industries": ranked,
        "top10": ranked[:10],
    }
    temp = OUT_FILE.with_suffix(".json.tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    temp.replace(OUT_FILE)
    print(json.dumps({
        "tradeDate": trade_date,
        "coverage": payload["coverage"],
        "top10": ranked[:10],
        "validationFailureSamples": validation_failures[:12],
        "historyFailureSamples": failures[:12],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
