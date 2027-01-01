#!/usr/bin/env python3
"""Build IBD-style A-share RS ratings from Tencent adjusted daily K-lines.

Safe by default: --limit 20 is a small diagnostic run. Use --limit 0 for all
eligible stocks only after the diagnostic succeeds. The script never modifies
the existing app code.
"""
import argparse
import concurrent.futures
import json
import math
import re
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
HEADERS = {"User-Agent": UA, "Referer": "https://gu.qq.com/"}
PAGE_SIZE = 200
_tls = threading.local()

def get_bytes(url, timeout=12, retries=3):
    """Retry transient network failures with exponential backoff."""
    last_error = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except Exception as exc:
            last_error = exc
            if attempt + 1 >= retries:
                break
            delay = min(4.0, 0.8 * (2 ** attempt))
            print(f"请求暂时失败，第{attempt + 1}次重试，等待{delay:.1f}s：{type(exc).__name__}", flush=True)
            time.sleep(delay)
    raise last_error

def get_universe():
    stocks = []
    total = None
    offset = 0
    while total is None or offset < total:
        params = urllib.parse.urlencode({
            "_appver": "11.17.0", "board_code": "aStock",
            "sort_type": "price", "direct": "down",
            "offset": str(offset), "count": str(PAGE_SIZE)
        })
        url = "https://proxy.finance.qq.com/cgi/cgi-bin/rank/hs/getBoardRankList?" + params
        raw = get_bytes(url).decode("utf-8", errors="replace")
        obj = json.loads(raw)
        if obj.get("code") != 0:
            raise RuntimeError("腾讯股票列表接口返回异常：" + str(obj.get("msg")))
        data = obj.get("data") or {}
        rows = data.get("rank_list") or []
        if total is None:
            total = int(data.get("total") or 0)
        if not rows:
            break
        for row in rows:
            code = str(row.get("code") or "")
            name = str(row.get("name") or "")
            stype = str(row.get("stock_type") or "")
            state = str(row.get("state") or "")
            if not re.fullmatch(r"(?:sh|sz)\d{6}", code):
                continue
            if not stype.startswith("GP-A"):
                continue
            if state or re.search(r"(^|\*)ST|退", name, re.I):
                continue
            stocks.append({"symbol": code, "code": code[-6:], "name": name})
        offset += len(rows)
        if len(rows) < PAGE_SIZE:
            break
        time.sleep(0.12)
    # Stable unique symbols; no silent truncation.
    unique = {}
    for item in stocks:
        unique[item["symbol"]] = item
    return list(unique.values()), total

def fetch_eastmoney_kline(stock, count=260):
    """Fallback: Eastmoney push2his, fqt=1 (前复权), daily bars."""
    symbol = stock["symbol"]
    market = "1" if symbol.startswith("sh") else "0"
    secid = f"{market}.{symbol[-6:]}"
    params = urllib.parse.urlencode({
        "secid": secid, "klt": "101", "fqt": "1",
        "lmt": str(count), "end": "20500101",
        "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f52,f53,f54,f55,f56,f57"
    })
    url = "https://push2his.eastmoney.com/api/qt/stock/kline/get?" + params
    raw = get_bytes(url, timeout=10).decode("utf-8", errors="replace")
    obj = json.loads(raw)
    klines = ((obj.get("data") or {}).get("klines") or [])
    parsed = []
    for line in klines:
        fields = line.split(",")
        if len(fields) < 3:
            continue
        try:
            parsed.append((fields[0], float(fields[2])))
        except (TypeError, ValueError):
            continue
    parsed.sort(key=lambda x: x[0])
    if len(parsed) < 127:
        raise RuntimeError(f"东方财富历史K线不足：{len(parsed)}根")
    latest_date, latest = parsed[-1]
    p63, p126 = parsed[-64][1], parsed[-127][1]
    if min(latest, p63, p126) <= 0:
        raise RuntimeError("东方财富复权收盘价无效")
    recent = latest / p63 - 1
    prior = p63 / p126 - 1
    return {
        "code": stock["code"], "name": stock["name"], "symbol": symbol,
        "date": latest_date, "recent63": round(recent, 8),
        "prior63": round(prior, 8),
        "weighted": round(0.60 * recent + 0.40 * prior, 8),
        "bars": len(parsed), "source": "Eastmoney"
    }

def fetch_kline(stock, count=260):
    symbol = stock["symbol"]
    params = urllib.parse.urlencode({
        "_var": "kline_dayqfq",
        "param": f"{symbol},day,,,{count},qfq"
    })
    url = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?" + params
    tencent_error = None
    try:
        raw = get_bytes(url, timeout=8).decode("utf-8", errors="replace")
        body = raw[raw.find("=") + 1:] if "=" in raw else raw
        obj = json.loads(body)
        node = (obj.get("data") or {}).get(symbol) or {}
        rows = node.get("qfqday") or []
        parsed = []
        for row in rows:
            if len(row) < 3:
                continue
            try:
                parsed.append((str(row[0]), float(row[2])))
            except (TypeError, ValueError):
                continue
        parsed.sort(key=lambda x: x[0])
        if len(parsed) >= 127:
            latest_date, latest = parsed[-1]
            p63, p126 = parsed[-64][1], parsed[-127][1]
            if min(latest, p63, p126) > 0:
                recent = latest / p63 - 1
                prior = p63 / p126 - 1
                return {
                    "code": stock["code"], "name": stock["name"],
                    "symbol": symbol, "date": latest_date,
                    "recent63": round(recent, 8), "prior63": round(prior, 8),
                    "weighted": round(0.60 * recent + 0.40 * prior, 8),
                    "bars": len(parsed), "source": "Tencent"
                }
        tencent_error = f"腾讯K线不足或无效：{len(parsed)}根"
    except Exception as exc:
        tencent_error = str(exc)

    # Only failed/incomplete Tencent records fall back to Eastmoney.
    try:
        result = fetch_eastmoney_kline(stock, count=count)
        result["fallbackFrom"] = tencent_error
        return result
    except Exception as exc:
        return {
            "error": f"腾讯失败（{tencent_error}）；东方财富失败（{exc}）",
            "symbol": symbol
        }

def percentile_ratings(rows):
    ordered = sorted(rows, key=lambda x: x["weighted"])
    n = len(ordered)
    i = 0
    while i < n:
        j = i + 1
        while j < n and ordered[j]["weighted"] == ordered[i]["weighted"]:
            j += 1
        # Average rank for ties, mapped to 1..99.
        avg_rank = (i + j - 1) / 2
        rating = 1 if n <= 1 else max(1, min(99, int(round(1 + 98 * avg_rank / (n - 1)))))
        for k in range(i, j):
            ordered[k]["rating"] = rating
        i = j
    return ordered

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=20, help="20 for diagnostics; 0 for full market")
    ap.add_argument("--output", default="/tmp/rs-universe-test.json")
    ap.add_argument("--workers", type=int, default=3)
    args = ap.parse_args()

    universe, source_total = get_universe()
    if args.limit > 0 and len(universe) > args.limit:
        # Deterministic spread across the complete Tencent list, not only high-price rows.
        if args.limit == 1:
            universe = [universe[0]]
        else:
            indexes = [round(i * (len(universe) - 1) / (args.limit - 1)) for i in range(args.limit)]
            universe = [universe[i] for i in indexes]
    print(f"腾讯股票列表总数={source_total}；剔除ST/非普通A股后候选={len(universe)}；本次请求={len(universe)}", flush=True)

    results, failures = [], []
    started = time.monotonic()
    # Bounded parallelism avoids overwhelming Tencent and keeps diagnostics responsive.
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(args.workers, 4))) as pool:
        futures = {pool.submit(fetch_kline, item): item for item in universe}
        for done, future in enumerate(concurrent.futures.as_completed(futures), 1):
            item = futures[future]
            try:
                result = future.result()
                if result and "error" not in result:
                    results.append(result)
                else:
                    failures.append({"symbol": item["symbol"], "error": (result or {}).get("error", "历史K线不足")})
            except Exception as exc:
                failures.append({"symbol": item["symbol"], "error": str(exc)})
            if done % 10 == 0 or done == len(universe):
                elapsed = time.monotonic() - started
                rate = done / elapsed if elapsed > 0 else 0
                eta = (len(universe) - done) / rate if rate > 0 else 0
                print(f"进度 {done}/{len(universe)}；有效={len(results)}；失败/历史不足={len(failures)}；已用时={elapsed:.0f}s；预计剩余={eta:.0f}s", flush=True)

    if not results:
        raise RuntimeError("没有取得有效历史K线，拒绝生成RS评级")
    # Use one common latest session; stale or suspended stocks are not ranked.
    market_date = max(x["date"] for x in results)
    aligned = [x for x in results if x["date"] == market_date]
    if len(aligned) < max(10, int(len(universe) * 0.5)):
        raise RuntimeError(f"同一交易日有效样本过少：{len(aligned)}/{len(universe)}，拒绝发布")
    ranked = percentile_ratings(aligned)
    output = {
        "source": "Tencent Finance + Eastmoney adjusted daily K-line fallback",
        "algorithm": "63-session return 60% + prior 63-session return 40%; cross-sectional percentile 1-99",
        "asOf": market_date,
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "universeTotal": source_total,
        "candidateCount": len(universe),
        "sampleCount": len(ranked),
        "failureCount": len(failures),
        "coverage": round(len(ranked) / max(1, len(universe)), 4),
        "rows": sorted(ranked, key=lambda x: x["code"]),
        "failures": failures[:100]
    }
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, separators=(",", ":"))
    print(json.dumps({
        "asOf": output["asOf"], "sourceTotal": source_total,
        "candidateCount": len(universe), "sampleCount": len(ranked),
        "failureCount": len(failures), "coverage": output["coverage"], "failureExamples": failures[:10],
        "sample": sorted(ranked, key=lambda x: x["rating"], reverse=True)[:5],
        "output": args.output
    }, ensure_ascii=False, indent=2), flush=True)

if __name__ == "__main__":
    main()
