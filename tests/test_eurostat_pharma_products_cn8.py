"""Offline test for the Eurostat Comext CN8 pharma imports parser (fixture: real DS-045409 answers, trimmed to Ireland
with 4 CN8 codes and Malta with 1, partners CN, US, WORLD and EXT_EU27_2020, years 2024 and 2025)."""

import copy
import datetime as dt
import io
import json
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from airmed.collectors import eurostat_pharma_products_cn8 as m
from airmed.privacy import check_fields

FIXTURE = Path(__file__).parent / "fixtures" / "eurostat_pharma_products_cn8.json"
ALKALOIDS = "29397990"   # mixed-use alkaloid basket, two flags


class TestEurostatPharmaProductsCn8(unittest.TestCase):
    def setUp(self):
        self.raw = FIXTURE.read_bytes()
        self.data = json.loads(self.raw)
        self.rows = m.parse(self.raw, min_reporters=2)

    def pick(self, year, reporter, cn8, partner):
        (r,) = [x for x in self.rows if (x["year"], x["reporter_code"], x["cn8"], x["partner_code"])
                == (year, reporter, cn8, partner)]
        return r

    def parse_changed(self, change, **kw):
        data = copy.deepcopy(self.data)
        change(data)
        return m.parse(json.dumps(data).encode(), **kw)

    def test_shape(self):
        check_fields(m.FIELDS)
        self.assertEqual(len(self.rows), 36)   # IE: 4 codes x 4 partners x 2 years; MT: 1 code x 2 partners x 2 years
        for r in self.rows:
            self.assertEqual(list(r), m.FIELDS)
        self.assertEqual({r["reporter_code"] for r in self.rows}, {"IE", "MT"})
        self.assertEqual({r["year"] for r in self.rows}, {"2024", "2025"})

    def test_sort_order_and_unique_key(self):
        keys = [(r["year"], r["reporter_code"], r["cn8"], r["partner_code"]) for r in self.rows]
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(len(set(keys)), len(keys))
        self.assertEqual(self.rows, m.parse(self.raw, min_reporters=2))

    def test_values_and_unit_conversion(self):
        r = self.pick("2025", "IE", "30049000", "WORLD")
        self.assertEqual((r["value_eur"], r["quantity_kg"]), (10663939875, 50243304))
        self.assertEqual((r["reporter"], r["partner"]), ("Ireland (Eire)", "All countries of the world"))
        # Eurostat 0.07 (100 kg) is 7 kg, an exact integer, not 7.000000000000001
        r = self.pick("2024", "IE", "29411000", "US")
        self.assertEqual((r["value_eur"], r["quantity_kg"]), (7283, 7))
        self.assertIsInstance(r["quantity_kg"], int)
        self.assertEqual(self.pick("2024", "IE", "30049000", "WORLD")["quantity_kg"], 45732827)   # 457328.27

    def test_code_metadata(self):
        meta = m.codes()
        for r in self.rows:
            c = meta[r["cn8"]]
            self.assertEqual((r["cn8_label"], r["product_class"], r["tier"], r["flags"]),
                             (c["label"], c["class"], c["tier"], c["flags"]))
        r = self.pick("2025", "IE", ALKALOIDS, "CN")
        self.assertEqual(len(r["flags"]), 2)
        self.assertTrue(r["flags"][0].startswith("mixed_use: "))
        self.assertEqual(r["flags"][1], "controlled_substance")
        self.assertEqual(self.pick("2025", "IE", "30051000", "CN")["tier"], "B_device")

    def test_code_list(self):
        meta = m.codes()
        self.assertGreaterEqual(len(meta), 200)
        for code, c in meta.items():
            self.assertRegex(code, r"^\d{8}$")
            self.assertEqual(set(c), {"class", "tier", "flags", "label"}, code)
            self.assertIn(c["tier"], {"A_pharma", "A2_mostly_pharma", "B_device"}, code)
            self.assertTrue(c["label"].strip(), code)
            for f in c["flags"]:
                self.assertNotIn(";", f, code)   # flags is a "; "-delimited list in the CSV
        for dropped in ("30029050", "30024900", "30025900", "30068000", "30069200", "30021100", "30062000"):
            self.assertNotIn(dropped, meta)   # cultures, cell cultures, waste and diagnostics (CODE_REVIEW 11 Dec)

    def test_partner_is_group(self):
        groups = {r["partner_code"]: r["partner_is_group"] for r in self.rows}
        self.assertEqual(groups, {"CN": "false", "US": "false", "WORLD": "true", "EXT_EU27_2020": "true"})

    def test_missing_cell_stays_empty(self):
        # drop the quantity of IE 2025 29411000 US (cell 23): the row stays, quantity empty, never zero
        rows = self.parse_changed(lambda d: d["parts"][0]["value"].pop("23"), min_reporters=2)
        r = [x for x in rows if (x["year"], x["reporter_code"], x["cn8"], x["partner_code"])
             == ("2025", "IE", "29411000", "US")][0]
        self.assertEqual((r["value_eur"], r["quantity_kg"]), (7068, None))
        self.assertEqual(len(rows), 36)

    def test_unknown_code_raises(self):
        def rename(d):
            cat = d["parts"][0]["dimension"]["product"]["category"]
            for part in ("index", "label"):
                cat[part]["29999999"] = cat[part].pop("29411000")
        with self.assertRaises(RuntimeError):
            self.parse_changed(rename, min_reporters=2)

    def test_batch_without_data_raises(self):
        with self.assertRaises(RuntimeError):
            self.parse_changed(lambda d: d["parts"][1].pop("value"), min_reporters=2)

    def test_unexpected_structure_raises(self):
        with self.assertRaises(RuntimeError):
            self.parse_changed(lambda d: d["parts"][0]["id"].pop(), min_reporters=2)

    def test_non_eu_reporter_dropped(self):
        def swiss(d):
            cat = d["parts"][2]["dimension"]["reporter"]["category"]
            cat["index"], cat["label"] = {"CH": 0}, {"CH": "Switzerland"}
        rows = self.parse_changed(swiss, min_reporters=1)
        self.assertEqual({r["reporter_code"] for r in rows}, {"IE"})

    def test_min_reporters(self):
        with self.assertRaises(RuntimeError):
            m.parse(self.raw)                   # default: all 27 member states
        with self.assertRaises(RuntimeError):
            m.parse(self.raw, min_reporters=3)
        self.assertEqual(len(m.parse(self.raw, min_reporters=2)), 36)

    def test_latest_year_required(self):
        with self.assertRaises(RuntimeError):
            self.parse_changed(lambda d: d.update(last_year=2026), min_reporters=2)

    def test_latest_year_probe(self):
        today = dt.date(2027, 2, 1)
        with mock.patch.object(m, "fetch", return_value=json.dumps({"value": {"0": 1}}).encode()) as f:
            self.assertEqual(m.latest_year(today), 2026)
            self.assertIn("time=2026", f.call_args[0][0])
        with mock.patch.object(m, "fetch", return_value=json.dumps({"id": []}).encode()):
            self.assertEqual(m.latest_year(today), 2025)
        err = urllib.error.HTTPError("u", 404, "not found", {}, None)
        with mock.patch.object(m, "fetch", side_effect=err):
            self.assertEqual(m.latest_year(today), 2025)

    def test_resume_from_parts_dir(self):
        part = self.data["parts"][0]
        n = len(m.REPORTERS) * -(-len(m.codes()) // m.BATCH)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(m, "PAUSE", 0), \
                mock.patch.object(m, "_get", return_value=part) as get, \
                mock.patch("sys.stderr", new_callable=io.StringIO):
            raw = m.fetch_raw(last_year=2025, parts_dir=tmp)
            self.assertEqual(get.call_count, n)
            self.assertEqual(len(list(Path(tmp).glob("*.json"))), n)
            self.assertEqual(list(Path(tmp).glob("*.tmp")), [])
            # a second run asks for nothing and gives the same bytes
            get.reset_mock()
            self.assertEqual(m.fetch_raw(last_year=2025, parts_dir=tmp), raw)
            self.assertEqual(get.call_count, 0)
            # a missing and a broken answer are fetched again, the rest reused
            files = sorted(Path(tmp).glob("*.json"))
            files[0].unlink()
            files[1].write_text("{truncated", encoding="utf-8")
            self.assertEqual(m.fetch_raw(last_year=2025, parts_dir=tmp), raw)
            self.assertEqual(get.call_count, 2)
            # another year range is another request: nothing reused
            get.reset_mock()
            m.fetch_raw(last_year=2024, parts_dir=tmp)
            self.assertEqual(get.call_count, n)

    def test_resume_env_and_default(self):
        part = self.data["parts"][0]
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(m, "PAUSE", 0), \
                mock.patch.object(m, "_get", return_value=part), \
                mock.patch("sys.stderr", new_callable=io.StringIO):
            with mock.patch.dict(os.environ, {m.PARTS_ENV: str(Path(tmp) / "env")}):
                m.fetch_raw(last_year=2025)
            self.assertTrue(list((Path(tmp) / "env").glob("*.json")))
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop(m.PARTS_ENV, None)
                before = set(Path(tmp).rglob("*"))
                d = json.loads(m.fetch_raw(last_year=2025))
                self.assertEqual(set(Path(tmp).rglob("*")), before)   # no folder given: nothing written
                self.assertEqual(d["last_year"], 2025)

    def test_url(self):
        url = m._url("IE", ["30049000", "30051000"], [2024, 2025])
        self.assertTrue(url.startswith(m.API + "?"))
        for part in ("reporter=IE", "flow=1", "freq=A", "indicators=VALUE_IN_EUROS", "indicators=QUANTITY_IN_100KG",
                     "time=2024", "time=2025", "product=30049000", "product=30051000"):
            self.assertIn(part, url)


if __name__ == "__main__":
    unittest.main()
