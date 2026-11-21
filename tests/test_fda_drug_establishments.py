"""Offline test for the FDA DECRS parser (fixture: 7 real establishment rows from the 20 Nov 2026 file with every
contact and agent column replaced by REDACTED, plus one invented row with person-like names)."""

import io
import unittest
import zipfile
from pathlib import Path

from airmed.collectors import fda_drug_establishments as m
from airmed.privacy import check_fields, clean_record

FIXTURE = Path(__file__).parent / "fixtures" / "fda_drug_establishments.zip"


def rezip(text: str) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("drls_reg.txt", text.encode("cp1252"))
    return b.getvalue()


class TestFdaDrugEstablishments(unittest.TestCase):
    def setUp(self):
        self.raw = FIXTURE.read_bytes()
        self.text = zipfile.ZipFile(io.BytesIO(self.raw)).read("drls_reg.txt").decode("cp1252")
        self.rows = m.parse(self.raw, min_rows=0)

    def test_shape(self):
        check_fields(m.FIELDS)
        self.assertEqual(len(self.rows), 8)
        for r in self.rows:
            self.assertEqual(list(r), m.FIELDS)
            clean_record(dict(r), {})
        keys = [(r["country_code"], r["fei_number"], r["duns_number"]) for r in self.rows]
        self.assertEqual(keys, sorted(keys))

    def test_no_contact_columns(self):
        for r in self.rows:
            self.assertNotIn("REDACTED", " ".join(r.values()))

    def test_irish_site(self):
        (r,) = [x for x in self.rows if x["fei_number"] == "0000000405"]
        self.assertEqual((r["firm_name"], r["country_code"], r["country"]),
                         ("VANTIVE MANUFACTURING LIMITED", "IRL", "Ireland"))
        self.assertEqual(r["registration_expiry"], "2026-12-31")
        self.assertIn("API MANUFACTURE", r["operations"])
        self.assertEqual(sum(1 for x in self.rows if x["country_code"] == "IRL"), 4)

    def test_comma_country_name(self):
        (r,) = [x for x in self.rows if x["country_code"] == "KOR"]
        self.assertEqual(r["country"], "Korea, South")

    def test_person_like_names_withheld(self):
        (r,) = [x for x in self.rows if x["fei_number"] == "9999999999"]
        self.assertEqual((r["firm_name"], r["registrant_name"], r["site_location"]), ("", "", ""))
        self.assertEqual(r["name_status"], "withheld: firm and registrant name may be a person")
        self.assertEqual(r["registrant_duns"], "999999998")
        self.assertTrue(m.looks_personal("Jane Example"))
        self.assertFalse(m.looks_personal("Allergan Pharmaceuticals Ireland"))
        self.assertFalse(m.looks_personal("Tyson Foods, Inc"))

    def test_header_change_refused(self):
        with self.assertRaises(RuntimeError):
            m.parse(rezip(self.text.replace("OPERATIONS", "OPS", 1)), min_rows=0)

    def test_short_line_refused(self):
        lines = self.text.splitlines()
        lines[2] = "\t".join(lines[2].split("\t")[:5])
        with self.assertRaises(RuntimeError):
            m.parse(rezip("\r\n".join(lines)), min_rows=0)

    def test_short_reply_refused(self):
        with self.assertRaises(RuntimeError):
            m.parse(self.raw)
