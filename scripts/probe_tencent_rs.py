#!/usr/bin/env python3
"""Diagnostic probes for Tencent A-share universe and K-line endpoints."""
import json
import re
import ssl
import certifi
import urllib.parse
import urllib.request
import urllib.error

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
HEADERS = {"User-Agent": UA, "Referer": "https://gu.qq.com/"}

def get_bytes(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=25, context=ssl.create_default_context(cafile=certifi.where())) as resp:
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
            scripts = re.findall(r"<script[^>]+src=['\"]([^'\"]+)", html, flags=re.I)
            out.append({"url": url, "bytes": len(raw), "title": re.findall(r'<title[^>]*>(.*?)</title>', html, flags=re.I|re.S)[:1],
                        "has_850111": "850111" in html, "has_table": "<table" in html.lower(),
                        "scripts": scripts[:30], "snippet": html[:500]})
        except Exception as exc:
            out.append({"url": url, "error": f"{type(exc).__name__}: {exc}"})
    return out


def eastmoney_json(url, params):
    query = urllib.parse.urlencode(params)
    req = urllib.request.Request(url + "?" + query, headers={
        "User-Agent": UA, "Referer": "https://quote.eastmoney.com/"
    })
    with urllib.request.urlopen(req, timeout=25, context=ssl.create_default_context(cafile=certifi.where())) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))

def probe_eastmoney_sw3():
    base = "https://push2.eastmoney.com/api/qt/clist/get"
    common = {"pn": 1, "po": 1, "np": 1, "ut": "bd1d9ddb04089700cf9c27f6f7426281",
              "fltt": 2, "invt": 2, "fid": "f3"}
    data = eastmoney_json(base, {**common, "fs": "m:90+t:4+f:!50",
                                 "fields": "f12,f14,f2,f3", "pz": 2000})
    node = data.get("data") or {}
    diff = node.get("diff") or []
    if isinstance(diff, dict):
        diff = list(diff.values())
    boards = [{"code": str(x.get("f12","")), "name": x.get("f14",""),
               "change_pct": x.get("f3")} for x in diff]
    samples = []
    for board in boards[:3]:
        try:
            cons = eastmoney_json(base, {**common, "fs": "b:" + board["code"],
                                         "fields": "f12,f14", "pz": 5000})
            cn = cons.get("data") or {}
            members = cn.get("diff") or []
            if isinstance(members, dict):
                members = list(members.values())
            sample_members = [{"code": str(x.get("f12","")), "name": x.get("f14","")}
                              for x in members[:5]]
            kp = {"secid": "90." + board["code"], "klt": 101, "fqt": 1,
                  "fields1": "f1,f2,f3", "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
                  "beg": "20261001", "end": "20270101", "lmt": 100,
                  "ut": common["ut"]}
            kl = eastmoney_json("https://push2his.eastmoney.com/api/qt/stock/kline/get", kp)
            kn = kl.get("data") or {}
            rows = kn.get("klines") or []
            samples.append({"board": board, "member_total": (cn.get("total") if isinstance(cn,dict) else None),
                            "member_rows": len(members), "member_sample": sample_members,
                            "kline_code": kn.get("code"), "kline_rows": len(rows),
                            "kline_first": rows[0] if rows else None,
                            "kline_last": rows[-1] if rows else None})
        except Exception as exc:
            samples.append({"board": board, "error": f"{type(exc).__name__}: {exc}"})
    return {"total": node.get("total"), "returned": len(boards), "boards_sample": boards[:12],
            "boards_last": boards[-3:], "samples": samples}

def probe_sw_official():
    out = []
    for code, name in [("850111", "种子"), ("850113", "其他种植业"), ("850122", "粮食种植")]:
        url = "https://www.swsresearch.com/institute_sw/allIndex/releasedIndex/releasedetail?" + urllib.parse.urlencode({"code": code, "name": name})
        try:
            raw = get_bytes(url)
            html = raw.decode("utf-8", errors="replace")
            out.append({"code": code, "name": name, "bytes": len(raw),
                        "title": re.findall(r"<title[^>]*>(.*?)</title>", html, flags=re.I|re.S)[:1],
                        "has_code": code in html, "has_history_words": any(x in html for x in ("历史行情", "日期", "收盘")),
                        "scripts": re.findall(r"<script[^>]+src=['\\\"]([^'\\\"]+)", html, flags=re.I)[:20],
                        "snippet": html[:1200]})
        except Exception as exc:
            out.append({"code": code, "name": name, "error": f"{type(exc).__name__}: {exc}"})
    return out

def probe_ths_industry():
    out = []
    for code in ("881121", "881273", "881101"):
        url = "https://q.10jqka.com.cn/thshy/detail/code/" + code + "/"
        try:
            raw = get_bytes(url)
            html = raw.decode("gbk", errors="replace")
            out.append({"code": code, "bytes": len(raw),
                        "title": re.findall(r"<title[^>]*>(.*?)</title>", html, flags=re.I|re.S)[:1],
                        "has_kline": any(x in html.lower() for x in ("kline", "chart", "history")),
                        "snippet": html[:1000]})
        except Exception as exc:
            out.append({"code": code, "error": f"{type(exc).__name__}: {exc}"})
    return out


def probe_frontend_api_assets(base_url, html, max_assets=12):
    paths = re.findall(r'<script[^>]+src=[\'"]([^\'"]+)', html, flags=re.I)
    results = []
    for path in paths[:max_assets]:
        if path.startswith("//"):
            url = "https:" + path
        elif path.startswith("/"):
            url = base_url.rstrip("/") + path
        elif path.startswith("http"):
            url = path
        else:
            continue
        try:
            raw = get_bytes(url)
            body = raw.decode("utf-8", errors="replace")
            matches = re.findall(r'.{0,100}(?:kline|history|index|quote|api/|json|chart|releasedetail).{0,180}', body, flags=re.I)
            results.append({"url": url, "bytes": len(raw), "matches": matches[:18]})
        except Exception as exc:
            results.append({"url": url, "error": f"{type(exc).__name__}: {exc}"})
    return results

def probe_ths_api_assets():
    out = []
    for code in ("881121", "881273", "881101"):
        url = "https://q.10jqka.com.cn/thshy/detail/code/" + code + "/"
        try:
            raw = get_bytes(url)
            html = raw.decode("gbk", errors="replace")
            out.append({"code": code, "assets": probe_frontend_api_assets("https://q.10jqka.com.cn", html)})
        except Exception as exc:
            out.append({"code": code, "error": f"{type(exc).__name__}: {exc}"})
    return out

def probe_sw_frontend_assets():
    url = "https://www.swsresearch.com/institute_sw/allIndex/releasedIndex/releasedetail?code=850111&name=种子"
    try:
        raw = get_bytes(url)
        html = raw.decode("utf-8", errors="replace")
        assets = probe_frontend_api_assets("https://www.swsresearch.com", html, max_assets=3)
        return {"bytes": len(raw), "assets": assets}
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}


def sw_api_json(path, params):
    url = "https://www.swsresearch.com/institute-sw/api/" + path + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": "https://www.swsresearch.com/"})
    context = ssl._create_unverified_context()
    with urllib.request.urlopen(req, timeout=30, context=context) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace")), url


def probe_sw_index_list():
    out = []
    for index_type in ("三级行业", "二级行业", "一级行业"):
        try:
            obj, url = sw_api_json("index_publish/current/", {
                "page": "1", "page_size": "500", "indextype": index_type
            })
            node = obj.get("data") or {}
            rows = node.get("results") or []
            out.append({
                "type": index_type, "url": url, "count": node.get("count"),
                "rows": len(rows), "sample": rows[:8],
                "last": rows[-3:] if rows else [],
            })
        except Exception as exc:
            out.append({"type": index_type, "error": f"{type(exc).__name__}: {exc}"})
    return out

def probe_sw_direct_api():
    out = []
    for code in ("850111", "850113", "850122", "850142", "801016"):
        item = {"code": code}
        try:
            hist, hist_url = sw_api_json("index_publish/trend/", {"swindexcode": code, "period": "DAY"})
            data = hist.get("data") or []
            item["history_url"] = hist_url
            item["history_rows"] = len(data) if isinstance(data, list) else None
            if isinstance(data, list) and data:
                item["history_first"] = data[0]
                item["history_last"] = data[-1]
            else:
                item["history_payload"] = str(hist)[:500]
        except Exception as exc:
            item["history_error"] = f"{type(exc).__name__}: {exc}"
        try:
            comp, comp_url = sw_api_json("index_publish/details/component_stocks/", {"swindexcode": code, "page": "1", "page_size": "10000"})
            node = comp.get("data") or {}
            rows = node.get("results") or []
            item["component_url"] = comp_url
            item["component_total"] = node.get("count")
            item["component_rows"] = len(rows)
            item["component_sample"] = rows[:2]
        except Exception as exc:
            item["component_error"] = f"{type(exc).__name__}: {exc}"
        out.append(item)
    return out

def main():
    result = {"universe": [], "rank": None, "kline": None, "sw_industry_indexes": [], "legulegu": [], "eastmoney_sw3": None, "sw_official": [], "ths_industry": [], "ths_api_assets": [], "sw_frontend_assets": None, "sw_direct_api": [], "sw_index_list": [], "errors": []}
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
    result["sw_industry_indexes"] = probe_industry_indexes()
    try:
        result["eastmoney_sw3"] = probe_eastmoney_sw3()
    except Exception as exc:
        result["errors"].append(f"eastmoney_sw3: {type(exc).__name__}: {exc}")
    result["legulegu"] = probe_legulegu()
    result["sw_official"] = probe_sw_official()
    result["ths_industry"] = probe_ths_industry()
    result["ths_api_assets"] = probe_ths_api_assets()
    result["sw_frontend_assets"] = probe_sw_frontend_assets()
    result["sw_direct_api"] = probe_sw_direct_api()
    result["sw_index_list"] = probe_sw_index_list()
    print(json.dumps(result, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
