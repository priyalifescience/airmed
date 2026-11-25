"""Offline test for the Eurostat hospital beds parser (fixture: real API replies, trimmed)."""

import unittest
from pathlib import Path

from airmed.collectors import eurostat_hospital_beds as m
from airmed.privacy import check_fields

FIXTURE = Path(__file__).parent / "fixtures" / "eurostat_hospital_beds.json"


class TestEurostatHospitalBeds(unittest.TestCase):
    def setUp(self):
        self.raw = FIXTURE.read_bytes()
        self.rows = m.parse(self.raw)

    def test_shape(self):
        check_fields(m.FIELDS)
        self.assertEqual(len(self.rows), 10)
        for r in self.rows:
            self.assertEqual(list(r), m.FIELDS)
        self.assertEqual({r["dataset"] for r in self.rows}, set(m.TABLES))
        self.assertEqual({r["country_code"] for r in self.rows}, {"DE", "IE"})

    def test_values(self):
        by = {(r["dataset"], r["country_code"], r["bed_type_code"], r["care_type_code"], r["ownership_code"],
               r["unit_code"]): r for r in self.rows}
        tot = by[("hlth_rs_bds1", "IE", "HBEDT", "TOTAL", "", "P_HTHAB")]
        self.assertEqual((tot["year"], tot["bed_type"], tot["care_type"], tot["value"]),
                         ("2022", "Available beds in hospitals (HP.1)", "Total", 287.92))
        pub = by[("hlth_rs_bds2", "IE", "", "", "PUB", "NR")]
        self.assertEqual((pub["ownership"], pub["bed_type"], pub["value"]), ("Public ownership", "", 13216.0))

    def test_deterministic_order(self):
        self.assertEqual(self.rows, m.parse(self.raw))


if __name__ == "__main__":
    unittest.main()
