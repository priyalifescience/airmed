"""Offline test for the Eurostat health personnel parser (fixture: real API replies, trimmed)."""

import unittest
from pathlib import Path

from airmed.collectors import eurostat_health_personnel as m
from airmed.privacy import check_fields

FIXTURE = Path(__file__).parent / "fixtures" / "eurostat_health_personnel.json"


class TestEurostatHealthPersonnel(unittest.TestCase):
    def setUp(self):
        self.raw = FIXTURE.read_bytes()
        self.rows = m.parse(self.raw)

    def test_shape(self):
        check_fields(m.FIELDS)
        self.assertEqual(len(self.rows), 18)
        for r in self.rows:
            self.assertEqual(list(r), m.FIELDS)
        self.assertEqual({r["dataset"] for r in self.rows}, set(m.TABLES))

    def test_values_and_flags(self):
        by = {(r["dataset"], r["country_code"], r["profession_code"], r["work_status_code"], r["unit_code"], r["year"]): r
              for r in self.rows}
        phys = by[("hlth_rs_prs2", "IE", "PHYS", "PRACT", "P_HTHAB", "2023")]
        self.assertEqual((phys["profession"], phys["work_status"], phys["value"], phys["flags"]),
                         ("Physicians", "Practising", 379.08, "e"))
        pharm = by[("hlth_rs_prs2", "IE", "PHARM", "LIC", "NR", "2023")]
        self.assertEqual((pharm["value"], pharm["flags"]), (7479.0, ""))
        gp = by[("hlth_rs_physcat", "IE", "GEN_PRAC", "", "P_HTHAB", "2022")]
        self.assertEqual((gp["profession"], gp["work_status"], gp["value"], gp["flags"]),
                         ("General practitioners", "", 74.85, "d"))

    def test_deterministic_order(self):
        self.assertEqual(self.rows, m.parse(self.raw))


if __name__ == "__main__":
    unittest.main()
