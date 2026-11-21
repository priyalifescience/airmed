"""Offline test for the EU Union Register open-dataset parser (fixture: 8 real entries from the 3 Nov 2026
ods_products.json, annex links cut to one, plus one invented orphan designation sponsored by a person)."""

import json
import unittest
from pathlib import Path

from airmed.collectors import eu_union_register_medicines as m
from airmed.privacy import check_fields, clean_record

FIXTURE = Path(__file__).parent / "fixtures" / "eu_union_register_medicines.json"


class TestEuUnionRegister(unittest.TestCase):
    def setUp(self):
        self.raw = FIXTURE.read_bytes()
        self.rows = m.parse(self.raw, min_rows=0)
        self.by_id = {r["register_id"]: r for r in self.rows}

    def test_shape(self):
        check_fields(m.FIELDS)
        self.assertEqual(len(self.rows), 9)
        for r in self.rows:
            self.assertEqual(list(r), m.FIELDS)
            clean_record(dict(r), {})
        keys = [(r["product_type"], r["register_id"]) for r in self.rows]
        self.assertEqual(keys, sorted(keys))

    def test_irish_holder(self):
        r = self.by_id["h1539"]
        self.assertEqual((r["holder_name"], r["holder_country_code"]), ("Bristol-Myers Squibb Pharma EEIG", "IE"))
        self.assertEqual((r["eu_number"], r["atc_codes"], r["orphan_designation_ids"]), ("EU/1/21/1539", "L01", "o1863"))
        self.assertTrue(r["authorisation_date"] and r["last_decision_date"])

    def test_native_language_countries(self):
        self.assertEqual(self.by_id["o400"]["holder_country_code"], "GR")      # "... Ελλάδα"
        self.assertEqual(self.by_id["vo26547"]["holder_country_code"], "DE")   # ends with "Leverkusen"
        self.assertEqual(m.country_code("1 Rue X, 1000 Bruxelles, Belgique/België"), "BE")
        self.assertEqual(m.country_code("Congress House Lyon Road HA1 2EN Harrow United Kingdom"), "GB")
        self.assertEqual(m.country_code("Via San Zeno 99/a 25124 Brescia (BS) Italia."), "IT")
        self.assertEqual(m.country_code(""), "")

    def test_aliases_and_no_holder(self):
        self.assertEqual(self.by_id["ho12061"]["other_names"], "Vertimen; Vertisan")
        r = self.by_id["vo15001"]
        self.assertEqual((r["holder_name"], r["holder_country_code"], r["name_status"]), ("", "", ""))

    def test_person_sponsor_withheld(self):
        r = self.by_id["o99999"]
        self.assertEqual((r["holder_name"], r["holder_location"], r["holder_id"]), ("", "", ""))
        self.assertEqual(r["name_status"], "withheld: holder name may be a person")
        self.assertEqual(r["holder_country_code"], "IE")
        self.assertNotIn("Jane", json.dumps(self.rows))

    def test_bad_reply_refused(self):
        with self.assertRaises(RuntimeError):
            m.parse(b'[{"URI": "x"}]', min_rows=0)
        data = json.loads(self.raw)
        data["data"][0]["Status"] = None
        with self.assertRaises(RuntimeError):
            m.parse(json.dumps(data).encode(), min_rows=0)
        data = json.loads(self.raw)
        data["data"].append(data["data"][0])
        with self.assertRaises(RuntimeError):
            m.parse(json.dumps(data).encode(), min_rows=0)

    def test_short_reply_refused(self):
        with self.assertRaises(RuntimeError):
            m.parse(self.raw)
