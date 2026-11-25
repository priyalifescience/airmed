"""Offline test for the OECD pharmaceutical consumption parser (fixture: real SDMX CSV reply, trimmed)."""

import unittest
from pathlib import Path

from airmed.collectors import oecd_pharma_consumption as m
from airmed.privacy import check_fields

FIXTURE = Path(__file__).parent / "fixtures" / "oecd_pharma_consumption.csv"


class TestOecdPharmaConsumption(unittest.TestCase):
    def setUp(self):
        self.raw = FIXTURE.read_bytes()
        self.rows = m.parse(self.raw)

    def test_shape(self):
        check_fields(m.FIELDS)
        self.assertEqual(len(self.rows), 13)   # 15 in the fixture, minus Chile and Turkiye 2012 (third-party data)
        for r in self.rows:
            self.assertEqual(list(r), m.FIELDS)

    def test_values(self):
        irl = {r["year"]: r["value"] for r in self.rows if r["country_code"] == "IRL" and r["atc_code"] == "J01"}
        self.assertEqual(irl["2024"], 23)
        self.assertEqual(irl["2023"], 22.4)
        dnk = [r for r in self.rows if r["country_code"] == "DNK" and r["year"] == "2024"]
        self.assertEqual(dnk[0]["value"], 106.4)
        self.assertEqual(dnk[0]["atc_group"], "Drugs used in diabetes")
        self.assertEqual(dnk[0]["unit"], "Defined daily dose per 1 000 inhabitants per day")
        deu = [r for r in self.rows if r["country_code"] == "DEU"]
        self.assertEqual((deu[0]["value"], deu[0]["flags"]), ("", "B"))   # empty value stays missing

    def test_third_party_series_dropped(self):
        self.assertFalse([r for r in self.rows if r["country_code"] == "CHL"])
        self.assertEqual([r["year"] for r in self.rows if r["country_code"] == "TUR"], ["2013"])

    def test_deterministic_order(self):
        self.assertEqual(self.rows, m.parse(self.raw))

    def test_missing_column_refused(self):
        bad = self.raw.decode("utf-8").replace("OBS_VALUE", "OBS_VAL", 1).encode()
        with self.assertRaises(RuntimeError):
            m.parse(bad)

    def test_truncated_reply_refused(self):
        with self.assertRaises(RuntimeError):
            m.parse(self.raw[:-60])


if __name__ == "__main__":
    unittest.main()
