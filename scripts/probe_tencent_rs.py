#!/usr/bin/env python3
"""Diagnostic probes for Tencent A-share universe and K-line endpoints."""
import json
import re
import urllib.parse
import urllib.request

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
HEADERS = {"User-Agent": UA, "Referer": "https://gu.qq.com/"}

def get_bytes(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=25) as resp:
        return resp.read()

def probe_universe(tag):
    raw_bytes = get_bytes("https://qt.gtimg.cn/q=" + tag)
    raw = raw_bytes.decode("gbk", errors="replace")
    matches = re.findall(r'v_((?:sh|sz|bj)\d{6})="([^"]*)"', raw)
    parsed = []
    for symbol, payload in matches:
        fields = payload.split("~")
        if len(fields) >= 3 and re.fullmatch(r"\d{6}", fields[2].strip()):
            parsed.append({"symbol": symbol, "code": fields[2].strip(), "name": fields[1].strip()})
    return {"tag": tag, "bytes": len(raw_bytes), "matches": len(matches),
            "parsed": len(parsed), "sample": parsed[:5], "raw_sample": raw[:120]}

def probe_rank():
    pages = []
    for offset in (0, 200, 5380, 5580):
        params = urllib.parse.urlencode({
            "_appver": "11.17.0", "board_code": "aStock",
            "sort_type": "price", "direct": "down",
            "offset": str(offset), "count": "200"
        })
        url = "https://proxy.finance.qq.com/cgi/cgi-bin/rank/hs/getBoardRankList?" + params
        raw = get_bytes(url).decode("utf-8", errors="replace")
        obj = json.loads(raw)
        data = obj.get("data", {})
        rows = data.get("rank_list") or []
        pages.append({"offset": offset, "total": data.get("total"),
                      "rows": len(rows), "first": rows[0] if rows else None,
                      "last": rows[-1] if rows else None})
    return {"pages": pages}

def probe_kline(symbol):
    params = urllib.parse.urlencode({"_var": "kline_dayqfq", "param": f"{symbol},day,,,{260},qfq"})
    raw = get_bytes("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?" + params).decode("utf-8", errors="replace")
    body = raw[raw.find("=") + 1:] if "=" in raw else raw
    obj = json.loads(body)
    node = obj.get("data", {}).get(symbol, {})
    rows = node.get("qfqday") or node.get("day") or []
    return {"symbol": symbol, "rows": len(rows), "first": rows[0][0] if rows else None,
            "last": rows[-1][0] if rows else None, "sample": rows[-1][:6] if rows else None,
            "response_code": obj.get("code"), "node_keys": list(node.keys())}

def probe_industry_indexes():
    # Official SW2021 index codes: published L3 and parent L2 examples.
    symbols = ["sh850111", "sh850113", "sh850122", "sh850142", "sh801016"]
    results = []
    for symbol in symbols:
        try:
            results.append({"ok": True, **probe_kline(symbol)})
        except Exception as exc:
            results.append({"ok": False, "symbol": symbol, "error": f"{type(exc).__name__}: {exc}"})
    return results

def probe_legulegu():
    urls = [
        "https://legulegu.com/stockdata/sw-industry-overview",
        "https://legulegu.com/stockdata/index-composition?industryCode=850111.SI",
        "https://legulegu.com/stockdata/index-composition?industryCode=850113.SI",
    ]
    out = []
    for url in urls:
        try:
            raw = get_bytes(url)
            html = raw.decode("utf-8", errors="replace")
            scripts = re.findall(r\"<script[^>]+src=['\\\"]([^'\\\"]+)\", html, flags=re.I)
            out.append({"url": url, "bytes": len(raw), "title": re.findall(r'<title[^>]*>(.*?)</title>', html, flags=re.I|re.S)[:1],
                        "has_850111": "850111" in html, "has_table": "<table" in html.lower(),
                        "scripts": scripts[:30], "snippet": html[:500]})
        except Exception as exc:
            out.append({"url": url, "error": f"{type(exc).__name__}: {exc}"})
    return out

def main():
    result = {"universe": [], "rank": None, "kline": None, "sw_industry_indexes": [], "legulegu": [], "errors": []}
    for tag in ("sha", "sza"):
        try:
            result["universe"].append(probe_universe(tag))
        except Exception as exc:
            result["errors"].append(f"{tag}: {type(exc).__name__}: {exc}")
    try:
        result["rank"] = probe_rank()
    except Exception as exc:
        result["errors"].append(f"rank: {type(exc).__name__}: {exc}")
    try:
        result["kline"] = probe_kline("sh600519")
    except Exception as exc:
        result["errors"].append(f"kline: {type(exc).__name__}: {exc}")
    result["sw_industry_indexes"] = probe_industry_indexes()\n    result["legulegu"] = probe_legulegu()
    print(json.dumps(result, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
