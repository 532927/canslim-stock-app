#!/usr/bin/env python3
"""Probe official exchange/disclosure report access for six A-share samples.

This is an availability/format test only. It never produces CAN SLIM pass/fail results.
"""
import json
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "exchange_source_probe.json"
SAMPLES = {
    "600519": {"name": "贵州茅台", "exchange": "SSE"},
    "600900": {"name": "长江电力", "exchange": "SSE"},
    "601318": {"name": "中国平安", "exchange": "SSE"},
    "000858": {"name": "五粮液", "exchange": "SZSE"},
    "000538": {"name": "云南白药", "exchange": "SZSE"},
    "000001": {"name": "平安银行", "exchange": "SZSE"},
    "688188": {"name": "柏楚电子", "exchange": "SSE"},
    "688578": {"name": "艾力斯", "exchange": "SSE"},
    "920160": {"name": "北矿检测", "exchange": "BSE"},
    "920206": {"name": "彩客科技", "exchange": "BSE"},
}
YEARS = (2023, 2024, 2025)
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
BASE_HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/json,application/pdf,*/*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

def request(url, data=None, headers=None, timeout=35):
    merged = dict(BASE_HEADERS)
    if headers:
        merged.update(headers)
    body = None if data is None else urllib.parse.urlencode(data).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=merged, method="GET" if body is None else "POST")
    with urllib.request.urlopen(req, timeout=timeout) as response:
        raw = response.read()
        return response.status, raw, response.headers.get("Content-Type", ""), response.geturl()

def safe_text(raw):
    return raw.decode("utf-8", errors="replace")

def probe_sse(code, year):
    # Public SSE company performance page; parameters are visible in the official page URL.
    params = {
        "COMPANY_CODE": code,
        "REPORT_PERIOD_ID": "1000",
        "REPORT_YEAR": str(year),
    }
    url = "https://www.sse.com.cn/disclosure/listedinfo/listedcompanies/index_detail.shtml?" + urllib.parse.urlencode(params)
    try:
        status, raw, ctype, final_url = request(
            url, headers={"Referer": "https://www.sse.com.cn/disclosure/listedinfo/listedcompanies/"})
        html = safe_text(raw)
        title = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
        # Inspect linked scripts for the real data endpoint; HTTP 200 alone is not proof of data.
        script_urls = [urllib.parse.urljoin(final_url, src) for src in
                       re.findall(r"""<script[^>]+src=["\']([^"\']+)["\']""", html, re.I)]
        script_evidence = []
        for js_url in script_urls[:18]:
            try:
                js_status, js_raw, _, _ = request(js_url, timeout=20)
                js = safe_text(js_raw)
                hints = re.findall(r"""[^"\']{0,100}(?:ajax|api|json|performance|report|company)[^"\']{0,120}""", js, re.I)
                if hints:
                    script_evidence.append({"url": js_url, "http": js_status, "bytes": len(js_raw), "endpointHints": hints[:12]})
            except Exception as js_exc:
                script_evidence.append({"url": js_url, "error": str(js_exc)[:160]})
            time.sleep(0.05)
        labels = ["扣非净利润", "经营现金流", "净资产收益率", "资产负债率"]
        return {
            "status": "http_ok", "http": status, "contentType": ctype,
            "bytes": len(raw), "finalUrl": final_url,
            "title": re.sub(r"\\s+", " ", title.group(1)).strip() if title else None,
            "visibleMetricLabels": [label for label in labels if label in html],
            "containsCompanyCode": code in html,
            "containsReportYear": str(year) in html,
            "scriptCount": len(script_urls), "scriptEvidence": script_evidence,
            "htmlPreview": re.sub(r"\\s+", " ", html[:500])[:350],
        }
    except Exception as exc:
        return {"status": "error", "error": f"{type(exc).__name__}: {exc}"[:350], "url": url}

def resolve_cninfo_org(code):
    """Resolve CNINFO's current orgId instead of guessing stock=<code>."""
    url = "https://www.cninfo.com.cn/new/information/topSearch/query"
    status, raw, ctype, final_url = request(
        url, data={"keyWord": code, "maxNum": "10"},
        headers={"Origin": "https://www.cninfo.com.cn",
                 "Referer": "https://www.cninfo.com.cn/",
                 "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                 "X-Requested-With": "XMLHttpRequest"})
    obj = json.loads(safe_text(raw).lstrip("\\ufeff"))
    rows = obj if isinstance(obj, list) else (obj.get("stockList") or obj.get("data") or [])
    if not isinstance(rows, list):
        rows = []
    matched = [row for row in rows if str(row.get("code") or row.get("SECURITY_CODE") or "") == code]
    org_id = None
    if matched:
        org_id = matched[0].get("orgId") or matched[0].get("org_id") or matched[0].get("ORG_ID")
    return {"status": "resolved" if org_id else "not_found", "http": status,
            "contentType": ctype, "bytes": len(raw), "rowCount": len(rows),
            "matchedCount": len(matched), "orgId": org_id, "sample": matched[:1],
            "finalUrl": final_url}


def cninfo_query(code, exchange):
    # CNINFO expects stock=<security code>,<resolved orgId>.
    column = {"SSE": "sse", "SZSE": "szse", "BSE": "bjse"}.get(exchange, "szse")
    plate = {"SSE": "sh", "SZSE": "sz", "BSE": "bj"}.get(exchange, "sz")
    org = resolve_cninfo_org(code)
    if not org.get("orgId"):
        return {"status": "org_id_unresolved", "orgLookup": org, "annualReportsFound": 0}
    url = "https://www.cninfo.com.cn/new/hisAnnouncement/query"
    form = {
        "pageNum": "1", "pageSize": "100", "tabName": "fulltext",
        "column": column, "plate": plate,
        "stock": code + "," + str(org["orgId"]),
        "searchkey": "年度报告", "secid": "",
        "category": "category_ndbg_szsh;", "trade": "",
        "seDate": "2023-01-01~2026-12-31",
        "sortName": "", "sortType": "", "isHLtitle": "true",
    }
    status, raw, ctype, final_url = request(
        url, data=form,
        headers={"Origin": "https://www.cninfo.com.cn",
                 "Referer": "https://www.cninfo.com.cn/new/disclosure",
                 "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                 "X-Requested-With": "XMLHttpRequest"})
    obj = json.loads(safe_text(raw).lstrip("\\ufeff"))
    rows = obj.get("announcements") or []
    if not isinstance(rows, list):
        raise RuntimeError("CNINFO announcements field is not a list")
    annual = []
    for row in rows:
        title = str(row.get("announcementTitle") or "")
        adjunct = str(row.get("adjunctUrl") or "")
        year_match = re.search(r"(202[345])", title)
        if year_match and ("年度报告" in title or "年报" in title):
            annual.append({
                "year": int(year_match.group(1)), "title": title,
                "announcementTime": row.get("announcementTime"),
                "adjunctUrl": adjunct, "announcementId": row.get("announcementId"),
                "secCode": row.get("secCode"), "secName": row.get("secName"),
                "formatHint": adjunct.rsplit(".", 1)[-1].lower() if "." in adjunct else None,
            })
    return {"status": "http_ok", "http": status, "contentType": ctype,
            "bytes": len(raw), "totalAnnouncementCount": obj.get("totalRecordNum"),
            "returnedRows": len(rows), "annualReportsFound": len(annual),
            "orgLookup": {k: v for k, v in org.items() if k != "sample"},
            "annualReports": annual, "responseKeys": sorted(obj.keys()),
            "finalUrl": final_url}


def download_report(report):
    path = report.get("adjunctUrl")
    if not path:
        return {"status": "missing_attachment_url"}
    url = path if path.startswith("http") else "https://static.cninfo.com.cn/" + path.lstrip("/")
    try:
        status, raw, ctype, final_url = request(
            url, headers={"Referer": "https://www.cninfo.com.cn/"}, timeout=60)
        prefix = raw[:16]
        is_pdf = raw.startswith(b"%PDF-")
        is_zip = raw.startswith(b"PK\x03\x04")
        return {
            "status": "downloaded", "http": status, "contentType": ctype,
            "bytes": len(raw), "isPdf": is_pdf, "isZipOrOffice": is_zip,
            "magicHex": prefix.hex(), "finalUrl": final_url,
        }
    except Exception as exc:
        return {"status": "error", "error": f"{type(exc).__name__}: {exc}"[:350], "url": url}

def probe_szse_home():
    url = "https://www.szse.cn/"
    try:
        status, raw, ctype, final_url = request(url, timeout=25)
        html = safe_text(raw)
        return {"status": "http_ok", "http": status, "contentType": ctype,
                "bytes": len(raw), "finalUrl": final_url,
                "containsDisclosureText": "信息披露" in html}
    except Exception as exc:
        return {"status": "error", "error": f"{type(exc).__name__}: {exc}"[:300]}

def main():
    report = {
        "schemaVersion": 1,
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "purpose": "Official exchange/disclosure source availability and document-format probe; not a financial dataset and not investment advice.",
        "years": list(YEARS),
        "sampleCount": len(SAMPLES),
        "sourceNotes": {
            "SSE": "Official SSE listed-company performance page, using its public query parameters.",
            "SZSE": "SZSE official disclosure portal checked; report search/download tested through CNINFO, the designated disclosure website.",
            "CNINFO": "Public announcement search endpoint; access and usage terms should be reviewed before production-scale automation.",
        },
        "szseOfficialSite": probe_szse_home(),
        "stocks": {},
    }
    for code, meta in SAMPLES.items():
        item = {"name": meta["name"], "exchange": meta["exchange"], "ssePages": {}, "cninfo": None}
        if meta["exchange"] == "SSE":
            for year in YEARS:
                item["ssePages"][str(year)] = probe_sse(code, year)
                time.sleep(0.25)
        try:
            item["cninfo"] = cninfo_query(code, meta["exchange"])
            # Download up to one official annual-report file per year to confirm actual document access.
            for row in item["cninfo"]["annualReports"]:
                row["download"] = download_report(row)
                time.sleep(0.25)
        except Exception as exc:
            item["cninfo"] = {"status": "error", "error": f"{type(exc).__name__}: {exc}"[:400]}
        report["stocks"][code] = item
        print(json.dumps({
            "code": code, "exchange": meta["exchange"],
            "sse": item["ssePages"],
            "cninfo": ({k: v for k, v in (item["cninfo"] or {}).items() if k != "annualReports"}
                       | {"annualReports": item["cninfo"].get("annualReports", [])} if isinstance(item["cninfo"], dict) else None)
        }, ensure_ascii=False))
        time.sleep(0.5)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({"output": str(OUT), "bytes": OUT.stat().st_size}, ensure_ascii=False))

if __name__ == "__main__":
    main()
