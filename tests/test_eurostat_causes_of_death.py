"""Offline test for the Eurostat causes-of-death parser (fixture: real API reply, trimmed; it includes the NUTS 2
region IE04 and the non-EU/EFTA countries RS and TR on purpose; all must be dropped)."""

import json
import unittest
from pathlib import Path

from airmed.collectors import eurostat_causes_of_death as m
from airmed.privacy import check_fields

FIXTURE = Path(__file__).parent / "fixtures" / "eurostat_causes_of_death.json"


class TestEurostatCausesOfDeath(unittest.TestCase):
    def setUp(self):
        self.raw = FIXTURE.read_bytes()
        self.rows = m.parse(self.raw)

    def test_shape(self):
        check_fields(m.FIELDS)
        self.assertEqual(len(self.rows), 8)
        for r in self.rows:
            self.assertEqual(list(r), m.FIELDS)

    def test_regions_dropped(self):
        geos = json.loads(self.raw)["hlth_cd_asdr2"]["dimension"]["geo"]["category"]["label"]
        self.assertTrue({"IE04", "RS", "TR"} <= set(geos))
        self.assertEqual({r["country_code"] for r in self.rows}, {"EU27_2020", "IE"})

    def test_values(self):
        by = {(r["country_code"], r["sex_code"], r["cause_code"]): r for r in self.rows}
        r = by[("IE", "T", "TOTAL")]
        self.assertEqual((r["year"], r["age_code"], r["unit_code"], r["value"], r["flags"]), ("2023", "TOTAL", "RT", 884.81, ""))
        r = by[("IE", "F", "C00-D48")]
        self.assertEqual((r["sex"], r["cause"], r["value"]), ("Females", "Neoplasms", 213.34))

    def test_unfiltered_age_rejected(self):
        doc = json.loads(self.raw)
        age = doc["hlth_cd_asdr2"]["dimension"]["age"]["category"]
        age["index"], age["label"] = {"Y_LT65": 0}, {"Y_LT65": "Less than 65 years"}
        with self.assertRaises(RuntimeError):
            m.parse(json.dumps(doc).encode())

    def test_deterministic_order(self):
        self.assertEqual(self.rows, m.parse(self.raw))


if __name__ == "__main__":
    unittest.main()
