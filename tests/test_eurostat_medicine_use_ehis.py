"""Offline test for the Eurostat EHIS medicine-use parser (fixture: real API replies, trimmed)."""

import unittest
from pathlib import Path

from airmed.collectors import eurostat_medicine_use_ehis as m
from airmed.privacy import check_fields

FIXTURE = Path(__file__).parent / "fixtures" / "eurostat_medicine_use_ehis.json"


class TestEurostatMedicineUseEhis(unittest.TestCase):
    def setUp(self):
        self.raw = FIXTURE.read_bytes()
        self.rows = m.parse(self.raw)

    def test_shape(self):
        check_fields(m.FIELDS)
        self.assertEqual(len(self.rows), 3)
        for r in self.rows:
            self.assertEqual(list(r), m.FIELDS)

    def test_values(self):
        by = {(r["dataset"], r["sex_code"]): r for r in self.rows}
        p = by[("hlth_ehis_md1e", "T")]
        self.assertEqual((p["medicine"], p["year"], p["education_code"], p["age_code"], p["unit_code"], p["value"]),
                         ("prescribed", "2019", "TOTAL", "TOTAL", "PC", 44.7))
        self.assertEqual(by[("hlth_ehis_md1e", "F")]["value"], 48.5)
        n = by[("hlth_ehis_md2e", "T")]
        self.assertEqual((n["medicine"], n["value"]), ("non-prescribed", 30.9))

    def test_deterministic_order(self):
        self.assertEqual(self.rows, m.parse(self.raw))


if __name__ == "__main__":
    unittest.main()
