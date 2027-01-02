#!/usr/bin/env python3
"""Inspect CNINFO annual-report PDFs for exact financial-statement labels.

Field discovery only. Missing labels remain unknown; no CAN SLIM scoring.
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

# Annual reports use issuer-specific wording. Keep aliases explicit and do not
# infer ROIC from ROE or infer a missing cash-flow item as zero.
LABELS = {
    "deduct_parent_netprofit": [
        "扣除非经常性损益后的净利润",
        "扣除非经常性损益后归属于母公司股东的净利润",
        "扣除非经常性损益后归属于母公司普通股股东的净利润",
        "扣除非经常性损益后归属于本公司股东的净利润",
        "扣除非经常性损益后归属于本行股东的净利润",
        "扣除非经常性损益后归属于公司普通股股东的净利润",
        "扣除非经常性损益后归属于母公司所有者的净利润",
        "扣除非经常性损益后归属于上市公司股东的净利润",
        "扣非归母净利润",
    ],
    "parent_netprofit": [
        "归属于母公司股东的净利润",
        "归属于母公司所有者的净利润",
        "归属于母公司股东净利润",
        "归属于本行股东的净利润",
        "归属于本公司股东的净利润",
        "归属于上市公司股东的净利润",
    ],
    "roe": [
        "加权平均净资产收益率",
        "净资产收益率（加权）",
        "净资产收益率(加权)",
    ],
    "roic": ["投入资本回报率", "投入资本收益率", "投入资本报酬率", "ROIC"],
    "operating_cashflow": [
        "经营活动产生的现金流量净额",
        "经营活动现金流量净额",
    ],
    "capital_expenditure": [
        "购建固定资产、无形资产和其他长期资产支付的现金",
        "购建固定资产、无形资产及其他长期资产支付的现金",
        "购建固定资产、无形资产和其他长期资产所支付的现金",
        "购置固定资产、无形资产和其他长期资产支付的现金",
    ],
}
EXCLUDE = ("摘要", "英文", "English")


def download(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=90) as response:
        return response.read(), response.geturl(), response.headers.get("Content-Type", "")


def normalize(s):
    s = s.replace("\u3000", " ").replace("\xa0", " ")
    return re.sub(r"\s+", " ", s).strip()


def label_pattern(label):
    # PDF text extraction often inserts line breaks or spaces inside labels.
    parts = [re.escape(x) for x in re.split(r"\s+", label.strip()) if x]
    return re.compile(r"\s*".join(parts), re.I)


def scan_pages(doc, terms, max_hits=12, radius=260):
    hits = []
    for page_index, page in enumerate(doc):
        page_text = page.get_text("text")
        normalized = normalize(page_text)
        for term in terms:
            pattern = label_pattern(term)
            for match in pattern.finditer(normalized):
                start, end = match.span()
                hits.append({
                    "term": term,
                    "page": page_index + 1,
                    "matchedText": match.group(0),
                    "snippet": normalized[max(0, start-radius):min(len(normalized), end+radius)],
                })
                if len(hits) >= max_hits:
                    return hits
    return hits


def main():
    source = json.loads(SOURCE.read_text(encoding="utf-8"))
    result = {
        "schemaVersion": 2,
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "purpose": "Discover exact annual-report labels and page evidence; no investment scoring.",
        "sampleCount": len(source.get("stocks", {})),
        "documentCount": 0,
        "documents": [],
    }
    for code, stock in source.get("stocks", {}).items():
        reports = (stock.get("cninfo") or {}).get("annualReports") or []
        chosen = {}
        for row in reports:
            title = re.sub(r"<[^>]+>", "", str(row.get("title", "")))
            year = row.get("year")
            url_path = row.get("adjunctUrl")
            if not year or not url_path or any(x.lower() in title.lower() for x in EXCLUDE):
                continue
            if year not in chosen or len(title) > len(chosen[year].get("title", "")):
                chosen[year] = {**row, "title": title}
        for year, row in sorted(chosen.items()):
            url_path = row["adjunctUrl"]
            url = url_path if url_path.startswith("http") else "https://static.cninfo.com.cn/" + url_path.lstrip("/")
            item = {
                "code": code, "name": stock.get("name"), "year": year,
                "title": row["title"], "announcementId": row.get("announcementId"),
                "url": url,
            }
            try:
                raw, final_url, ctype = download(url)
                item.update({
                    "downloadBytes": len(raw), "contentType": ctype,
                    "isPdf": raw.startswith(b"%PDF-"), "finalUrl": final_url,
                })
                if not item["isPdf"]:
                    raise RuntimeError("downloaded attachment is not a PDF")
                with fitz.open(stream=raw, filetype="pdf") as doc:
                    item["pageCount"] = doc.page_count
                    item["textChars"] = sum(len(p.get_text("text")) for p in doc)
                    item["fields"] = {
                        key: scan_pages(doc, terms)
                        for key, terms in LABELS.items()
                    }
                item["fieldHits"] = {key: len(hits) for key, hits in item["fields"].items()}
                item["status"] = "text_extracted" if item["textChars"] > 1000 else "empty_or_scanned_pdf"
            except Exception as exc:
                item["status"] = "error"
                item["error"] = f"{type(exc).__name__}: {exc}"[:400]
            result["documents"].append(item)
            result["documentCount"] += 1
            print(json.dumps({
                "code": code, "year": year, "status": item["status"],
                "pageCount": item.get("pageCount"), "fieldHits": item.get("fieldHits"),
                "error": item.get("error"),
            }, ensure_ascii=False))
            time.sleep(0.2)

    # Coverage summary is descriptive only; a hit is not yet a validated value.
    result["coverage"] = {
        key: sum(bool(doc.get("fieldHits", {}).get(key)) for doc in result["documents"])
        for key in LABELS
    }
    result["warnings"] = [
        "A label hit is not a validated numeric value.",
        "ROIC is never substituted with ROE.",
        "Missing capital expenditure or cash-flow values remain unknown.",
        "Financial institutions may not have comparable industrial-capex semantics.",
    ]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({"output": str(OUT), "documents": result["documentCount"],
                      "coverage": result["coverage"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
