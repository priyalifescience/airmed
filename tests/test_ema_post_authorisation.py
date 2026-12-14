"""Offline test for the EMA post-authorisation procedures parser (fixture: EMA's JSON report of 25 Nov 2026 trimmed
to 4 real rows, 3 human and 1 veterinary)."""

import json
import unittest
from pathlib import Path

from airmed.collectors import ema_post_authorisation as m
from airmed.privacy import check_fields, clean_record

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = Path(__file__).parent / "fixtures" / "ema_post_authorisation.json"


def registry_entry(key):
    pending = ROOT / "sources" / "pending" / f"{key}.json"
    if pending.exists():
        return json.loads(pending.read_text(encoding="utf-8"))
    return json.loads((ROOT / "sources" / "registry.json").read_text(encoding="utf-8"))["sources"][key]


class TestEmaPostAuthorisation(unittest.TestCase):
    def setUp(self):
        self.raw = FIXTURE.read_bytes()
        self.rows = m.parse(self.raw, min_records=1)
        self.by = {r["medicine_name"]: r for r in self.rows}

    def test_registry_entry(self):
        src = registry_entry(m.KEY)
        self.assertEqual(src["status"], "approved")
        self.assertEqual(src["fields_kept"], m.FIELDS)
        self.assertEqual(set(src["field_docs"]), set(m.FIELDS))
        self.assertEqual(src["endpoint"], m.URL)
        check_fields(m.FIELDS)

    def test_shape_and_order(self):
        self.assertEqual(len(self.rows), 3)                       # the veterinary procedure is left out
        for r in self.rows:
            self.assertEqual(list(r), m.FIELDS)
            self.assertEqual(clean_record(dict(r), {}), r)
            self.assertTrue(r["url"].startswith("https://www.ema.europa.eu/"))
        keys = [(r["ema_product_number"], r["url"]) for r in self.rows]
        self.assertEqual(keys, sorted(keys))

    def test_opinion_and_withdrawal(self):
        r = self.by["Bexsero"]
        self.assertEqual((r["procedure_status"], r["opinion_status"], r["opinion_date"], r["withdrawal_date"]),
                         ("Opinion", "Positive", "2026-11-12", ""))
        r = self.by["Truqap"]
        self.assertEqual((r["ema_product_number"], r["procedure_status"], r["withdrawal_date"]),
                         ("EMEA/H/C/006017", "Application withdrawn", "2026-09-16"))
        self.assertEqual((r["authorisation_date"], r["additional_monitoring"], r["orphan"]), ("2024-06-17", "yes", "no"))

    def test_irish_holder(self):
        r = self.by["Kalydeco"]
        self.assertEqual((r["holder"], r["holder_status"]), ("Vertex Pharmaceuticals (Ireland) Limited", ""))

    def test_person_holder_withheld(self):
        data = json.loads(self.raw)
        data["data"][0]["marketing_authorisation_developer_applicant_holder"] = "Jane Murphy"   # invented
        rows = m.parse(json.dumps(data).encode(), min_records=0)
        r = next(x for x in rows if x["medicine_name"] == data["data"][0]["name_of_medicine"])
        self.assertEqual((r["holder"], r["holder_status"]), ("", "withheld: holder name may be a person"))
        self.assertNotIn("Jane", json.dumps(rows))

    def test_veterinary_tagged_human_left_out(self):
        # EMA's 14 Dec 2026 report tagged a veterinary procedure (EMEA/V/C/004987) as category "Human"
        data = json.loads(self.raw)
        vet = next(x for x in data["data"] if x["category"] == "Veterinary")
        vet["category"] = "Human"
        rows = m.parse(json.dumps(data).encode(), min_records=0)
        self.assertEqual(len(rows), 3)
        self.assertFalse(any(r["ema_product_number"].startswith("EMEA/V/") for r in rows))
        self.assertTrue(m.is_veterinary({"ema_product_number": "EMEA/H/C/1",
                                         "medicine_url": "https://www.ema.europa.eu/en/medicines/veterinary/x"}))
        self.assertFalse(m.is_veterinary({"ema_product_number": "EMEA/H/C/006017",
                                          "medicine_url": "https://www.ema.europa.eu/en/medicines/human/variation/truqap"}))

    def test_bad_reply_refused(self):
        with self.assertRaises(RuntimeError):
            m.parse(b'{"meta": {}}', min_records=0)
        data = json.loads(self.raw)
        data["data"][0]["ema_product_number"] = ""
        with self.assertRaises(RuntimeError):
            m.parse(json.dumps(data).encode(), min_records=0)

    def test_short_reply_refused(self):
        with self.assertRaises(RuntimeError):
            m.parse(self.raw)


if __name__ == "__main__":
    unittest.main()
