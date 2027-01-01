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
    quotes = {}
    totals = set()
    pages = []
    for offset in range(0, 5600, 200):
        params = urllib.parse.urlencode({
            "_appver": "11.17.0",
            "board_code": "aStock",
            "sort_type": "price",
            "direct": "down",
            "offset": str(offset),
            "count": "200",
        })
        url = QQ_BASE + "?" + params
        obj = get_json(url, "https://gu.qq.com/")
        data = obj.get("data") or {}
        total = int(data.get("total") or 0)
        totals.add(total)
        rows = data.get("rank_list") or []
        pages.append(len(rows))
        for row in rows:
            symbol = str(row.get("code", "")).lower()
            try:
                pct = float(row.get("zdf"))
            except (TypeError, ValueError):
                continue
            if symbol:
                quotes[symbol] = pct
    if len(totals) != 1 or not totals or max(totals) < 5000:
        raise RuntimeError(f"Tencent universe total inconsistent: {sorted(totals)}")
    if len(quotes) < 5000:
        raise RuntimeError(f"Tencent quote coverage too low: {len(quotes)}")
    return quotes, {"reportedTotal": max(totals), "quoteCount": len(quotes), "pageRows": pages}


def main():
    members = json.loads(MEMBERS_FILE.read_text(encoding="utf-8"))
    industries = members.get("industries") or []
    if len(industries) < 150:
        raise RuntimeError(f"SW industry map incomplete: {len(industries)}")
    if any(not item.get("swCode") for item in industries):
        raise RuntimeError("SW industry map lacks official swCode; refresh membership map first")

    quotes, quote_meta = fetch_tencent_quotes()
    histories = {}
    failures = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(sw_history, item) for item in industries]
        for future in concurrent.futures.as_completed(futures):
            code, data, error = future.result()
            if data:
                histories[code] = data
            else:
                failures.append({"swCode": code, "error": error})

    if not histories:
        raise RuntimeError("No usable SW industry histories returned")
    trade_date = max(item["tradeDate"] for item in histories.values())
    ranked = []
    stale = 0
    low_coverage = 0
    for item in industries:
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
            "swCode": code,
            "l2": item["l2"],
            "l3": item["l3"],
            "memberCount": len(stock_codes),
            "quoteMatched": len(matched),
            "quoteCoverage": round(coverage * 100, 2),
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
        raise RuntimeError(f"Only {len(ranked)} industries passed freshness and coverage checks")

    payload = {
        "schemaVersion": 1,
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "tradeDate": trade_date,
        "source": "申万研究站官方三级行业历史行情 + 腾讯财经全市场个股涨跌幅",
        "formula": {
            "change5d": 0.10,
            "change20d": 0.35,
            "change60d": 0.35,
            "constituentUpBreadth": 0.20,
            "breadthDefinition": "当日上涨成分股数 / 有效行情成分股数 × 100",
        },
        "coverage": {
            "mappedIndustries": len(industries),
            "historyReturned": len(histories),
            "historyFailed": len(failures),
            "staleExcluded": stale,
            "lowQuoteCoverageExcluded": low_coverage,
            "rankedIndustries": len(ranked),
            **quote_meta,
        },
        "failures": failures,
        "industries": ranked,
        "top10": ranked[:10],
    }
    temp = OUT_FILE.with_suffix(".json.tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    temp.replace(OUT_FILE)
    print(json.dumps({
        "tradeDate": trade_date,
        "coverage": payload["coverage"],
        "top10": ranked[:10],
        "failureSamples": failures[:12],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
