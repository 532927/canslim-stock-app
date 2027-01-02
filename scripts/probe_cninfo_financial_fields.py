#!/usr/bin/env python3
"""Inspect CNINFO annual-report PDFs for exact financial-statement labels.

This is a field-discovery/coverage probe. It does not calculate CAN SLIM results.
"""
import json
import re
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import fitz

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "data" / "exchange_source_probe.json"
OUT = ROOT / "data" / "cninfo_financial_field_probe.json"
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
HEADERS = {"User-Agent": UA, "Referer": "https://www.cninfo.com.cn/"}
LABELS = {
    "deduct_parent_netprofit": [
        "扣除非经常性损益后的净利润", "扣除非经常性损益后归属于母公司股东的净利润",
        "归属于母公司股东的扣除非经常性损益的净利润", "扣非归母净利润",
    ],
    "parent_netprofit": [
        "归属于母公司股东的净利润", "归属于母公司所有者的净利润",
        "归属于母公司股东净利润",
    ],
    "roe": ["加权平均净资产收益率", "净资产收益率（加权）", "净资产收益率"],
    "roic": ["投入资本回报率", "投入资本收益率", "ROIC"],
    "operating_cashflow": ["经营活动产生的现金流量净额", "经营活动现金流量净额"],
    "capital_expenditure": [
        "购建固定资产、无形资产和其他长期资产支付的现金",
        "购建固定资产、无形资产及其他长期资产支付的现金",
    ],
}
EXCLUDE = ("摘要", "英文", "English")


def download(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=90) as response:
        return response.read(), response.geturl(), response.headers.get("Content-Type", "")


def normalize(s):
    return re.sub(r"\\s+", " ", s).replace("\u3000", " ").strip()


def snippets_for(text, terms, radius=180):
    hits = []
    for term in terms:
        start = 0
        while True:
            pos = text.find(term, start)
            if pos < 0:
                break
            hits.append({"term": term, "snippet": normalize(text[max(0, pos-radius):pos+len(term)+radius])})
            start = pos + len(term)
            if len(hits) >= 8:
                return hits
    return hits


def main():
    source = json.loads(SOURCE.read_text(encoding="utf-8"))
    result = {
        "schemaVersion": 1,
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "purpose": "Discover exact financial labels and page text in official annual-report PDFs; no investment scoring.",
        "sampleCount": len(source.get("stocks", {})),
        "documentCount": 0,
        "documents": [],
    }
    for code, stock in source.get("stocks", {}).items():
        cninfo = stock.get("cninfo") or {}
        reports = cninfo.get("annualReports") or []
        chosen = {}
        for row in reports:
            title = re.sub(r"<[^>]+>", "", str(row.get("title", "")))
            year = row.get("year")
            url_path = row.get("adjunctUrl")
            if not year or not url_path or any(x.lower() in title.lower() for x in EXCLUDE):
                continue
            # Prefer the full Chinese annual report over summaries/English versions.
            if year not in chosen or len(title) > len(chosen[year].get("title", "")):
                chosen[year] = {**row, "title": title}
        for year, row in sorted(chosen.items()):
            url_path = row["adjunctUrl"]
            url = url_path if url_path.startswith("http") else "https://static.cninfo.com.cn/" + url_path.lstrip("/")
            item = {"code": code, "name": stock.get("name"), "year": year,
                    "title": row["title"], "announcementId": row.get("announcementId"),
                    "url": url}
            try:
                raw, final_url, ctype = download(url)
                item.update({"downloadBytes": len(raw), "contentType": ctype,
                             "isPdf": raw.startswith(b"%PDF-"), "finalUrl": final_url})
                if not item["isPdf"]:
                    raise RuntimeError("downloaded attachment is not a PDF")
                doc = fitz.open(stream=raw, filetype="pdf")
                item["pageCount"] = doc.page_count
                full_text = "\n".join(page.get_text("text") for page in doc)
                item["textChars"] = len(full_text)
                item["fields"] = {
                    key: snippets_for(full_text, terms)
                    for key, terms in LABELS.items()
                }
                item["fieldHits"] = {key: len(hits) for key, hits in item["fields"].items()}
                item["status"] = "text_extracted" if len(full_text) > 1000 else "empty_or_scanned_pdf"
                doc.close()
            except Exception as exc:
                item["status"] = "error"
                item["error"] = f"{type(exc).__name__}: {exc}"[:400]
            result["documents"].append(item)
            result["documentCount"] += 1
            print(json.dumps({"code": code, "year": year, "status": item["status"],
                              "fieldHits": item.get("fieldHits"), "error": item.get("error")},
                             ensure_ascii=False))
            time.sleep(0.2)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({"output": str(OUT), "documents": result["documentCount"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
