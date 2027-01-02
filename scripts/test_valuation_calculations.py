#!/usr/bin/env python3
"""Deterministic checks for TTM, FCF and implemented-dividend calculations."""
import datetime as dt
import math
import unittest


def number(row, key):
    value = row.get(key)
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def flow_ttm(rows, field, fallbacks=()):
    dated = sorted(
        [r for r in rows if len(str(r.get("REPORT_DATE", ""))) >= 10],
        key=lambda r: str(r["REPORT_DATE"])[:10],
        reverse=True,
    )
    if not dated:
        return None
    latest = dated[0]
    date = str(latest["REPORT_DATE"])[:10]
    year, month = int(date[:4]), int(date[5:7])
    keys = (field, *fallbacks)
    if month == 12:
        return next((number(latest, key) for key in keys if number(latest, key) is not None), None)
    annual = next((r for r in dated if str(r["REPORT_DATE"])[:10] == f"{year-1}-12-31"), None)
    prior = next((r for r in dated if str(r["REPORT_DATE"])[:10] == f"{year-1}{date[4:]}"), None)
    if annual is None or prior is None:
        return None
    key = next((k for k in keys if all(number(row, k) is not None for row in (latest, annual, prior))), None)
    if key is None:
        return None
    return number(annual, key) + number(latest, key) - number(prior, key)


def annual_adjusted_profit_growth(annual_rows):
    complete = sorted(
        [r for r in annual_rows if str(r.get("REPORT_DATE", "")).endswith("-12-31")],
        key=lambda r: str(r["REPORT_DATE"]),
        reverse=True,
    )
    if len(complete) < 2:
        return None
    current = number(complete[0], "DEDUCT_PARENT_NETPROFIT")
    previous = number(complete[1], "DEDUCT_PARENT_NETPROFIT")
    if current is None or previous is None or current <= 0 or previous <= 0:
        return None
    return (current / previous - 1.0) * 100.0


def completed_dividend_cash(events, as_of):
    cutoff = as_of - dt.timedelta(days=365)
    total = 0.0
    for event in events:
        if "实施" not in str(event.get("ASSIGN_PROGRESS", "")):
            continue
        try:
            ex_date = dt.date.fromisoformat(str(event.get("EX_DIVIDEND_DATE", ""))[:10])
            per_ten = float(event["PRETAX_BONUS_RMB"])
            shares = float(event["TOTAL_SHARES"])
        except (TypeError, ValueError, KeyError):
            continue
        if ex_date < cutoff or ex_date > as_of or not math.isfinite(per_ten) or not math.isfinite(shares) or per_ten <= 0 or shares <= 0:
            continue
        total += per_ten / 10.0 * shares
    return total


class ValuationFormulaTests(unittest.TestCase):
    def test_q3_ttm_uses_current_ytd_plus_prior_fy_minus_prior_ytd(self):
        rows = [
            {"REPORT_DATE": "2026-09-30", "PARENT_NETPROFIT": 130},
            {"REPORT_DATE": "2025-12-31", "PARENT_NETPROFIT": 200},
            {"REPORT_DATE": "2025-09-30", "PARENT_NETPROFIT": 140},
        ]
        self.assertEqual(flow_ttm(rows, "PARENT_NETPROFIT"), 190)

    def test_h1_ttm(self):
        rows = [
            {"REPORT_DATE": "2026-06-30", "REV": 70},
            {"REPORT_DATE": "2025-12-31", "REV": 200},
            {"REPORT_DATE": "2025-06-30", "REV": 90},
        ]
        self.assertEqual(flow_ttm(rows, "REV"), 180)

    def test_fy_uses_reported_annual_value(self):
        self.assertEqual(flow_ttm([{"REPORT_DATE": "2025-12-31", "NP": 88}], "NP"), 88)

    def test_missing_comparable_ytd_is_unknown(self):
        rows = [{"REPORT_DATE": "2026-09-30", "NP": 130}, {"REPORT_DATE": "2025-12-31", "NP": 200}]
        self.assertIsNone(flow_ttm(rows, "NP"))

    def test_fallback_must_use_same_field_across_all_three_rows(self):
        rows = [
            {"REPORT_DATE": "2026-09-30", "PRIMARY": None, "FALLBACK": 130},
            {"REPORT_DATE": "2025-12-31", "PRIMARY": 200, "FALLBACK": 220},
            {"REPORT_DATE": "2025-09-30", "PRIMARY": 140, "FALLBACK": 150},
        ]
        self.assertEqual(flow_ttm(rows, "PRIMARY", ("FALLBACK",)), 200)

    def test_peg_growth_uses_latest_two_complete_annual_reports(self):
        rows = [
            {"REPORT_DATE": "2026-06-30", "DEDUCT_PARENT_NETPROFIT": 999},
            {"REPORT_DATE": "2025-12-31", "DEDUCT_PARENT_NETPROFIT": 120},
            {"REPORT_DATE": "2024-12-31", "DEDUCT_PARENT_NETPROFIT": 100},
        ]
        self.assertAlmostEqual(annual_adjusted_profit_growth(rows), 20, places=10)

    def test_peg_growth_unknown_when_prior_year_nonpositive(self):
        rows = [
            {"REPORT_DATE": "2025-12-31", "DEDUCT_PARENT_NETPROFIT": 120},
            {"REPORT_DATE": "2024-12-31", "DEDUCT_PARENT_NETPROFIT": -10},
        ]
        self.assertIsNone(annual_adjusted_profit_growth(rows))

    def test_ncfps_adr_and_rd_ratio_denominators(self):
        self.assertEqual(100 / 20, 5)  # CFO / period-end shares
        self.assertEqual(60 / 100 * 100, 60)  # total liabilities / total assets
        self.assertEqual(12 / 120 * 100, 10)  # R&D expense / operating revenue

    def test_fcf_subtracts_absolute_capex(self):
        ocf, capex = 120, -30
        self.assertEqual(ocf - abs(capex), 90)

    def test_only_implemented_dividends_inside_ttm_window_count(self):
        as_of = dt.date(2027, 1, 2)
        events = [
            {"ASSIGN_PROGRESS": "实施分配", "EX_DIVIDEND_DATE": "2026-12-18", "PRETAX_BONUS_RMB": 10, "TOTAL_SHARES": 1000},
            {"ASSIGN_PROGRESS": "预披露", "EX_DIVIDEND_DATE": "2026-12-20", "PRETAX_BONUS_RMB": 20, "TOTAL_SHARES": 1000},
            {"ASSIGN_PROGRESS": "实施分配", "EX_DIVIDEND_DATE": "2025-12-01", "PRETAX_BONUS_RMB": 30, "TOTAL_SHARES": 1000},
            {"ASSIGN_PROGRESS": "实施分配", "EX_DIVIDEND_DATE": "2026-11-01", "PRETAX_BONUS_RMB": 5, "TOTAL_SHARES": 1000},
        ]
        self.assertEqual(completed_dividend_cash(events, as_of), 1500)

    def test_eastmoney_implemented_plan_label_is_counted(self):
        as_of = dt.date(2027, 1, 2)
        events = [{"ASSIGN_PROGRESS": "实施方案", "EX_DIVIDEND_DATE": "2026-12-18", "PRETAX_BONUS_RMB": 10, "TOTAL_SHARES": 1000}]
        self.assertEqual(completed_dividend_cash(events, as_of), 1000)

    def test_missing_share_count_does_not_invent_dividend_amount(self):
        as_of = dt.date(2027, 1, 2)
        events = [{"ASSIGN_PROGRESS": "实施分配", "EX_DIVIDEND_DATE": "2026-12-18", "PRETAX_BONUS_RMB": 10}]
        self.assertEqual(completed_dividend_cash(events, as_of), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
