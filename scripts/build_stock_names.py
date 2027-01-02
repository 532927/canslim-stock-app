#!/usr/bin/env python3
"""Build a verified stock-code/name map from Tencent quote snapshots.

Names are retained only when the returned symbol and six-digit code match the
requested security. Missing responses remain absent rather than guessed.
"""
import json
import re
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "data" / "financial_annual_quality.json"
OUTPUT = ROOT / "data" / "stock_names.json"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131 Safari/537.36",
    "Referer": "https://finance.qq.com/",
}
BATCH_SIZE = 80


def symbol_for(code):
    code = str(code)
    suffix = code.rsplit(".", 1)[-1]
    prefix = {"SH": "sh", "SZ": "sz", "BJ": "bj"}.get(suffix)
    digits = code.split(".", 1)[0]
    if not prefix or not re.fullmatch(r"\d{6}", digits):
        return None
    return prefix + digits


def fetch_batch(codes):
    symbols = [symbol_for(code) for code in codes]
    symbols = [x for x in symbols if x]
    if not symbols:
        return {}
    url = "https://qt.gtimg.cn/q=" + ",".join(symbols)
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=25) as response:
        raw = response.read().decode("gbk", errors="replace")
    out = {}
    for symbol, payload in re.findall(r'v_((?:sh|sz|bj)\d{6})="([^"]*)"', raw):
        fields = payload.split("~")
        if len(fields) < 3:
            continue
        name, digits = fields[1].strip(), fields[2].strip()
        if name and digits == symbol[2:] and symbol in symbols:
            out[digits + "." + {"sh": "SH", "sz": "SZ", "bj": "BJ"}[symbol[:2]]] = name
    return out


def main():
    source = json.loads(SOURCE.read_text(encoding="utf-8"))
    universe = sorted((source.get("stocks") or {}).keys())
    names = {}
    failures = []
    for start in range(0, len(universe), BATCH_SIZE):
        batch = universe[start:start + BATCH_SIZE]
        try:
            names.update(fetch_batch(batch))
        except Exception as exc:
            failures.append({"start": start, "count": len(batch),
                             "error": f"{type(exc).__name__}: {exc}"[:240]})
        if (start // BATCH_SIZE) % 5 == 4:
            print(f"Progress {min(start + BATCH_SIZE, len(universe))}/{len(universe)}; names={len(names)}")
        time.sleep(0.15)
    payload = {
        "schemaVersion": 1,
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "source": "Tencent qt.gtimg.cn quote response; exact code match required",
        "universeCount": len(universe),
        "matchedCount": len(names),
        "coveragePct": round(len(names) / len(universe) * 100, 2) if universe else 0,
        "names": names,
        "failedBatches": failures,
    }
    OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({k: v for k, v in payload.items() if k != "names"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
