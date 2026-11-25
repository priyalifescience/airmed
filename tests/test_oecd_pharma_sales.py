"""Offline test for the OECD pharmaceutical sales parser (fixture: real SDMX CSV reply, trimmed)."""

import unittest
from pathlib import Path

from airmed.collectors import oecd_pharma_sales as m
from airmed.privacy import check_fields

FIXTURE = Path(__file__).parent / "fixtures" / "oecd_pharma_sales.csv"


class TestOecdPharmaSales(unittest.TestCase):
    def setUp(self):
        self.raw = FIXTURE.read_bytes()
        self.rows = m.parse(self.raw)

    def test_shape(self):
        check_fields(m.FIELDS)
        # 18 lines: 1 series line without an observation, 4 third-party observations, 13 kept
        self.assertEqual(len(self.rows), 13)
        for r in self.rows:
            self.assertEqual(list(r), m.FIELDS)

    def test_values(self):
        irl = {(r["atc_code"], r["unit_code"], r["year"]): r for r in self.rows if r["country_code"] == "IRL"}
        self.assertEqual(irl[("_T", "USD_PPP_PS", "2024")]["value"], 829.1)
        self.assertEqual(irl[("_T", "XDC", "2024")]["value"], 3314.5)
        self.assertEqual(irl[("_T", "XDC", "2024")]["unit_multiplier"], "Millions")
        self.assertEqual(irl[("A10", "PT_SL_VAL", "2024")]["value"], 6.1)
        self.assertEqual(irl[("A10", "PT_SL_VAL", "2024")]["atc_group"], "Drugs used in diabetes")
        self.assertEqual(irl[("_T", "XDC", "2024")]["flags"], "D")

    def test_third_party_series_dropped(self):
        years = lambda c: [r["year"] for r in self.rows if r["country_code"] == c]
        self.assertEqual(years("GBR"), ["2008"])          # IQVIA / IMS Health from 2009
        self.assertEqual(years("FRA"), ["2008", "2009"])  # GERS from 2010
        self.assertEqual(years("CAN"), ["2024"])          # IQVIA 2012-2023, CIHI/PMPRB estimate 2024

    def test_deterministic_order(self):
        self.assertEqual(self.rows, m.parse(self.raw))

    def test_missing_column_refused(self):
        bad = self.raw.decode("utf-8").replace("UNIT_MEASURE", "UNIT", 1).encode()
        with self.assertRaises(RuntimeError):
            m.parse(bad)

    def test_truncated_reply_refused(self):
        with self.assertRaises(RuntimeError):
            m.parse(self.raw[:-40])


if __name__ == "__main__":
    unittest.main()
