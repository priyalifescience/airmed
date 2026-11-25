"""Offline test for the EMA DHPC parser (fixture: EMA's JSON report of 25 Nov 2026 trimmed to 6 real rows,
5 human and 1 veterinary)."""

import json
import unittest
from pathlib import Path

from airmed.collectors import ema_dhpc as m
from airmed.privacy import check_fields, clean_record

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = Path(__file__).parent / "fixtures" / "ema_dhpc.json"
BASE = "https://www.ema.europa.eu/en/medicines/dhpc/"


def registry_entry(key):
    pending = ROOT / "sources" / "pending" / f"{key}.json"
    if pending.exists():
        return json.loads(pending.read_text(encoding="utf-8"))
    return json.loads((ROOT / "sources" / "registry.json").read_text(encoding="utf-8"))["sources"][key]


class TestEmaDhpc(unittest.TestCase):
    def setUp(self):
        self.raw = FIXTURE.read_bytes()
        self.rows = m.parse(self.raw, min_records=1)
        self.by = {r["url"]: r for r in self.rows}

    def test_registry_entry(self):
        src = registry_entry(m.KEY)
        self.assertEqual(src["status"], "approved")
        self.assertEqual(src["fields_kept"], m.FIELDS)
        self.assertEqual(set(src["field_docs"]), set(m.FIELDS))
        self.assertEqual(src["endpoint"], m.URL)
        check_fields(m.FIELDS)

    def test_shape_and_order(self):
        self.assertEqual(len(self.rows), 5)                       # the veterinary DHPC is left out
        self.assertNotIn(BASE + "kexxtone", self.by)
        for r in self.rows:
            self.assertEqual(list(r), m.FIELDS)
            self.assertEqual(clean_record(dict(r), {}), r)
        urls = [r["url"] for r in self.rows]
        self.assertEqual(urls, sorted(urls))

    def test_values(self):
        r = self.by[BASE + "ocrevus"]
        self.assertEqual(r["dhpc_type"], "Adverse event; Post-authorisation measure")
        self.assertEqual((r["regulatory_outcome"], r["procedure_number"]), ("Variation", "EMA/VR/0000313041"))
        self.assertEqual((r["dissemination_date"], r["first_published"], r["last_updated"]),
                         ("2026-10-08", "2026-10-09", ""))
        r = self.by[BASE + "caelyx-pegylated-liposomal"]
        self.assertEqual(r["therapeutic_area"], ["Sarcoma, Kaposi", "Multiple Myeloma", "Ovarian Neoplasms",
                                                 "Breast Neoplasms"])
        self.assertEqual(self.by[BASE + "keppra"]["related_national_medicines"], "Levetiracetam UCB")
        self.assertEqual(self.by[BASE + "pegasys"]["dissemination_date"], "")    # empty stays missing
        self.assertTrue(self.by[BASE + "5-fluorouracil"]["procedure_number"].startswith("PSUSA/"))

    def test_bad_reply_refused(self):
        with self.assertRaises(RuntimeError):
            m.parse(b'[{"category": "Human"}]', min_records=0)
        data = json.loads(self.raw)
        data["meta"]["total_records"] += 1
        with self.assertRaises(RuntimeError):
            m.parse(json.dumps(data).encode(), min_records=0)
        data = json.loads(self.raw)
        data["data"].append(dict(data["data"][0]))
        data["meta"]["total_records"] += 1
        with self.assertRaises(RuntimeError):                     # duplicate DHPC page
            m.parse(json.dumps(data).encode(), min_records=0)

    def test_short_reply_refused(self):
        with self.assertRaises(RuntimeError):
            m.parse(self.raw)


if __name__ == "__main__":
    unittest.main()
