"""Offline test for the OECD pharmaceutical market (generics share) parser (fixture: real SDMX CSV reply, trimmed)."""

import unittest
from pathlib import Path

from airmed.collectors import oecd_pharma_market_indicators as m
from airmed.privacy import check_fields

FIXTURE = Path(__file__).parent / "fixtures" / "oecd_pharma_market_indicators.csv"


class TestOecdPharmaMarketIndicators(unittest.TestCase):
    def setUp(self):
        self.raw = FIXTURE.read_bytes()
        self.rows = m.parse(self.raw)

    def test_shape(self):
        check_fields(m.FIELDS)
        self.assertEqual(len(self.rows), 14)   # 24 in the fixture, minus 10 third-party (IQVIA / IMS) observations
        for r in self.rows:
            self.assertEqual(list(r), m.FIELDS)
            self.assertEqual(r["indicator_code"], "PH_MARKET")

    def test_values(self):
        irl = {(r["unit_code"], r["year"]): r for r in self.rows if r["country_code"] == "IRL"}
        self.assertEqual(irl[("PT_SL_VOL_M", "2024")]["value"], 44.6)
        self.assertEqual(irl[("PT_SL_VAL_M", "2024")]["value"], 18.9)
        self.assertEqual(irl[("PT_SL_VAL_M", "2024")]["market"], "Third-party-payer market")
        self.assertEqual(irl[("PT_SL_VAL_M", "2024")]["flags"], "D")

    def test_third_party_series_dropped(self):
        gbr = {(r["market_code"], r["year"]) for r in self.rows if r["country_code"] == "GBR"}
        self.assertEqual(gbr, {("TPP", "2017")})          # NHS series kept, IQVIA 2019+ series dropped
        self.assertEqual({r["year"] for r in self.rows if r["country_code"] == "CAN"}, {"2016"})
        self.assertEqual({r["year"] for r in self.rows if r["country_code"] == "ITA"}, {"2011"})

    def test_deterministic_order(self):
        self.assertEqual(self.rows, m.parse(self.raw))

    def test_missing_column_refused(self):
        bad = self.raw.decode("utf-8").replace("MARKET_TYPE", "MARKET", 1).encode()
        with self.assertRaises(RuntimeError):
            m.parse(bad)

    def test_other_measure_refused(self):
        bad = self.raw.decode("utf-8").replace(",PH_MARKET,", ",PH_SALES,", 1).encode()
        with self.assertRaises(RuntimeError):
            m.parse(bad)


if __name__ == "__main__":
    unittest.main()
