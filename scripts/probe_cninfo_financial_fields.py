#!/usr/bin/env python3
"""Extract numeric candidates adjacent to financial labels in CNINFO annual reports.

This is a validation probe, not a production scoring feed. It preserves page,
context, unit hints and all candidates; ambiguous values remain unverified.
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
        "扣除非经常性损益后归属于母公司普通股股东的净利润",
        "扣除非经常性损益后归属于母公司股东的净利润",
        "扣除非经常性损益后的归属于母公司股东的净利润",
        "归属于母公司股东的扣除非经常性损益的净利润",
        "扣除非经常性损益后归属于母公司所有者的净利润",
        "扣除非经常性损益后归属于上市公司股东的净利润",
        "扣除非经常性损益后归属于本行股东的净利润",
        "扣除非经常性损益后归属于本公司股东的净利润",
        "扣除非经常性损益后的净利润",
        "扣非后归母净利润", "扣非归母净利润",
    ],
    "parent_netprofit": [
        "归属于母公司普通股股东的净利润", "归属于母公司股东的净利润",
        "归属于母公司所有者的净利润", "归属于上市公司股东的净利润",
        "归属于本行股东的净利润", "归属于本公司股东的净利润",
        "归属于本行普通股股东的净利润",
    ],
    "roe": ["加权平均净资产收益率", "净资产收益率（加权）", "净资产收益率(加权)"],
    "roic": ["投入资本回报率", "投入资本收益率", "投入资本报酬率", "ROIC"],
    "operating_cashflow": ["经营活动产生的现金流量净额", "经营活动现金流量净额"],
    "capital_expenditure": [
        "购建固定资产、无形资产和其他长期资产支付的现金",
        "购建固定资产、无形资产及其他长期资产支付的现金",
        "购建固定资产、无形资产和其他长期资产所支付的现金",
        "购建固定资产、无形资产及其他长期资产所支付的现金",
        "购置固定资产、无形资产和其他长期资产支付的现金",
    ],
}
EXCLUDE = ("摘要", "英文", "English")
NUMBER = re.compile(r"(?<![A-Za-z])\(?-?\d[\d,]*(?:\.\d+)?\)?%?")


def download(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=90) as response:
        return response.read(), response.geturl(), response.headers.get("Content-Type", "")


def normalize(s):
    s = s.replace("\u3000", " ").replace("\xa0", " ")
    s = re.sub(r"[ \t\r\n]+", " ", s)
    return s.strip()


def label_pattern(label):
    return re.compile(r"\s*".join(re.escape(x) for x in label.split()), re.I)


def parse_number(token):
    percent = token.endswith("%")
    raw = token[:-1] if percent else token
    negative = raw.startswith("(") and raw.endswith(")")
    raw = raw.strip("()").replace(",", "")
    try:
        value = float(raw)
        if negative:
            value = -value
        return {"value": value, "isPercent": percent, "raw": token}
    except ValueError:
        return None


def extract_candidates(doc, field, terms, max_hits=30):
    hits, seen = [], set()
    for page_index, page in enumerate(doc):
        raw_text = page.get_text("text")
        text = normalize(raw_text)
        for term in terms:
            for match in label_pattern(term).finditer(text):
                # Keep the table row and nearby header, but don't treat every
                # later number in a paragraph as a field value.
                start = max(0, match.start() - 180)
                end = min(len(text), match.end() + 190)
                context = text[start:end]
                tail = text[match.end():min(len(text), match.end() + 150)]
                tokens = NUMBER.findall(tail)
                numbers = []
                for token in tokens[:8]:
                    parsed = parse_number(token)
                    if parsed:
                        numbers.append(parsed)
                key = (page_index + 1, term, context[:100])
                if key in seen:
                    continue
                seen.add(key)
                unit = "percent" if field == "roe" else (
                    "unknown_currency_unit" if re.search(r"单位\s*[:：]?\s*元", context) else "unknown"
                )
                if re.search(r"单位\s*[:：]?\s*亿元|人民币亿元|（亿元）", context):
                    unit = "亿元"
                elif re.search(r"单位\s*[:：]?\s*万元|（万元）", context):
                    unit = "万元"
                elif re.search(r"单位\s*[:：]?\s*百万元|人民币百万元", context):
                    unit = "百万元"
                elif re.search(r"单位\s*[:：]?\s*元|（元）", context):
                    unit = "元"
                hits.append({
                    "term": term, "page": page_index + 1,
                    "matchedText": match.group(0),
                    "numbersAfterLabel": numbers,
                    "unitHint": unit,
                    "context": context,
                    "candidateStatus": "numeric_candidates_found" if numbers else "label_only",
                })
                if len(hits) >= max_hits:
                    return hits
    return hits


def main():
    source = json.loads(SOURCE.read_text(encoding="utf-8"))
    result = {
        "schemaVersion": 3,
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "purpose": "Extract numeric candidates next to annual-report labels; not production scoring.",
        "sampleCount": len(source.get("stocks", {})),
        "documentCount": 0, "documents": [],
    }
    for code, stock in source.get("stocks", {}).items():
        reports = (stock.get("cninfo") or {}).get("annualReports") or []
        chosen = {}
        for row in reports:
            title = re.sub(r"<[^>]+>", "", str(row.get("title", "")))
            year, url_path = row.get("year"), row.get("adjunctUrl")
            if not year or not url_path or any(x.lower() in title.lower() for x in EXCLUDE):
                continue
            if year not in chosen or len(title) > len(chosen[year].get("title", "")):
                chosen[year] = {**row, "title": title}
        for year, row in sorted(chosen.items()):
            path = row["adjunctUrl"]
            url = path if path.startswith("http") else "https://static.cninfo.com.cn/" + path.lstrip("/")
            item = {"code": code, "name": stock.get("name"), "year": year,
                    "title": row["title"], "announcementId": row.get("announcementId"), "url": url}
            try:
                raw, final_url, ctype = download(url)
                item.update({"downloadBytes": len(raw), "contentType": ctype,
                             "isPdf": raw.startswith(b"%PDF-"), "finalUrl": final_url})
                if not item["isPdf"]:
                    raise RuntimeError("downloaded attachment is not a PDF")
                with fitz.open(stream=raw, filetype="pdf") as doc:
                    item["pageCount"] = doc.page_count
                    item["textChars"] = sum(len(p.get_text("text")) for p in doc)
                    item["fields"] = {key: extract_candidates(doc, key, terms)
                                      for key, terms in LABELS.items()}
                item["fieldHits"] = {key: len(hits) for key, hits in item["fields"].items()}
                item["numericHitCounts"] = {
                    key: sum(bool(hit["numbersAfterLabel"]) for hit in hits)
                    for key, hits in item["fields"].items()
                }
                item["status"] = "text_extracted" if item["textChars"] > 1000 else "empty_or_scanned_pdf"
            except Exception as exc:
                item["status"] = "error"
                item["error"] = f"{type(exc).__name__}: {exc}"[:400]
            result["documents"].append(item)
            result["documentCount"] += 1
            print(json.dumps({"code": code, "year": year, "status": item["status"],
                              "numericHitCounts": item.get("numericHitCounts"),
                              "error": item.get("error")}, ensure_ascii=False))
            time.sleep(0.2)

    result["coverage"] = {
        key: sum(bool(doc.get("numericHitCounts", {}).get(key)) for doc in result["documents"])
        for key in LABELS
    }
    result["warnings"] = [
        "Numeric candidates are retained with page/context; they are not automatically promoted to verified annual values.",
        "A table's first numeric token may be a prior-year comparator; verify year headers before use.",
        "ROIC is never substituted with ROE; absent ROIC remains unknown.",
        "Bank/financial-company cash flow and capital expenditure are not assumed comparable to industrial issuers.",
        "No values from parent-only statements are silently mixed with consolidated statements.",
    ]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({"output": str(OUT), "documents": result["documentCount"],
                      "numericCoverage": result["coverage"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
