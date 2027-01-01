#!/usr/bin/env python3
"""Probe Tencent Finance universe and adjusted daily K-line endpoints.

This is a diagnostic only: it never publishes ranking data.
"""
import json
import re
import sys
import urllib.parse
import urllib.request

UA = "Mozilla/5.0 (compatible; CANSLIM-RS/1.0)"
HEADERS = {"User-Agent": UA, "Referer": "https://finance.qq.com/"}

def get(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=25) as resp:
        raw = resp.read()
        # Tencent quote endpoint may use GBK; K-line endpoint is UTF-8.
        return raw.decode("gbk", errors="replace")

def probe_universe(tag):
    url = "https://qt.gtimg.cn/q=" + tag
    raw = get(url)
    matches = re.findall(r'v_((?:sh|sz|bj)\\d{6})="([^"]*)"', raw)
    parsed = []
    for symbol, payload in matches:
        fields = payload.split("~")
        if len(fields) >= 3:
            code = fields[2].strip()
            name = fields[1].strip()
            if re.fullmatch(r"\\d{6}", code):
                parsed.append({"symbol": symbol, "code": code, "name": name})
    return {"tag": tag, "bytes": len(raw), "matches": len(matches),
            "parsed": len(parsed), "sample": parsed[:5],
            "looks_like_error": ("v_pv_none_match" in raw or not raw.strip())}


def probe_rank():
    params = urllib.parse.urlencode({
        "_appver": "11.17.0", "board_code": "aStock",
        "sort_type": "price", "direct": "down",
        "offset": "0", "count": "200"
    })
    url = "https://proxy.finance.qq.com/cgi/cgi-bin/rank/hs/getBoardRankList?" + params
    raw = get(url)
    obj = json.loads(raw)
    data = obj.get("data", {})
    rows = data.get("rank_list") or []
    return {"total": data.get("total"), "rows": len(rows),
            "sample": rows[:5], "keys": list(data.keys())}

def probe_kline(symbol):
    params = urllib.parse.urlencode({
        "_var": "kline_dayqfq",
        "param": f"{symbol},day,,,{160},qfq"
    })
    raw = get("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?" + params)
    body = raw[raw.find("=") + 1:] if "=" in raw else raw
    obj = json.loads(body)
    node = obj.get("data", {}).get(symbol, {})
    rows = node.get("qfqday") or node.get("day") or []
    return {"symbol": symbol, "rows": len(rows),
            "first": rows[0][0] if rows else None,
            "last": rows[-1][0] if rows else None,
            "sample": rows[-1][:6] if rows else None,
            "keys": list(node.keys())}

def main():
    result = {"universe": [], "rank": None, "kline": None, "errors": []}
    for tag in ("sha", "sza"):
        try:
            result["universe"].append(probe_universe(tag))
        except Exception as exc:
            result["errors"].append(f"{tag}: {type(exc).__name__}: {exc}")
    try:
        result["kline"] = probe_kline("sh600519")
    except Exception as exc:
        result["errors"].append(f"kline: {type(exc).__name__}: {exc}")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    # Diagnostic workflow remains successful so logs are available even on
    # transient upstream failures; the JSON explicitly records the failures.

if __name__ == "__main__":
    main()
