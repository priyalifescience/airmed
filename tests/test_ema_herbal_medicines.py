"""Offline test for the EMA herbal medicines parser (fixture: EMA's XLSX export of 25 Nov 2026 trimmed to its title
rows, header and 6 real substances; the EMA logo image was removed)."""

import json
import unittest
from pathlib import Path

from airmed.collectors import ema_herbal_medicines as m
from airmed.privacy import check_fields, clean_record

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = Path(__file__).parent / "fixtures" / "ema_herbal_medicines.xlsx"


def registry_entry(key):
    pending = ROOT / "sources" / "pending" / f"{key}.json"
    if pending.exists():
        return json.loads(pending.read_text(encoding="utf-8"))
    return json.loads((ROOT / "sources" / "registry.json").read_text(encoding="utf-8"))["sources"][key]


class TestEmaHerbalMedicines(unittest.TestCase):
    def setUp(self):
        self.raw = FIXTURE.read_bytes()
        self.rows = m.parse(self.raw, min_records=1)
        self.by = {r["latin_name"]: r for r in self.rows}

    def test_registry_entry(self):
        src = registry_entry(m.KEY)
        self.assertEqual(src["status"], "approved")
        self.assertEqual(src["fields_kept"], m.FIELDS)
        self.assertEqual(set(src["field_docs"]), set(m.FIELDS))
        self.assertEqual(src["endpoint"], m.URL)
        check_fields(m.FIELDS)

    def test_shape_and_order(self):
        self.assertEqual(len(self.rows), 6)
        for r in self.rows:
            self.assertEqual(list(r), m.FIELDS)
            self.assertEqual(clean_record(dict(r), {}), r)
            self.assertTrue(r["url"].startswith("https://www.ema.europa.eu/en/medicines/herbal/"))
        keys = [(r["latin_name"].lower(), r["url"]) for r in self.rows]
        self.assertEqual(keys, sorted(keys))

    def test_values(self):
        r = self.by["Fragariae folium"]
        self.assertEqual(r["english_name"], "Wild Strawberry Leaf")
        self.assertEqual(r["botanical_name"], "Fragaria vesca L.; Fragaria moschata Weston; Fragaria viridis Weston; "
                                              "Fragaria x ananassa (Weston) Duchesne ex Rozier")
        self.assertEqual((r["status"], r["combination"]), ("F: Assessment finalised", "no"))
        self.assertEqual((r["inventory_date"], r["priority_list_date"], r["first_published"], r["last_updated"]),
                         ("2007-10-30", "2008-01-09", "2009-12-31", "2026-09-03"))
        self.assertEqual(r["therapeutic_area"], ["Urinary tract and genital disorders", "Gastrointestinal disorders"])
        self.assertEqual(self.by["Hyperici herba;Cimicifugae rhizoma"]["combination"], "yes")
        r = self.by["Thymi aetheroleum"]
        self.assertEqual(r["assessment_outcome"], "European Union herbal monograph; European Union list entry")
        self.assertTrue(r["additional_information"].startswith("Date of adoption of Community list entry"))
        self.assertEqual(self.by["Rhamni purshianae cortex"]["last_updated"], "2022-04-13")

    def test_cell_date(self):
        self.assertEqual(m.cell_date("09/01/2008"), "2008-01-09")
        self.assertEqual(m.cell_date("39456"), "2008-01-09")          # Excel serial day
        self.assertEqual(m.cell_date(""), "")

    def test_bad_reply_refused(self):
        with self.assertRaises(RuntimeError):
            m.parse(b"<html>not a workbook</html>", min_records=0)
        with self.assertRaises(RuntimeError):                          # header for another table
            m.read_table(self.raw, "name of medicine", m.COLUMNS, "test")

    def test_short_reply_refused(self):
        with self.assertRaises(RuntimeError):
            m.parse(self.raw)


if __name__ == "__main__":
    unittest.main()
