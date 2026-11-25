"""Offline test for the Eurostat health expenditure (SHA 2011) parser (fixture: real API replies, trimmed)."""

import unittest
from pathlib import Path

from airmed.collectors import eurostat_health_expenditure as m
from airmed.collectors._eurostat_health import table_url
from airmed.privacy import check_fields

FIXTURE = Path(__file__).parent / "fixtures" / "eurostat_health_expenditure.json"


class TestEurostatHealthExpenditure(unittest.TestCase):
    def setUp(self):
        self.raw = FIXTURE.read_bytes()
        self.rows = m.parse(self.raw)

    def test_shape(self):
        check_fields(m.FIELDS)
        self.assertEqual(len(self.rows), 9)
        for r in self.rows:
            self.assertEqual(list(r), m.FIELDS)
        self.assertEqual({r["dataset"] for r in self.rows}, set(m.TABLES))
        self.assertTrue({r["unit_code"] for r in self.rows} <= set(m.UNITS))

    def test_values(self):
        by = {(r["dataset"], r["country_code"], r["category_code"], r["unit_code"]): r for r in self.rows}
        pharma = by[("hlth_sha11_hc", "IE", "HC51", "MIO_EUR")]
        self.assertEqual((pharma["year"], pharma["category"], pharma["value"]),
                         ("2023", "Pharmaceuticals and other medical non-durable goods", 3542.52))
        self.assertEqual(by[("hlth_sha11_hc", "IE", "TOT_HC", "PC_GDP")]["value"], 6.34)
        oop = by[("hlth_sha11_hf", "IE", "HF3", "PC_CHE")]
        self.assertEqual((oop["category"], oop["value"]), ("Household out-of-pocket payment", 11.1))
        self.assertIn(("hlth_sha11_hc", "EA20", "TOT_HC", "MIO_EUR"), by)

    def test_unit_filter_requested(self):
        url = table_url("hlth_sha11_hc", m.TABLES["hlth_sha11_hc"]["filters"])
        self.assertIn("unit=PC_GDP", url)
        self.assertNotIn("MEUR_KP10", url)

    def test_deterministic_order(self):
        self.assertEqual(self.rows, m.parse(self.raw))


if __name__ == "__main__":
    unittest.main()
