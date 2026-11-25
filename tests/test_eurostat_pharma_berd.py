"""Offline test for the Eurostat pharma BERD (NACE C21) parser (fixture: real API reply, trimmed)."""

import unittest
from pathlib import Path

from airmed.collectors import eurostat_pharma_berd as m
from airmed.collectors._eurostat_health import table_url
from airmed.privacy import check_fields

FIXTURE = Path(__file__).parent / "fixtures" / "eurostat_pharma_berd.json"


class TestEurostatPharmaBerd(unittest.TestCase):
    def setUp(self):
        self.raw = FIXTURE.read_bytes()
        self.rows = m.parse(self.raw)

    def test_shape(self):
        check_fields(m.FIELDS)
        self.assertEqual(len(self.rows), 11)
        for r in self.rows:
            self.assertEqual(list(r), m.FIELDS)
        self.assertTrue({r["nace_code"] for r in self.rows} <= set(m.NACE))

    def test_values_and_confidential_cells(self):
        by = {(r["country_code"], r["nace_code"], r["year"]): r for r in self.rows}
        ie = by[("IE", "C21", "2023")]
        self.assertEqual((ie["unit_code"], ie["value"], ie["flags"]), ("MIO_EUR", 369.492, ""))
        de = by[("DE", "C21", "2023")]
        self.assertEqual((de["value"], de["flags"]), (5636.316, "b"))
        lu = by[("LU", "C21", "2023")]
        self.assertEqual(lu["value"], "")             # confidential: no value invented
        self.assertEqual(lu["flags"], "|C")

    def test_request_is_filtered(self):
        url = table_url("rd_e_berdindr2", m.TABLES["rd_e_berdindr2"]["filters"])
        self.assertIn("nace_r2=C21", url)
        self.assertIn("geo=IE", url)
        self.assertNotIn("geo=UK", url)

    def test_deterministic_order(self):
        self.assertEqual(self.rows, m.parse(self.raw))


if __name__ == "__main__":
    unittest.main()
