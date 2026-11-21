"""Offline test for the HMRC Regional Trade Statistics (SITC 54) parser (fixture: 16 real RTS rows for Northern
Ireland and London with France and Ireland in Q1 2013 and Q2 2026, with the matching HMRC lookups)."""

import json
import unittest
from pathlib import Path

from airmed.collectors import hmrc_regional_pharma_trade as m
from airmed.privacy import check_fields

FIXTURE = Path(__file__).parent / "fixtures" / "hmrc_regional_pharma_trade.json"


class TestHmrcRegionalPharmaTrade(unittest.TestCase):
    def setUp(self):
        self.raw = FIXTURE.read_bytes()
        self.rows = m.parse(self.raw, min_rows=0)

    def pick(self, quarter, region, country, flow):
        (r,) = [x for x in self.rows if (x["quarter"], x["region_code"], x["country_code"], x["flow"])
                == (quarter, region, country, flow)]
        return r

    def test_shape(self):
        check_fields(m.FIELDS)
        self.assertEqual(len(self.rows), 16)
        for r in self.rows:
            self.assertEqual(list(r), m.FIELDS)
        keys = [(r["quarter"], r["region_code"], r["country_code"], r["flow"]) for r in self.rows]
        self.assertEqual(keys, sorted(keys))

    def test_ni_trade_with_ireland(self):
        r = self.pick("2026-Q2", "NI", "IE", "Exports")
        self.assertEqual((r["value_gbp"], r["net_mass_kg"]), (28554318.0, 1047182.0))
        self.assertEqual((r["region"], r["country"], r["country_group"]), ("Northern Ireland", "Ireland", "European Union"))
        self.assertEqual((r["year"], r["quarter_number"], r["sitc_code"]), ("2026", "2", "54"))

    def test_flows_are_imports_and_exports(self):
        self.assertEqual({r["flow"] for r in self.rows}, {"Imports", "Exports"})
        self.assertEqual(self.pick("2013-Q1", "NI", "FR", "Imports")["flow_type_id"], "3")

    def test_count_mismatch_refused(self):
        data = json.loads(self.raw)
        data["count"] += 1
        with self.assertRaises(RuntimeError):
            m.parse(json.dumps(data).encode(), min_rows=0)

    def test_unknown_lookup_refused(self):
        data = json.loads(self.raw)
        data["rows"][0]["CountryId"] = 99999
        with self.assertRaises(RuntimeError):
            m.parse(json.dumps(data).encode(), min_rows=0)

    def test_bad_month_refused(self):
        data = json.loads(self.raw)
        data["rows"][0]["MonthId"] = 201302
        with self.assertRaises(RuntimeError):
            m.parse(json.dumps(data).encode(), min_rows=0)

    def test_short_reply_refused(self):
        with self.assertRaises(RuntimeError):
            m.parse(self.raw)
