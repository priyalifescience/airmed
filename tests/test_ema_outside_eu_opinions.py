"""Offline test for the EMA opinions-for-use-outside-the-EU (EU-M4all) parser (fixture: EMA's XLSX export of
25 Nov 2026 trimmed to its title rows, header and 4 real opinions; the EMA logo image was removed)."""

import json
import unittest
from pathlib import Path

from airmed.collectors import ema_outside_eu_opinions as m
from airmed.privacy import check_fields, clean_record

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = Path(__file__).parent / "fixtures" / "ema_outside_eu_opinions.xlsx"


def registry_entry(key):
    pending = ROOT / "sources" / "pending" / f"{key}.json"
    if pending.exists():
        return json.loads(pending.read_text(encoding="utf-8"))
    return json.loads((ROOT / "sources" / "registry.json").read_text(encoding="utf-8"))["sources"][key]


class TestEmaOutsideEuOpinions(unittest.TestCase):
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
        self.assertEqual(len(self.rows), 4)
        for r in self.rows:
            self.assertEqual(list(r), m.FIELDS)
            self.assertEqual(clean_record(dict(r), {}), r)
        keys = [(r["opinion_number"], r["url"]) for r in self.rows]
        self.assertEqual(keys, sorted(keys))
        self.assertNotIn("indication", json.dumps(m.FIELDS))           # product information text is not kept

    def test_irish_holder(self):
        r = self.by["Lenacapavir Gilead"]
        self.assertEqual((r["opinion_number"], r["holder"], r["atc_code"]),
                         ("EMEA/H/W/006659", "Gilead Sciences Ireland Unlimited Company", "J05AX31"))
        self.assertEqual((r["opinion_date"], r["outcome_date"]), ("2025-07-24", ""))
        self.assertEqual(r["therapeutic_area"], ["HIV Infections", "HIV-1"])

    def test_values(self):
        r = self.by["Mosquirix"]
        self.assertEqual((r["holder"], r["holder_status"]), ("", ""))   # EMA gives no holder for this opinion
        self.assertEqual((r["pharmacotherapeutic_group"], r["outcome_date"]), ("Malaria vaccines", "2026-10-01"))
        r = self.by["Globorix"]
        self.assertEqual((r["opinion_status"], r["opinion_date"], r["last_updated"]),
                         ("Withdrawn application", "", ""))

    def test_bad_reply_refused(self):
        with self.assertRaises(RuntimeError):
            m.parse(b"not a workbook", min_records=0)

    def test_short_reply_refused(self):
        with self.assertRaises(RuntimeError):
            m.parse(self.raw)


if __name__ == "__main__":
    unittest.main()
