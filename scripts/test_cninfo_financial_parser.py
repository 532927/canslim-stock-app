import unittest

from scripts.probe_cninfo_financial_fields import extract_candidates, parse_number


class FakePage:
    def __init__(self, text, words=None):
        self.text = text
        self.words = words or []

    def get_text(self, mode):
        if mode == "words":
            return self.words
        return self.text


class ParserTests(unittest.TestCase):
    def test_statement_scope_is_conservative(self):
        from scripts.probe_cninfo_financial_fields import classify_statement_scope
        self.assertEqual(classify_statement_scope("合并现金流量表\n经营活动产生的现金流量净额"), "consolidated")
        self.assertEqual(classify_statement_scope("母公司现金流量表\n经营活动产生的现金流量净额"), "parent_only")
        self.assertEqual(classify_statement_scope("合并现金流量表\n母公司现金流量表"), "mixed_or_ambiguous")
        self.assertEqual(classify_statement_scope("经营活动产生的现金流量净额"), "unknown")

    def test_production_eligibility_requires_mapped_consolidated_scope(self):
        from scripts.probe_cninfo_financial_fields import production_eligibility
        self.assertEqual(
            production_eligibility({"value": 100, "raw": "100"}, "consolidated"),
            (True, "consolidated_statement_and_year_mapped"),
        )
        self.assertFalse(production_eligibility({"value": 100}, "parent_only")[0])
        self.assertFalse(production_eligibility({"value": 100}, "unknown")[0])
        self.assertFalse(production_eligibility(None, "consolidated")[0])

    def test_coordinate_candidate_must_exist_in_label_window(self):
        from scripts.probe_cninfo_financial_fields import validate_coordinate_candidate
        wrong = {"value": 49.37, "raw": "49.37"}
        mapped, status = validate_coordinate_candidate(wrong, "360,403 485,905 476,776")
        self.assertIsNone(mapped)
        self.assertEqual(status, "unmapped_coordinate_value_not_in_label_window")
        right = {"value": 360403, "raw": "360,403"}
        mapped, status = validate_coordinate_candidate(right, "360,403 485,905 476,776")
        self.assertEqual(mapped["value"], 360403)
        self.assertEqual(status, "coordinate_column_candidate")

    def test_roe_rejects_calendar_year_and_implausible_values(self):
        from scripts.probe_cninfo_financial_fields import validate_coordinate_candidate
        mapped, status = validate_coordinate_candidate(
            {"value": 2025.0, "raw": "2025"}, "2025 18.5 16.2", "roe"
        )
        self.assertIsNone(mapped)
        self.assertEqual(status, "unmapped_roe_matches_calendar_year")
        mapped, status = validate_coordinate_candidate(
            {"value": 145.0, "raw": "145"}, "145 18.5", "roe"
        )
        self.assertIsNone(mapped)
        self.assertEqual(status, "unmapped_implausible_roe_value")
        mapped, status = validate_coordinate_candidate(
            {"value": 18.5, "raw": "18.5"}, "18.5 16.2", "roe"
        )
        self.assertEqual(mapped["value"], 18.5)
        self.assertEqual(status, "coordinate_column_candidate")

    def test_unit_requires_explicit_nearby_table_marker(self):
        from scripts.probe_cninfo_financial_fields import infer_unit
        lines = ["财务报表", "单位：人民币元", "归属于母公司股东的净利润"]
        self.assertEqual(infer_unit(lines, 2, "parent_netprofit")[0], "元")
        self.assertEqual(infer_unit(["利润表", "净利润 123"], 1, "parent_netprofit")[0], "unknown")

    def test_unit_marker_outside_local_window_is_not_used(self):
        from scripts.probe_cninfo_financial_fields import infer_unit
        lines = ["单位：万元"] + ["无关内容"] * 16 + ["净利润 123"]
        self.assertEqual(infer_unit(lines, 17, "parent_netprofit")[0], "unknown")

    def test_parentheses_are_negative(self):
        self.assertEqual(parse_number("(1,234.50)")["value"], -1234.5)

    def test_adjusted_parent_profit_label_variants_are_recognized(self):
        from scripts.probe_cninfo_financial_fields import LABELS
        variants = [
            "归属于母公司股东的扣除非经常性损益后的净利润",
            "归属于上市公司股东的扣除非经常性损益后的净利润",
            "扣除非经常性损益的归属于母公司股东的净利润",
            "扣除非经常性损益后归属于上市公司普通股股东的净利润",
            "扣除非经常性损益的净利润",
            "扣除非经常损益后的净利润",
        ]
        for label in variants:
            with self.subTest(label=label):
                self.assertIn(label, LABELS["deduct_parent_netprofit"])
                hits = extract_candidates(
                    [FakePage(label + " 123.45")],
                    "deduct_parent_netprofit", [label], 2025
                )
                self.assertEqual(len(hits), 1)
                self.assertEqual(hits[0]["numbersAfterLabel"][0]["value"], 123.45)
                self.assertIsNone(hits[0]["yearMappedCandidate"])

    def test_common_adjusted_profit_label_variants_are_recognized(self):
        from scripts.probe_cninfo_financial_fields import LABELS
        variants = ["扣除非经常性损益的净利润", "扣除非经常损益后的净利润"]
        for label in variants:
            with self.subTest(label=label):
                self.assertIn(label, LABELS["deduct_parent_netprofit"])
                hits = extract_candidates(
                    [FakePage(label + " 123.45")],
                    "deduct_parent_netprofit", [label], 2025
                )
                self.assertEqual(len(hits), 1)
                self.assertEqual(hits[0]["numbersAfterLabel"][0]["value"], 123.45)

    def test_coordinate_maps_current_year_column(self):
        words = [
            (100, 10, 130, 20, "2025年", 0, 0, 0),
            (200, 10, 230, 20, "2024年", 0, 0, 0),
            (300, 10, 330, 20, "2023年", 0, 0, 0),
            (20, 30, 160, 40, "归属于母公司股东的净利润", 0, 0, 0),
            (100, 30, 130, 40, "100", 0, 0, 0),
            (200, 30, 230, 40, "90", 0, 0, 0),
            (300, 30, 330, 40, "80", 0, 0, 0),
        ]
        # Put the value row on a separate baseline; label is left of numeric columns.
        words[3] = (20, 30, 90, 40, "归属于母公司股东的净利润", 0, 0, 0)
        words[4] = (100, 30, 130, 40, "100", 0, 0, 0)
        page = FakePage("归属于母公司股东的净利润\\n100 90 80", words)
        mapped, years, _, status = __import__("scripts.probe_cninfo_financial_fields", fromlist=["_coordinate_year_mapping"])._coordinate_year_mapping(page, "归属于母公司股东的净利润", 2025)
        self.assertEqual(mapped["value"], 100)
        self.assertEqual(status, "coordinate_column_candidate")

    def test_maps_matching_occurrence_not_first_duplicate_label(self):
        words = [
            (100, 10, 130, 20, "2025年", 0, 0, 0), (200, 10, 230, 20, "2024年", 0, 0, 0),
            (20, 30, 90, 40, "归属于母公司股东的净利润", 0, 0, 0),
            (400, 30, 430, 40, "999", 0, 0, 0),
            (20, 50, 90, 60, "归属于母公司股东的净利润", 0, 0, 0),
            (100, 50, 130, 60, "100", 0, 0, 0), (200, 50, 230, 60, "90", 0, 0, 0),
        ]
        page = FakePage("duplicate labels", words)
        mapper = __import__("scripts.probe_cninfo_financial_fields", fromlist=["_coordinate_year_mapping"])._coordinate_year_mapping
        mapped, _, _, status = mapper(page, "归属于母公司股东的净利润", 2025, 1)
        self.assertEqual(mapped["value"], 100)
        self.assertEqual(status, "coordinate_column_candidate")

    def test_year_header_and_values_on_different_rows(self):
        words = [
            (100, 10, 130, 20, "2025年", 0, 0, 0), (200, 10, 230, 20, "2024年", 0, 0, 0),
            (20, 30, 90, 40, "归属于母公司股东的净利润", 0, 0, 0),
            (100, 48, 130, 58, "100", 0, 0, 0), (200, 48, 230, 58, "90", 0, 0, 0),
        ]
        page = FakePage("归属于母公司股东的净利润\\n100 90", words)
        mapped, _, _, _ = __import__("scripts.probe_cninfo_financial_fields", fromlist=["_coordinate_year_mapping"])._coordinate_year_mapping(page, "归属于母公司股东的净利润", 2024)
        self.assertEqual(mapped["value"], 90)

    def test_does_not_borrow_values_from_next_financial_line(self):
        words = [
            (100, 10, 150, 20, "本期金额", 0, 0, 0),
            (200, 10, 250, 20, "上期金额", 0, 0, 0),
            (20, 30, 90, 40, "归属于母公司股东的净利润", 0, 0, 0),
            (20, 48, 90, 58, "经营活动产生的现金流量净额", 0, 0, 0),
            (100, 48, 140, 58, "12345", 0, 0, 0),
            (200, 48, 240, 58, "10000", 0, 0, 0),
        ]
        page = FakePage("two financial rows", words)
        mapper = __import__("scripts.probe_cninfo_financial_fields", fromlist=["_coordinate_year_mapping"])._coordinate_year_mapping
        mapped, _, _, status = mapper(
            page, "归属于母公司股东的净利润", 2025
        )
        self.assertIsNone(mapped)
        self.assertEqual(status, "unmapped_no_values_on_label_row")

    def test_maps_current_and_prior_period_statement_columns(self):
        words = [
            (100, 10, 150, 20, "本期金额", 0, 0, 0),
            (200, 10, 250, 20, "上期金额", 0, 0, 0),
            (20, 30, 90, 40, "经营活动产生的现金流量净额", 0, 0, 0),
            (100, 48, 140, 58, "12345", 0, 0, 0),
            (200, 48, 240, 58, "10000", 0, 0, 0),
        ]
        page = FakePage("statement current prior columns", words)
        mapper = __import__("scripts.probe_cninfo_financial_fields", fromlist=["_coordinate_year_mapping"])._coordinate_year_mapping
        mapped, years, _, status = mapper(
            page, "经营活动产生的现金流量净额", 2025
        )
        self.assertEqual(mapped["value"], 12345)
        self.assertEqual(years, [2025, 2024])
        self.assertEqual(status, "coordinate_column_candidate")

    def test_rejects_repeated_year_header_tokens_as_ambiguous(self):
        words = [
            (100, 10, 130, 20, "2023年", 0, 0, 0),
            (200, 10, 230, 20, "2023年", 0, 0, 0),
            (300, 10, 330, 20, "2023年", 0, 0, 0),
            (400, 10, 430, 20, "2023年", 0, 0, 0),
            (20, 30, 90, 40, "归属于母公司股东的净利润", 0, 0, 0),
            (100, 30, 130, 40, "100", 0, 0, 0),
            (200, 30, 230, 40, "90", 0, 0, 0),
        ]
        page = FakePage("repeated year columns", words)
        mapper = __import__("scripts.probe_cninfo_financial_fields", fromlist=["_coordinate_year_mapping"])._coordinate_year_mapping
        mapped, _, _, status = mapper(page, "归属于母公司股东的净利润", 2023)
        self.assertIsNone(mapped)
        self.assertEqual(status, "unmapped_no_matching_year_header")

    def test_no_coordinate_alignment_means_unknown(self):
        words = [(100, 10, 130, 20, "2025年", 0, 0, 0), (200, 10, 230, 20, "2024年", 0, 0, 0),
                 (20, 30, 90, 40, "归属于母公司股东的净利润", 0, 0, 0),
                 (400, 30, 430, 40, "100", 0, 0, 0)]
        page = FakePage("归属于母公司股东的净利润\\n100", words)
        mapped, _, _, status = __import__("scripts.probe_cninfo_financial_fields", fromlist=["_coordinate_year_mapping"])._coordinate_year_mapping(page, "归属于母公司股东的净利润", 2025)
        self.assertIsNone(mapped)
        self.assertEqual(status, "unmapped_no_coordinate_aligned_year")

    def test_no_year_header_means_unmapped(self):
        doc = [FakePage("归属于母公司股东的净利润\n100 90 80")]
        hits = extract_candidates(doc, "parent_netprofit", ["归属于母公司股东的净利润"], 2025)
        self.assertIsNone(hits[0]["yearMappedCandidate"])
        self.assertEqual(hits[0]["mappingStatus"], "unmapped_coordinate_data_unavailable")


if __name__ == "__main__":
    unittest.main()
