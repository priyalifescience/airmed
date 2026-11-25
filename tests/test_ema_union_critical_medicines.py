"""Offline test for the EMA Union list of critical medicines parser (fixture: EMA's workbook of 4 Nov 2026,
version 2.1 revision 2, trimmed to the cover rows, the header, the first 9 substances of group A, the last 4 of
group V and the footer rows; images, drawings, document properties and label metadata removed)."""

import json
import unittest
from pathlib import Path

from airmed.collectors import ema_union_critical_medicines as m
from airmed.privacy import check_fields, clean_record

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = Path(__file__).parent / "fixtures" / "ema_union_critical_medicines.xlsx"


def registry_entry(key):
    pending = ROOT / "sources" / "pending" / f"{key}.json"
    if pending.exists():
        return json.loads(pending.read_text(encoding="utf-8"))
    return json.loads((ROOT / "sources" / "registry.json").read_text(encoding="utf-8"))["sources"][key]


class TestEmaUnionCriticalMedicines(unittest.TestCase):
    def setUp(self):
        self.raw = FIXTURE.read_bytes()
        self.rows = m.parse(self.raw, min_records=1)
        self.by = {r["atc_code"]: r for r in self.rows}

    def test_registry_entry(self):
        src = registry_entry(m.KEY)
        self.assertEqual(src["status"], "approved")
        self.assertEqual(src["endpoint"], m.URL)
        self.assertEqual(src["fields_kept"], m.FIELDS)
        self.assertEqual(set(src["field_docs"]), set(m.FIELDS))
        check_fields(m.FIELDS)

    def test_shape_and_order(self):
        self.assertEqual(len(self.rows), 13)
        for r in self.rows:
            self.assertEqual(list(r), m.FIELDS)
            self.assertEqual(clean_record(dict(r), {}), r)
            self.assertRegex(r["atc_code"], r"^[A-Z]\d{2}[A-Z]{2}\d{2}$")
            self.assertRegex(r["inclusion_date"], r"^\d{4}-\d{2}-\d{2}$")
            self.assertTrue(r["atc_code"].startswith(r["atc_subgroup"]) and r["atc_subgroup"])
            self.assertEqual(r["atc_anatomical_group"], r["atc_code"][0])
        codes = [r["atc_code"] for r in self.rows]
        self.assertEqual(codes, sorted(codes))

    def test_list_metadata(self):
        for r in self.rows:
            self.assertEqual((r["list_version"], r["list_date"], r["document_reference"]),
                             ("2.1 (revision 2)", "2026-11-04", "EMA/229885/2026"))

    def test_record(self):
        r = self.by["A02BC05"]
        self.assertEqual((r["substance"], r["route_of_administration"], r["inclusion_date"]),
                         ("ESOMEPRAZOLE", "intravenous use", "2023-12-01"))
        self.assertEqual((r["therapeutic_area"], r["atc_subgroup"], r["atc_subgroup_name"]),
                         ("Alimentary tract and metabolism", "A02B",
                          "Drugs for peptic ulcer and gastro-oesophageal reflux disease (GORD)"))

    def test_later_inclusion_and_cleaning(self):
        self.assertEqual(self.by["A10AB05"]["inclusion_date"], "2025-12-01")
        r = self.by["V10XX03"]
        self.assertEqual((r["substance"], r["inclusion_date"], r["therapeutic_area"], r["atc_subgroup"]),
                         ("RADIUM (223RA) DICHLORIDE", "2024-12-16", "Various", "V10X"))   # trailing nbsp gone
        self.assertEqual(self.by["V09GB02"]["route_of_administration"],
                         "intradermal use, intratumoral use, intravenous use, subcutaneous use")

    def test_footer_not_records(self):
        self.assertFalse(any("websites" in r["substance"].lower() or "www." in r["substance"] for r in self.rows))

    def test_helpers(self):
        self.assertEqual(m.list_version("Union list of critical medicines - version 2.1 (revision 2)"), "2.1 (revision 2)")
        self.assertEqual(m.list_version("Union list of critical medicines - version 3"), "3")
        self.assertEqual(m.excel_date("46330"), "2026-11-04")
        self.assertEqual(m.excel_date("4 November 2026"), "2026-11-04")
        self.assertEqual(m.excel_date("01/12/2023"), "2023-12-01")
        self.assertEqual(m.excel_date("7"), "")

    def test_partial_dataset_refused(self):
        with self.assertRaises(RuntimeError):
            m.parse(self.raw)


if __name__ == "__main__":
    unittest.main()
