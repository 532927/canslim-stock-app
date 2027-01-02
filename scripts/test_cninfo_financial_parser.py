import unittest

from scripts.probe_cninfo_financial_fields import extract_candidates, parse_number


class FakePage:
    def __init__(self, text):
        self.text = text

    def get_text(self, mode):
        return self.text


class ParserTests(unittest.TestCase):
    def test_parentheses_are_negative(self):
        self.assertEqual(parse_number("(1,234.50)")["value"], -1234.5)

    def test_maps_current_year_column(self):
        doc = [FakePage("主要会计数据和财务指标\n2025年 2024年 2023年\n归属于母公司股东的净利润\n100 90 80")]
        hits = extract_candidates(doc, "parent_netprofit", ["归属于母公司股东的净利润"], 2025)
        self.assertEqual(hits[0]["yearMappedCandidate"]["value"], 100)

    def test_maps_comparison_year_column(self):
        doc = [FakePage("主要会计数据和财务指标\n2025年 2024年 2023年\n归属于母公司股东的净利润\n100 90 80")]
        hits = extract_candidates(doc, "parent_netprofit", ["归属于母公司股东的净利润"], 2024)
        self.assertEqual(hits[0]["yearMappedCandidate"]["value"], 90)

    def test_no_year_header_means_unmapped(self):
        doc = [FakePage("归属于母公司股东的净利润\n100 90 80")]
        hits = extract_candidates(doc, "parent_netprofit", ["归属于母公司股东的净利润"], 2025)
        self.assertIsNone(hits[0]["yearMappedCandidate"])
        self.assertEqual(hits[0]["mappingStatus"], "unmapped_no_matching_year_header")


if __name__ == "__main__":
    unittest.main()
