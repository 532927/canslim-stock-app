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

import pymupdf as fitz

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
        "归属于母公司股东的扣除非经常性损益后的净利润",
        "归属于上市公司股东的扣除非经常性损益后的净利润",
        "扣除非经常性损益的归属于母公司股东的净利润",
        "扣除非经常性损益后归属于母公司所有者的净利润",
        "扣除非经常性损益后的归属于母公司所有者的净利润",
        "扣除非经常性损益后归属于上市公司股东的净利润",
        "扣除非经常性损益后归属于上市公司普通股股东的净利润",
        "扣除非经常性损益后归属于本行股东的净利润",
        "扣除非经常性损益后归属于本公司股东的净利润",
        "扣除非经常性损益后的净利润",
        "扣除非经常性损益的净利润",
        "扣除非经常损益后的净利润",
        "扣除非经常损益的净利润",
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
        "购置固定资产、无形资产和其他长期资产所支付的现金",
    ],
}
EXCLUDE = ("摘要", "英文", "English")
NUMBER = re.compile(r"(?<![A-Za-z0-9.,])\(?-?\d[\d,]*(?:\.\d+)?\)?%?")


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


def _coordinate_rows(page):
    """Group PyMuPDF words by baseline; retain x coordinates for column mapping."""
    words = page.get_text("words")
    # PyMuPDF returns word tuples; unsupported test doubles/pages are unmappable.
    if not isinstance(words, (list, tuple)):
        return []
    valid_words = [word for word in words
                   if isinstance(word, (list, tuple)) and len(word) >= 5
                   and isinstance(word[0], (int, float)) and isinstance(word[1], (int, float))]
    rows = []
    for word in sorted(valid_words, key=lambda item: (item[1], item[0])):
        x0, y0, x1, y1, token = word[:5]
        target = next((row for row in reversed(rows) if abs(row["y"] - y0) <= 3.0), None)
        if target is None:
            target = {"y": y0, "words": []}
            rows.append(target)
        target["words"].append({"x0": x0, "x1": x1, "text": str(token)})
    for row in rows:
        row["words"].sort(key=lambda item: item["x0"])
        row["text"] = "".join(item["text"] for item in row["words"])
    return rows


def _coordinate_year_mapping(page, term, report_year, occurrence_index=0):
    """Map the requested occurrence of a financial label to its aligned year column."""
    try:
        rows = _coordinate_rows(page)
    except (AttributeError, TypeError, ValueError):
        return None, [], "", "unmapped_coordinate_data_unavailable"

    if not rows:
        return None, [], "", "unmapped_coordinate_data_unavailable"

    year_re = re.compile(r"20\d{2}")
    needle = re.sub(r"\s+", "", term)
    matching_rows = []
    for index, row in enumerate(rows):
        compact = re.sub(r"\s+", "", row["text"])
        if needle in compact:
            matching_rows.append((index, row))
    if occurrence_index < 0 or occurrence_index >= len(matching_rows):
        return None, [], "", "unmapped_coordinate_occurrence_not_found"

    index, row = matching_rows[occurrence_index]
    compact = re.sub(r"\s+", "", row["text"])
    pos = compact.find(needle)
    consumed, label_right = 0, None
    for word in row["words"]:
        consumed += len(word["text"])
        if consumed >= pos + len(needle):
            label_right = word["x1"]
            break
    if label_right is None:
        return None, [], row["text"], "unmapped_label_coordinates"

    # Annual reports frequently wrap long labels onto one baseline and put
    # their numeric values on the next baseline. Keep a narrow local window;
    # do not scan arbitrarily far into the next table.
    all_financial_terms = [
        term for field_terms in LABELS.values() for term in field_terms
    ]
    local_rows = [row]
    for value_row in rows[index + 1:min(len(rows), index + 5)]:
        value_left_text = "".join(
            word["text"] for word in value_row["words"]
            if word["x0"] < label_right
        )
        compact_left = re.sub(r"\s+", "", value_left_text)
        # Stop before the next financial line item so a wrapped label cannot
        # accidentally borrow the following metric's numeric values.
        if any(re.sub(r"\s+", "", term) in compact_left
               for term in all_financial_terms):
            break
        local_rows.append(value_row)
    local_value_words = [
        word
        for value_row in local_rows
        for word in value_row["words"]
        if word["x0"] >= label_right - 1 and NUMBER.fullmatch(word["text"])
    ]

    headers = []
    for header in rows[max(0, index - 14):index]:
        matches = [
            (int(match.group()), word)
            for word in header["words"]
            for match in year_re.finditer(word["text"])
        ]
        years = [year for year, _ in matches]
        # First prefer explicit calendar-year columns when they are unique.
        if (len(matches) >= 2 and len(set(years)) == len(years)
                and years.count(report_year) == 1):
            headers.append((header["y"], "calendar_year", matches))
            continue

        # Cash-flow and balance-sheet statements commonly label columns as
        # 本期金额/上期金额 rather than printing calendar years. In an annual
        # report, 本期 maps to the report year and 上期 to the prior year.
        period_columns = []
        for word in header["words"]:
            token = word["text"].replace(" ", "")
            if re.search(r"本期(?:金额|数|发生额)?", token):
                period_columns.append((report_year, word))
            elif re.search(r"上期(?:金额|数|发生额)?", token):
                period_columns.append((report_year - 1, word))
        period_years = [year for year, _ in period_columns]
        if (len(period_columns) >= 2 and len(set(period_years)) == len(period_years)
                and report_year in period_years):
            headers.append((header["y"], "current_prior_period", period_columns))
    if not headers:
        return None, [], row["text"], "unmapped_no_matching_year_header"

    _, header_kind, matches = headers[-1]
    year_columns = [
        (year, (word["x0"] + word["x1"]) / 2)
        for year, word in matches
    ]
    selected = next((x for year, x in year_columns if year == report_year), None)
    if selected is None:
        return None, [year for year, _ in year_columns], row["text"], "unmapped_requested_year_missing"

    if not local_value_words:
        return None, [year for year, _ in year_columns], row["text"], "unmapped_no_values_on_label_row"
    nearest = min(
        local_value_words,
        key=lambda word: abs((word["x0"] + word["x1"]) / 2 - selected)
    )
    tolerance = max(
        18.0,
        (page.rect.width if hasattr(page, "rect") else 600) * 0.045
    )
    if abs((nearest["x0"] + nearest["x1"]) / 2 - selected) > tolerance:
        return None, [year for year, _ in year_columns], row["text"], "unmapped_no_coordinate_aligned_year"

    parsed = parse_number(nearest["text"])
    if not parsed:
        return None, [year for year, _ in year_columns], row["text"], "unmapped_invalid_numeric_value"
    return parsed, [year for year, _ in year_columns], row["text"], "coordinate_column_candidate"


def infer_unit(lines, line_index, field):
    """Use an explicit unit marker close to the current table; otherwise unknown."""
    window = lines[max(0, line_index - 15):line_index + 1]
    markers = [
        (r"(?:单位|货币单位)\s*[:：]?\s*(?:人民币)?亿元|（亿元）", "亿元"),
        (r"(?:单位|货币单位)\s*[:：]?\s*(?:人民币)?百万元|（百万元）", "百万元"),
        (r"(?:单位|货币单位)\s*[:：]?\s*(?:人民币)?万元|（万元）", "万元"),
        (r"(?:单位|货币单位)\s*[:：]?\s*(?:人民币)?元|（元）", "元"),
    ]
    for line in reversed(window):
        for pattern, unit in markers:
            if re.search(pattern, line):
                return unit, line[:160]
    if field == "roe":
        for line in reversed(window[-5:]):
            if re.search(r"（%）|（%|收益率.*%", line):
                return "percent", line[:160]
    return "unknown", ""



def classify_statement_scope(page_text):
    """Classify statement scope conservatively; unknown is never promoted."""
    compact = re.sub(r"\s+", "", page_text)
    parent_markers = (
        "母公司资产负债表", "母公司利润表", "母公司现金流量表",
        "母公司所有者权益变动表", "公司资产负债表", "公司利润表",
        "公司现金流量表",
    )
    consolidated_markers = (
        "合并资产负债表", "合并利润表", "合并现金流量表",
        "合并所有者权益变动表",
    )
    has_parent = any(x in compact for x in parent_markers)
    has_consolidated = any(x in compact for x in consolidated_markers)
    if has_parent and not has_consolidated:
        return "parent_only"
    if has_consolidated and not has_parent:
        return "consolidated"
    if has_parent and has_consolidated:
        return "mixed_or_ambiguous"
    return "unknown"



def production_eligibility(mapped, statement_scope):
    """Only mapped values explicitly sourced from consolidated statements qualify."""
    eligible = bool(mapped and statement_scope == "consolidated")
    return eligible, (
        "consolidated_statement_and_year_mapped"
        if eligible else "requires_consolidated_scope_and_year_mapping"
    )


def validate_coordinate_candidate(mapped, row_text, field=None):
    """Reject values unsupported by the label window or implausible for the metric."""
    if mapped is None:
        return None, "unmapped"
    tokens = [parse_number(token) for token in NUMBER.findall(row_text)]
    raw_values = {item["raw"] for item in tokens if item}
    if mapped.get("raw") not in raw_values:
        return None, "unmapped_coordinate_value_not_in_label_window"
    value = mapped.get("value")
    if field == "roe":
        # A calendar year accidentally aligned to a percentage column is never ROE.
        if value is not None and float(value).is_integer() and 1900 <= value <= 2100:
            return None, "unmapped_roe_matches_calendar_year"
        if value is None or value < -100 or value > 100:
            return None, "unmapped_implausible_roe_value"
    return mapped, "coordinate_column_candidate"


def extract_candidates(doc, field, terms, report_year, max_hits=30):
    """Extract label evidence; year mapping requires coordinate-aligned columns."""
    hits, seen = [], set()
    all_terms = [term for values in LABELS.values() for term in values]
    all_patterns = [(term, label_pattern(term)) for term in all_terms]
    for page_index, page in enumerate(doc):
        lines = [normalize(x) for x in page.get_text("text").splitlines()]
        lines = [x for x in lines if x]
        for line_index, line in enumerate(lines):
            for term in terms:
                pattern = label_pattern(term)
                match = pattern.search(line)
                if not match:
                    continue
                row_parts = [line[match.end():].strip()]
                for nxt in lines[line_index + 1:line_index + 4]:
                    if any(p.search(nxt) for other, p in all_patterns if other != term):
                        break
                    if re.search(r"^(?:[一二三四五六七八九十]+[、.]|[（(][一二三四五六七八九十0-9]+[）)])", nxt):
                        break
                    row_parts.append(nxt)
                row_text = " ".join(x for x in row_parts if x)
                tokens = NUMBER.findall(row_text)[:12]
                numbers = [v for token in tokens if (v := parse_number(token))]
                occurrence_index = sum(
                    1 for prior in lines[:line_index]
                    if label_pattern(term).search(prior)
                )
                mapped, header_years, header_line, mapping_status = _coordinate_year_mapping(
                    page, term, int(report_year), occurrence_index)
                # Coordinate selection must agree with text extracted from this
                # same label row/window; otherwise x-alignment may have borrowed
                # a neighboring table's value or a percentage/change column.
                if mapped is not None:
                    mapped, validation_status = validate_coordinate_candidate(mapped, row_text, field)
                    if mapped is None:
                        mapping_status = validation_status
                context = " | ".join(lines[max(0, line_index - 4):min(len(lines), line_index + 4)])
                scope = classify_statement_scope(page.get_text("text"))
                unit, unit_evidence = infer_unit(lines, line_index, field)
                key = (page_index + 1, term, line_index)
                if key in seen:
                    continue
                seen.add(key)
                hits.append({
                    "term": term, "page": page_index + 1, "lineIndex": line_index,
                    "matchedText": match.group(0), "rowText": row_text[:1200],
                    "numbersAfterLabel": numbers, "unitHint": unit,
                    "unitEvidence": unit_evidence,
                    "headerYears": header_years, "headerLine": header_line,
                    "yearMappedCandidate": mapped, "mappingStatus": mapping_status,
                    "context": context[:1800], "statementScope": scope,
                    # A numeric match is only a candidate. Production use requires
                    # explicit consolidated-statement evidence on the same page.
                    "productionEligible": production_eligibility(mapped, scope)[0],
                    "productionEligibilityReason": production_eligibility(mapped, scope)[1],
                    "candidateStatus": "coordinate_year_candidate" if mapped else (
                        "numeric_candidates_found" if numbers else "label_only"),
                })
                if len(hits) >= max_hits:
                    return hits
    return hits

def main():
    source = json.loads(SOURCE.read_text(encoding="utf-8"))
    result = {
        "schemaVersion": 5,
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
                    item["fields"] = {key: extract_candidates(doc, key, terms, int(year))
                                      for key, terms in LABELS.items()}
                item["fieldHits"] = {key: len(hits) for key, hits in item["fields"].items()}
                item["numericHitCounts"] = {
                    key: sum(bool(hit["numbersAfterLabel"]) for hit in hits)
                    for key, hits in item["fields"].items()
                }
                item["yearMappedCounts"] = {
                    key: sum(hit.get("yearMappedCandidate") is not None for hit in hits)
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
                              "yearMappedCounts": item.get("yearMappedCounts"),
                              "error": item.get("error")}, ensure_ascii=False))
            time.sleep(0.2)

    result["coverage"] = {
        key: {
            "numericCandidateDocuments": sum(bool(doc.get("numericHitCounts", {}).get(key)) for doc in result["documents"]),
            "yearMappedCandidateDocuments": sum(bool(doc.get("yearMappedCounts", {}).get(key)) for doc in result["documents"]),
            "yearMappedCandidateHits": sum(doc.get("yearMappedCounts", {}).get(key, 0) for doc in result["documents"]),
        }
        for key in LABELS
    }
    result["warnings"] = [
        "Row-local numeric candidates are mapped only when a nearby multi-year header contains the requested report year; mapped values remain candidates until independently reconciled.",
        "Year mapping assumes the PDF text extraction preserves the table column order; layout/column validation is still required.",
        "Header rows with repeated year tokens are rejected as ambiguous rather than mapped by nearest x coordinate.",
        "A table's first numeric token may be a prior-year comparator; verify year headers before use.",
        "ROIC is never substituted with ROE; absent ROIC remains unknown.",
        "Bank/financial-company cash flow and capital expenditure are not assumed comparable to industrial issuers.",
        "Statement scope is classified per PDF page; parent-only, mixed, and unknown scopes are not production-eligible.",
        "No values from parent-only statements are silently mixed with consolidated statements.",
    ]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({"output": str(OUT), "documents": result["documentCount"],
                      "coverage": result["coverage"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
