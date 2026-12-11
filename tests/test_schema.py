"""ADS-1 schema module (airmed/schema.py) and the G1 part of `python -m airmed check`. Offline."""

import contextlib
import csv
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from airmed import cli, schema
from airmed.output import _cell
from airmed.schema import (ROW_ID, check_schema, croissant_type, csv_value, lei_valid, licence_id_problem,
                           public_schema, row_id, unsafe_list_items, validate_cell, validate_table)

PROFILE = "https://datapackage.org/profiles/2.0/tableschema.json"


def table(fields, **extra):
    return {"$schema": PROFILE, "fields": fields, "missingValues": [""], **extra}


class TestCellValidators(unittest.TestCase):
    def assertValid(self, field, *values):
        for v in values:
            self.assertIsNone(validate_cell(field, v), f"{field['type']}: {v!r} should be valid")

    def assertInvalid(self, field, *values, reason="type"):
        for v in values:
            self.assertEqual(validate_cell(field, v), reason, f"{field['type']}: {v!r} should fail with {reason}")

    def test_string_accepts_anything(self):
        self.assertValid({"name": "s", "type": "string"}, "x", "007", " ", "N/A", "a; b")

    def test_integer(self):
        f = {"name": "n", "type": "integer"}
        self.assertValid(f, "0", "7", "-12", "123456789012345678901234567890")
        self.assertInvalid(f, "1.0", "+3", "007", "1,000", "1e3", " 1", "x", "١٢")  # last: Arabic-Indic digits

    def test_number(self):
        f = {"name": "x", "type": "number"}
        self.assertValid(f, "0", "1.5", "-0.25", "3", "1e-05", "2.5E+10", "NaN", "INF", "-INF")
        self.assertInvalid(f, ".5", "1.", "1,5", "€3", "5%", "nan", "inf", "00.5", "1 000")

    def test_boolean_uses_declared_values(self):
        f = {"name": "b", "type": "boolean", "trueValues": ["yes"], "falseValues": ["no"]}
        self.assertValid(f, "yes", "no")
        self.assertInvalid(f, "True", "Yes", "1")
        default = {"name": "b", "type": "boolean"}  # Table Schema defaults when none are given
        self.assertValid(default, "true", "False", "1", "0")
        self.assertInvalid(default, "yes")

    def test_date(self):
        f = {"name": "d", "type": "date"}
        self.assertValid(f, "2026-12-06", "2024-02-29", "2000-02-29", "0001-01-01")
        self.assertInvalid(f, "2026-02-29", "1900-02-29", "2026-13-01", "2026-04-31", "2026-1-5", "06/12/2026",
                           "2026-12", "2026-12-06T10:00:00Z", "0000-01-01")

    def test_datetime_rfc3339(self):
        f = {"name": "t", "type": "datetime"}
        self.assertValid(f, "2026-11-20T05:46:20+00:00", "2026-11-20T05:46:20Z", "2026-11-20T05:46:20.123-05:30",
                         "2016-12-31T23:59:60Z")
        self.assertInvalid(f, "2026-11-20T05:46:20", "2026-11-20T05:46Z", "2026-11-20 05:46:20Z",
                           "2026-02-30T00:00:00Z", "2026-11-20T24:00:00Z", "2026-11-20")

    def test_year_and_yearmonth(self):
        self.assertValid({"name": "y", "type": "year"}, "2026", "1999")
        self.assertInvalid({"name": "y", "type": "year"}, "26", "2026.0", "2026-01", "20266")
        self.assertValid({"name": "m", "type": "yearmonth"}, "2026-01", "2026-12")
        self.assertInvalid({"name": "m", "type": "yearmonth"}, "2026-13", "2026-00", "2026M01", "2026-1", "2026")

    def test_list_items(self):
        f = {"name": "l", "type": "list", "delimiter": "; ", "itemType": "date"}
        self.assertValid(f, "2026-01-01", "2026-01-01; 2025-12-31")
        self.assertInvalid(f, "2026-01-01;2025-12-31", "2026-01-01; x", "2026-01-01; ")
        self.assertValid({"name": "l", "type": "list", "delimiter": "; ", "itemType": "string"}, "a", "a; b", "a;b")

    def test_format_uri(self):
        f = {"name": "u", "type": "string", "format": "uri"}
        self.assertValid(f, "https://example.org/a?b=1", "http://x.ie", "urn:isbn:0451450523")
        self.assertInvalid(f, "www.example.org", "https://example.org/a b", "/relative/path", reason="format")

    def test_pattern_matches_the_whole_value(self):
        f = {"name": "nct", "type": "string", "constraints": {"pattern": "NCT\\d{8}"}}
        self.assertValid(f, "NCT01234567")
        self.assertInvalid(f, "NCT012345678", "xNCT01234567", "NCT01234567\n", reason="pattern")
        anchored = {"name": "atc", "type": "string", "constraints": {"pattern": "^[A-Z](\\d{2}([A-Z]([A-Z](\\d{2})?)?)?)?$"}}
        self.assertValid(anchored, "N", "N02", "N02BE01")
        self.assertInvalid(anchored, "VO4D", "UNASSIGN", "n02", reason="pattern")

    def test_minimum_maximum(self):
        f = {"name": "n", "type": "integer", "constraints": {"minimum": 0, "maximum": 10}}
        self.assertValid(f, "0", "10")
        self.assertEqual(validate_cell(f, "-1"), "minimum")
        self.assertEqual(validate_cell(f, "11"), "maximum")
        self.assertEqual(validate_cell(f, "1.5"), "type")  # the type is checked first
        x = {"name": "x", "type": "number", "constraints": {"minimum": 0}}
        self.assertIsNone(validate_cell(x, "0.0"))
        self.assertEqual(validate_cell(x, "-0.5"), "minimum")
        d = {"name": "d", "type": "date", "constraints": {"minimum": "2000-01-01"}}
        self.assertIsNone(validate_cell(d, "2000-01-01"))
        self.assertEqual(validate_cell(d, "1999-12-31"), "minimum")

    def test_missing_values_and_required(self):
        f = {"name": "n", "type": "integer"}
        self.assertIsNone(validate_cell(f, ""))  # missing is an empty cell
        self.assertEqual(validate_cell(f, "N/A"), "type")
        req = {"name": "n", "type": "integer", "constraints": {"required": True}}
        self.assertEqual(validate_cell(req, ""), "required")
        legacy = {"name": "n", "type": "integer", "missingValues": ["", "N/A"], "x_airmid_placeholder_until": "2.0.0"}
        self.assertIsNone(validate_cell(legacy, "N/A"))
        self.assertIsNone(validate_cell(legacy, ""))
        legacy_req = dict(legacy, constraints={"required": True})
        self.assertEqual(validate_cell(legacy_req, "N/A"), "required")
        # a field-level list replaces the root list: without "" an empty cell is a value (and not an integer)
        self.assertEqual(validate_cell({"name": "n", "type": "integer", "missingValues": ["-"]}, ""), "type")
        # a code that looks like missing but means something (ClinicalTrials.gov phase NA) is an ordinary value
        coded = {"name": "phase", "type": "string", "constraints": {"required": True},
                 "x_missing_meaning": {"NA": "Not applicable"}}
        self.assertIsNone(validate_cell(coded, "NA"))


class TestValidateTable(unittest.TestCase):
    SCHEMA = table([
        {"name": "id", "type": "string", "constraints": {"required": True, "pattern": "^A\\d+$"}},
        {"name": "count", "type": "integer", "missingValues": ["", "N/A"], "x_airmid_placeholder_until": "2.0.0"},
        {"name": "tags", "type": "list", "delimiter": "; ", "itemType": "string"},
        {"name": "day", "type": "date"},
    ], primaryKey=["id"])
    HEADER = ["id", "count", "tags", "day"]

    def test_clean_table(self):
        rows = [["A1", "3", "x; y", "2026-01-01"], ["A2", "", "", ""], ["A3", "N/A", "z", "2026-02-28"]]
        r = validate_table(self.SCHEMA, self.HEADER, rows)
        self.assertTrue(r["header_ok"])
        self.assertEqual(r["rows"], 3)
        self.assertEqual(r["errors"], 0)
        self.assertEqual(r["rows_with_errors"], 0)
        self.assertEqual(r["pk"], {"fields": ["id"], "content_derived": False, "unique": True, "repeats": 0,
                                   "empty": 0, "examples": []})
        self.assertEqual(r["fields"]["count"]["missing"], 2)
        self.assertEqual(r["fields"]["count"]["placeholders"], {"N/A": 1})
        self.assertNotIn("placeholders", r["fields"]["day"])
        self.assertEqual(r["list_delimiter_unsafe"], {})
        self.assertEqual(r["exact_duplicates"]["count"], 0)

    def test_errors_and_examples(self):
        rows = [["A1", "3.5", "", "2026-02-30"], ["B2", "x", "", ""], ["A3", "x", "", ""], ["", "1", "", ""]]
        r = validate_table(self.SCHEMA, self.HEADER, rows)
        self.assertEqual(r["fields"]["count"]["errors"], 3)
        self.assertEqual(r["fields"]["count"]["examples"],  # distinct (value, reason) pairs only
                         [{"row": 1, "value": "3.5", "reason": "type"}, {"row": 2, "value": "x", "reason": "type"}])
        self.assertEqual(r["fields"]["day"]["examples"], [{"row": 1, "value": "2026-02-30", "reason": "type"}])
        self.assertEqual([e["reason"] for e in r["fields"]["id"]["examples"]], ["pattern", "required"])
        self.assertEqual(r["errors"], 6)
        self.assertEqual(r["rows_with_errors"], 4)
        self.assertFalse(r["pk"]["unique"])
        self.assertEqual(r["pk"]["empty"], 1)

    def test_examples_capped(self):
        rows = [[f"A{i}", f"bad{i}", "", ""] for i in range(20)]
        r = validate_table(self.SCHEMA, self.HEADER, rows, max_examples=5)
        self.assertEqual(r["fields"]["count"]["errors"], 20)
        self.assertEqual(len(r["fields"]["count"]["examples"]), 5)

    def test_pk_repeats_but_exact_duplicates_are_dropped_first(self):
        rows = [["A1", "1", "", ""], ["A1", "1", "", ""], ["A2", "1", "", ""], ["A1", "2", "", ""],
                ["A2", "5", "", ""]]
        r = validate_table(self.SCHEMA, self.HEADER, rows)
        self.assertEqual(r["exact_duplicates"], {"count": 1, "examples": [2], "kept": False})
        self.assertEqual(r["pk"]["repeats"], 2)
        self.assertFalse(r["pk"]["unique"])
        self.assertEqual(r["pk"]["examples"][0], {"row": 4, "key": ["A1"], "first_row": 1})
        self.assertEqual(r["pk"]["examples"][1], {"row": 5, "key": ["A2"], "first_row": 3})

    def test_composite_key(self):
        s = table([{"name": "country", "type": "string"}, {"name": "year", "type": "year"},
                   {"name": "value", "type": "number"}], primaryKey=["country", "year"])
        ok = validate_table(s, ["country", "year", "value"], [["IE", "2024", "1"], ["IE", "2025", "1"], ["FR", "2024", "1"]])
        self.assertTrue(ok["pk"]["unique"])
        bad = validate_table(s, ["country", "year", "value"], [["IE", "2024", "1"], ["IE", "2024", "2"]])
        self.assertEqual(bad["pk"]["repeats"], 1)

    def test_content_derived_key_and_natural_key(self):
        s = table([{"name": "country", "type": "string"}, {"name": "unit", "type": "string"},
                   {"name": "value", "type": "number"}], x_primary_key=ROW_ID, x_natural_key=["country", "unit"])
        rows = [["IE", "", "1"], ["IE", "", "1"], ["FR", "", "2"], ["IE", "", "3"]]
        r = validate_table(s, ["country", "unit", "value"], rows)
        self.assertEqual(r["exact_duplicates"]["count"], 1)
        self.assertEqual(r["pk"]["fields"], [ROW_ID])
        self.assertTrue(r["pk"]["content_derived"])
        self.assertTrue(r["pk"]["unique"])
        self.assertEqual(r["natural_key"]["repeats"], 1)  # row 4 repeats IE + empty unit with another value
        self.assertFalse(r["natural_key"]["unique"])

    def test_kept_exact_duplicates_are_validated_and_get_their_own_ids(self):
        # identical rows that are distinct records (privacy blanking): x_keep_exact_duplicates
        s = table([{"name": "office", "type": "string"}, {"name": "day", "type": "date"}], x_primary_key=ROW_ID,
                  x_keep_exact_duplicates="One row per letter; the recipient is blanked when it may be a person.")
        rows = [["CDER", "2025-09-09"], ["CDER", "2025-09-09"], ["CDER", "2025-09-09"], ["CBER", "bad"],
                ["CBER", "bad"]]
        r = validate_table(s, ["office", "day"], rows)
        self.assertEqual(r["exact_duplicates"], {"count": 3, "examples": [2, 3, 5], "kept": True})
        self.assertEqual(r["fields"]["day"]["errors"], 2)  # kept copies are validated too
        self.assertEqual(r["rows_with_errors"], 2)
        self.assertTrue(r["pk"]["unique"])
        ids = list(schema.row_ids(s, ["office", "day"], rows))
        self.assertEqual(len(set(ids)), 5)
        first = row_id({"office": "CDER", "day": "2025-09-09"})
        self.assertEqual(ids[:3], [first, row_id({"office": "CDER", "day": "2025-09-09"}, occurrence=2),
                                   row_id({"office": "CDER", "day": "2025-09-09"}, occurrence=3)])
        canonical = "2025-09-09\x1fCDER\x1f2"  # fields sorted by name (day, office), then U+001F and the copy number
        self.assertEqual(ids[1], hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16])
        # without the marker the copies are dropped and the ids are plain content hashes
        plain = table(s["fields"], x_primary_key=ROW_ID)
        self.assertEqual(validate_table(plain, ["office", "day"], rows)["rows_with_errors"], 1)
        self.assertEqual(list(schema.row_ids(plain, ["office", "day"], rows[:1] + rows[3:4])),
                         [first, row_id({"office": "CBER", "day": "bad"})])

    def test_row_id_exclude_leaves_file_level_columns_out(self):
        s = table([{"name": "cis", "type": "string"}, {"name": "source_updated", "type": "date"}],
                  x_primary_key=ROW_ID, x_row_id_exclude=["source_updated"])
        week1 = list(schema.row_ids(s, ["cis", "source_updated"], [["1", "2026-11-20"], ["2", "2026-11-20"]]))
        week2 = list(schema.row_ids(s, ["cis", "source_updated"], [["1", "2026-11-27"], ["2", "2026-11-27"]]))
        self.assertEqual(week1, week2)  # the file date changed, the rows did not: same ids
        self.assertEqual(week1[0], row_id({"cis": "1", "source_updated": "x"}, exclude=["source_updated"]))
        self.assertEqual(week1[0], row_id({"cis": "1"}))
        r = validate_table(s, ["cis", "source_updated"], [["1", "2026-11-20"], ["2", "2026-11-20"]])
        self.assertTrue(r["pk"]["unique"])
        # an excluded column that is not file-level makes two rows share an id: reported as a key repeat
        r = validate_table(s, ["cis", "source_updated"], [["1", "2026-11-20"], ["1", "2026-11-27"]])
        self.assertEqual(r["pk"]["repeats"], 1)
        self.assertFalse(r["pk"]["unique"])

    def test_published_row_id_column_is_checked_as_the_key(self):
        pub = table([{"name": "a", "type": "string"}, dict(schema.ROW_ID_FIELD)], primaryKey=[ROW_ID])
        rid = row_id({"a": "x"})
        r = validate_table(pub, ["a", ROW_ID], [["x", rid], ["y", rid]])
        self.assertEqual(r["pk"]["repeats"], 1)
        self.assertFalse(r["pk"]["content_derived"])
        self.assertEqual(r["fields"][ROW_ID]["errors"], 0)

    def test_header_problems_and_ragged_rows(self):
        r = validate_table(self.SCHEMA, ["id", "tags", "count", "extra"], [["A1", "", "1", "z"], ["A2", "", "1"]])
        self.assertFalse(r["header_ok"])
        self.assertEqual(r["header_problems"], {"missing": ["day"], "unexpected": ["extra"], "same_order": False})
        self.assertTrue(r["fields"]["day"]["absent"])
        self.assertEqual(r["ragged_rows"], {"count": 1, "examples": [{"row": 2, "cells": 3}]})
        self.assertEqual(r["fields"]["count"]["errors"], 0)  # columns found by name

    def test_list_delimiter_safety(self):
        # output._cell joins ["a;b", "c"] as "a;b; c": the CSV cannot be split back, the JSON copy is authoritative
        cells = [_cell(["a;b", "c"]), _cell(["x;", "y"]), _cell(["plain", "items"]), _cell(["one"]), ""]
        r = validate_table(self.SCHEMA, self.HEADER, [[f"A{i}", "", c, ""] for i, c in enumerate(cells)])
        self.assertEqual(r["list_delimiter_unsafe"]["tags"]["cells"], 2)
        self.assertEqual([e["row"] for e in r["list_delimiter_unsafe"]["tags"]["examples"]], [1, 2])
        self.assertEqual(r["errors"], 0)  # reported separately, not as type errors
        self.assertEqual(unsafe_list_items(["a;b", "c", "d; e"]), ["a;b", "d; e"])
        self.assertEqual(unsafe_list_items(["a", "b"]), [])

    def test_list_item_containing_the_delimiter_needs_the_json_copy(self):
        # "Mixed Flora; Infection" + "Sepsis" is written as "Mixed Flora; Infection; Sepsis": the CSV looks like
        # three clean items, so validate_table cannot see it; json_list_problems / validate_dataset can.
        records = [{"id": "A1", "tags": ["Mixed Flora; Infection", "Sepsis"]}, {"id": "A2", "tags": ["a;b"]},
                   {"id": "A3", "tags": ["fine", "items"]}, {"id": "A4", "tags": []}, {"id": "A5", "tags": None},
                   {"id": "A6", "tags": "one; string"}]
        rows = [[r["id"], "", csv_value(r["tags"]), ""] for r in records]
        csv_side = validate_table(self.SCHEMA, self.HEADER, rows)["list_delimiter_unsafe"]
        self.assertEqual(csv_side["tags"]["cells"], 1)  # only "a;b"
        js = schema.json_list_problems(self.SCHEMA, records)
        self.assertEqual(js["tags"]["cells"], 3)
        self.assertEqual(js["tags"]["examples"][0], {"row": 1, "items": ["Mixed Flora; Infection"]})
        self.assertEqual(js["tags"]["examples"][2], {"row": 6, "value": "one; string", "problem": "not a list"})
        self.assertEqual(schema.json_list_problems(self.SCHEMA, records[2:5]), {})
        with tempfile.TemporaryDirectory() as tmp:
            c, j = Path(tmp) / "t.csv", Path(tmp) / "t.json"
            with open(c, "w", encoding="utf-8", newline="") as f:
                csv.writer(f).writerows([self.HEADER] + rows)
            j.write_text(json.dumps({"count": len(records), "records": records}), encoding="utf-8")
            r = schema.validate_dataset(self.SCHEMA, c, j)
            self.assertEqual((r["list_check"], r["json_records"], r["list_delimiter_unsafe"]["tags"]["cells"]),
                             ("json", 6, 3))
            r = schema.validate_dataset(self.SCHEMA, c, Path(tmp) / "absent.json")
            self.assertEqual((r["list_check"], r["list_delimiter_unsafe"]["tags"]["cells"]), ("csv", 1))

    def test_generator_input_and_many_rows(self):
        s = table([{"name": "id", "type": "integer", "constraints": {"required": True, "minimum": 0}},
                   {"name": "d", "type": "date"}, {"name": "x", "type": "number"}], primaryKey=["id"])
        rows = ([str(i), f"2026-{1 + i % 12:02d}-{1 + i % 28:02d}", f"{i / 7:.4f}"] for i in range(30000))
        r = validate_table(s, ["id", "d", "x"], rows)
        self.assertEqual((r["rows"], r["errors"], r["pk"]["unique"]), (30000, 0, True))

    def test_validate_csv_reads_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "t.csv"
            with open(p, "w", encoding="utf-8", newline="") as f:
                w = csv.writer(f)
                w.writerow(self.HEADER)
                w.writerow(["A1", 3, _cell(["a", "b"]), "2026-01-01"])
                w.writerow(["A2", None, _cell(["multi\nline"]), ""])
            r = schema.validate_csv(self.SCHEMA, p)
        self.assertEqual((r["rows"], r["errors"], r["header_ok"]), (2, 0, True))


class TestRowId(unittest.TestCase):
    ROW = {"nct_id": "NCT01234567", "title": "A study", "phases": ["PHASE1", "PHASE2"], "enrollment": 120,
           "start_date": None, "is_oa": True}

    def test_known_value(self):
        # fields sorted by name: enrollment, is_oa, nct_id, phases, start_date, title; values as the CSV writes them
        canonical = "120\x1fTrue\x1fNCT01234567\x1fPHASE1; PHASE2\x1f\x1fA study"
        self.assertEqual(row_id(self.ROW), hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16])
        self.assertEqual(row_id(self.ROW), "07c50830ac162fc4")

    def test_stable(self):
        shuffled = dict(reversed(list(self.ROW.items())))
        as_csv = {k: csv_value(v) for k, v in self.ROW.items()}
        self.assertEqual(row_id(shuffled), row_id(self.ROW))
        self.assertEqual(row_id(as_csv), row_id(self.ROW))  # JSON values and CSV strings give the same id
        self.assertEqual(len(row_id(self.ROW)), 16)
        self.assertNotEqual(row_id(dict(self.ROW, title="A study.")), row_id(self.ROW))
        self.assertRegex(row_id({"a": ""}), "^[0-9a-f]{16}$")

    def test_csv_value_matches_the_csv_writer(self):
        values = [None, "x", 3, 2.5, 1e-05, True, ["a", 1, None], [], "é; ü"]
        buf = io.StringIO()
        csv.writer(buf).writerow([_cell(v) for v in values])
        written = next(csv.reader(io.StringIO(buf.getvalue())))
        self.assertEqual(written, [csv_value(v) for v in values])


class TestLei(unittest.TestCase):
    def test_valid(self):
        self.assertTrue(lei_valid("5493001KJTIIGC8Y1R12"))  # Bloomberg Finance L.P.

    def test_invalid(self):
        self.assertFalse(lei_valid("5493001KJTIIGC8Y1R13"))  # check digits wrong
        self.assertFalse(lei_valid("5493001KJTIIGC8Y1R21"))  # transposed check digits
        self.assertFalse(lei_valid("5493001kjtiigc8y1r12"))  # lower case
        self.assertFalse(lei_valid("5493001KJTIIGC8Y1R1"))   # 19 characters
        self.assertFalse(lei_valid("5493001KJTIIGC8Y1RAB"))  # check digits must be digits
        self.assertFalse(lei_valid(None))
        self.assertFalse(lei_valid(""))


class TestCroissantType(unittest.TestCase):
    def test_mapping(self):
        expected = {"string": "sc:Text", "integer": "sc:Integer", "number": "sc:Float", "boolean": "sc:Boolean",
                    "date": "sc:Date", "datetime": "sc:DateTime", "year": "sc:Date", "yearmonth": "sc:Date",
                    "list": "sc:Text"}
        for t, c in expected.items():
            self.assertEqual(croissant_type({"name": "f", "type": t}), c, t)
            self.assertEqual(croissant_type(t), c, t)
        self.assertEqual(croissant_type({"name": "u", "type": "string", "format": "uri"}), "sc:URL")
        with self.assertRaises(ValueError):
            croissant_type({"name": "t", "type": "time"})


class TestLoadAndPublish(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        s = table([
            {"name": "code", "type": "string", "description": "from the schema", "x_reviewed": True},
            {"name": "holder", "type": "string", "description": "schema text", "x_entity": "organisation"},
            {"name": "value", "type": "number", "x_unit": "{count}"},
        ], x_primary_key=ROW_ID, x_natural_key=["code"], x_inference={"records": 3}, x_review={"code": ["x"]},
            x_decisions=["kept"])
        (self.dir / "demo.json").write_text(json.dumps(s, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        keyed = table([{"name": "code", "type": "string"}], primaryKey=["code"])
        (self.dir / "keyed.json").write_text(json.dumps(keyed), encoding="utf-8")
        self.sources = {"demo": {"field_docs": {"holder": "Marketing authorisation holder", "value": "Units sold"}},
                        "keyed": {}}

    def tearDown(self):
        self.tmp.cleanup()

    def test_load_schema_merges_field_docs(self):
        s = schema.load_schema("demo", self.dir, self.sources)
        f = {x["name"]: x for x in s["fields"]}
        self.assertEqual(f["code"]["description"], "from the schema")       # fallback: no field_docs entry
        self.assertEqual(f["holder"]["description"], "Marketing authorisation holder")  # field_docs wins
        self.assertEqual(f["value"]["description"], "Units sold")
        self.assertEqual(list(f["value"])[:2], ["name", "description"])
        self.assertIn("x_review", s)  # internal keys stay in the loaded form

    def test_load_schema_patched_folder(self):
        with mock.patch.object(schema, "SCHEMA_DIR", self.dir):
            self.assertEqual(schema.load_schema("keyed", sources={})["primaryKey"], ["code"])
        from airmed import registry
        with mock.patch.object(schema, "SCHEMA_DIR", self.dir):
            self.assertEqual(registry.load_schema("keyed")["fields"][0]["name"], "code")

    def test_public_schema(self):
        p = public_schema("demo", [{"name": "holder_org_group", "type": "string", "x_reviewed": True}],
                          self.dir, self.sources)
        text = json.dumps(p)
        for k in ("x_review", "x_inference", "x_reviewed", "x_decisions", "x_primary_key"):
            self.assertNotIn(f'"{k}"', text)
        self.assertEqual([f["name"] for f in p["fields"]], ["code", "holder", "value", "holder_org_group", ROW_ID])
        self.assertEqual(p["primaryKey"], [ROW_ID])
        self.assertEqual(p["x_natural_key"], ["code"])
        self.assertEqual(p["fields"][1]["x_entity"], "organisation")
        self.assertEqual(p["fields"][-1]["constraints"], {"required": True, "pattern": "[0-9a-f]{16}"})
        self.assertEqual(list(p)[:4], ["$schema", "fields", "missingValues", "primaryKey"])
        # the caller may place airmid_row_id itself; it is then not added twice
        q = public_schema("demo", [dict(schema.ROW_ID_FIELD), "holder_org_group"], self.dir, self.sources)
        self.assertEqual([f["name"] for f in q["fields"]][-2:], [ROW_ID, "holder_org_group"])
        with self.assertRaises(ValueError):
            public_schema("demo", ["code"], self.dir, self.sources)
        k = public_schema("keyed", (), self.dir, self.sources)
        self.assertEqual((k["primaryKey"], [f["name"] for f in k["fields"]]), (["code"], ["code"]))
        self.assertEqual(check_schema({**k, "primaryKey": ["code"]}, ["code"]), [])

    def test_public_row_id_field_states_the_dataset_rules(self):
        s = table([{"name": "code", "type": "string"}, {"name": "source_updated", "type": "date"}],
                  x_primary_key=ROW_ID, x_row_id_exclude=["source_updated"], x_keep_exact_duplicates="why")
        (self.dir / "rules.json").write_text(json.dumps(s), encoding="utf-8")
        p = public_schema("rules", (), self.dir, {})
        desc = p["fields"][-1]["description"]
        self.assertTrue(desc.startswith(schema.ROW_ID_FIELD["description"]))
        self.assertIn("Left out of the canonical row: source_updated", desc)
        self.assertIn("n-th copy", desc)
        self.assertEqual((p["x_row_id_exclude"], p["x_keep_exact_duplicates"]), (["source_updated"], "why"))
        self.assertEqual(public_schema("rules", ["holder_org_group", ROW_ID], self.dir, {})["fields"][-1]["description"],
                         desc)  # a bare "airmid_row_id" in extra_fields gets the full field
        plain = public_schema("demo", (), self.dir, self.sources)["fields"][-1]
        self.assertEqual(plain, schema.ROW_ID_FIELD)


class TestCheckSchema(unittest.TestCase):
    GOOD = table([
        {"name": "id", "type": "string", "constraints": {"required": True, "pattern": "\\d+"}},
        {"name": "n", "type": "integer", "constraints": {"minimum": 0}},
        {"name": "flag", "type": "boolean", "trueValues": ["True"], "falseValues": ["False"]},
        {"name": "items", "type": "list", "delimiter": "; ", "itemType": "string"},
        {"name": "url", "type": "string", "format": "uri"},
        {"name": "status", "type": "string", "missingValues": ["", "N/A"], "x_airmid_placeholder_until": "2.0.0"},
    ], primaryKey=["id"])
    NAMES = ["id", "n", "flag", "items", "url", "status"]

    def problems(self, **changes):
        s = json.loads(json.dumps(self.GOOD))
        fields = {f["name"]: f for f in s["fields"]}
        for name, patch in changes.items():
            if name in fields:
                fields[name].clear()
                fields[name].update(patch)
            else:
                s[name] = patch
        return check_schema(s, self.NAMES)

    def test_good(self):
        self.assertEqual(check_schema(self.GOOD, self.NAMES), [])

    def test_field_names_and_order(self):
        p = check_schema(self.GOOD, ["n", "id", "flag", "items", "url", "status"])
        self.assertEqual(len(p), 1)
        self.assertIn("not in the collector's FIELDS order", p[0])
        p = check_schema(self.GOOD, self.NAMES + ["extra"])
        self.assertIn("missing ['extra']", p[0])

    def test_types_and_patterns(self):
        self.assertIn("type 'text' is not allowed", self.problems(n={"name": "n", "type": "text"})[0])
        self.assertIn("does not compile", self.problems(id={"name": "id", "type": "string",
                                                            "constraints": {"pattern": "([A-Z"}})[0])
        self.assertIn("pattern is only allowed on string",
                      self.problems(n={"name": "n", "type": "integer", "constraints": {"pattern": "\\d"}})[0])
        self.assertIn("enum is not allowed",
                      self.problems(id={"name": "id", "type": "string", "constraints": {"enum": ["a"]}})[0])
        self.assertIn("list delimiter", self.problems(items={"name": "items", "type": "list", "delimiter": ";",
                                                             "itemType": "string"})[0])
        self.assertIn("itemType", self.problems(items={"name": "items", "type": "list", "delimiter": "; ",
                                                       "itemType": "year"})[0])
        self.assertIn("trueValues", self.problems(flag={"name": "flag", "type": "boolean"})[0])
        self.assertIn("format", self.problems(url={"name": "url", "type": "string", "format": "email"})[0])
        self.assertIn("minimum must be an integer",
                      self.problems(n={"name": "n", "type": "integer", "constraints": {"minimum": "0"}})[0])
        self.assertIn('includes ""', "\n".join(self.problems(status={"name": "status", "type": "string",
                                                                     "missingValues": ["N/A"],
                                                                     "x_airmid_placeholder_until": "2.0.0"})))

    def test_unknown_keys_and_extension_values(self):
        def one(problems, text):
            self.assertEqual(len(problems), 1, problems)
            self.assertIn(text, problems[0])
        one(self.problems(id={"name": "id", "type": "string", "contraints": {"required": True}}),
            "unknown key 'contraints'")
        one(self.problems(x_primry_key=ROW_ID), "unknown root key 'x_primry_key'")
        one(self.problems(uniqueKeys=[["id"]]), "'uniqueKeys' is not used")
        one(self.problems(id={"name": "id", "type": "string", "categories": ["a"]}), "categories is not allowed")
        one(self.problems(id={"name": "id", "type": "string", "enum": ["a"]}), "enum is not allowed")
        one(self.problems(id={"name": "id", "type": "string", "x_entity": "organization"}), "x_entity must be one of")
        one(self.problems(n={"name": "n", "type": "integer", "x_entity": "organisation"}), "x_entity is for string")
        one(self.problems(n={"name": "n", "type": "number", "x_currency": "euro"}), "3-letter ISO 4217")
        one(self.problems(id={"name": "id", "type": "string", "x_currency": "EUR"}), "x_currency is for integer")
        one(self.problems(id={"name": "id", "type": "string", "x_unit": "{count}"}), "x_unit is for integer")
        one(self.problems(n={"name": "n", "type": "integer", "x_unit": ""}), "x_unit must be a UCUM code")
        one(self.problems(id={"name": "id", "type": "string", "x_vocabulary": ""}), "x_vocabulary must be")
        one(self.problems(id={"name": "id", "type": "string", "x_missing_meaning": ["NA"]}),
            "x_missing_meaning must be an object")
        one(self.problems(status={"name": "status", "type": "string", "missingValues": ["", "N/A"]}),
            "needs x_airmid_placeholder_until")
        one(self.problems(status={"name": "status", "type": "string", "x_airmid_placeholder_until": "2.0.0"}),
            "without field missingValues")
        one(self.problems(status={"name": "status", "type": "string", "missingValues": ["", "N/A"],
                                  "x_airmid_placeholder_until": "soon"}), "must be a version")
        one(self.problems(status={"name": "status", "type": "string", "missingValues": ["", "NA"],
                                  "x_airmid_placeholder_until": "2.0.0", "x_missing_meaning": {"NA": "n/a"}}),
            "cannot be both missing")
        one(self.problems(id={"name": "id", "type": "string", "x_review": ["check"]}), "x_review flags are left")
        one(self.problems(x_review={"id": ["check"]}), "x_review flags are left")
        one(self.problems(id={"name": "id", "type": "string", "x_reviewed": "yes"}), "x_reviewed must be true")
        one(self.problems(id={"name": "id", "type": "string", "description": " "}), "description must be")
        one(self.problems(id={"name": "id", "type": "string", "delimiter": "; "}), "only for list fields")
        one(self.problems(id={"name": "id", "type": "string", "trueValues": ["y"]}), "only for boolean fields")
        p = check_schema(table([{"name": "Bad-Name", "type": "string"}], x_primary_key=ROW_ID), ["Bad-Name"])
        one(p, "snake_case")
        # the extension keys of the conventions pass
        ok = {"name": "n", "type": "number", "x_unit": "kg", "x_currency": "EUR", "x_reviewed": True,
              "description": "Weight", "x_missing_meaning": {"-": "all"}}
        self.assertEqual(self.problems(n=ok), [])

    def test_patterns_are_xml_schema_style(self):
        for pattern in ("^\\d+$", "^\\d+", "\\d+$"):
            p = self.problems(id={"name": "id", "type": "string", "constraints": {"pattern": pattern}})
            self.assertEqual(len(p), 1, pattern)
            self.assertIn("must not use ^ or $ anchors", p[0])
        self.assertIn("(?...) group", self.problems(id={"name": "id", "type": "string",
                                                        "constraints": {"pattern": "(?:a|b)\\d"}})[0])
        self.assertEqual(self.problems(id={"name": "id", "type": "string", "constraints": {"pattern": "US\\$"}}), [])

    def test_kept_duplicates_and_row_id_exclude(self):
        s = json.loads(json.dumps(self.GOOD))
        del s["primaryKey"]
        s["x_primary_key"] = ROW_ID
        self.assertEqual(check_schema({**s, "x_keep_exact_duplicates": "one row per letter",
                                       "x_row_id_exclude": ["status"]}, self.NAMES), [])
        self.assertIn("only used with x_primary_key",
                      check_schema({**self.GOOD, "x_keep_exact_duplicates": "why"}, self.NAMES)[0])
        self.assertIn("must say why", check_schema({**s, "x_keep_exact_duplicates": ""}, self.NAMES)[0])
        self.assertIn("x_natural_key cannot be unique",
                      check_schema({**s, "x_keep_exact_duplicates": "why", "x_natural_key": ["id"]}, self.NAMES)[0])
        self.assertIn("x_row_id_exclude fields not in the schema: ['nope']",
                      check_schema({**s, "x_row_id_exclude": ["nope"]}, self.NAMES)[0])
        self.assertIn("non-empty list", check_schema({**s, "x_row_id_exclude": []}, self.NAMES)[0])
        self.assertIn("leaves no field", check_schema({**s, "x_row_id_exclude": self.NAMES}, self.NAMES)[0])
        self.assertIn("only used with x_primary_key",
                      check_schema({**self.GOOD, "x_row_id_exclude": ["status"]}, self.NAMES)[0])

    def test_keys(self):
        self.assertIn("primaryKey fields not in the schema: ['nope']", self.problems(primaryKey=["nope"])[0])
        s = dict(self.GOOD)
        del s["primaryKey"]
        self.assertIn("exactly one", check_schema(s, self.NAMES)[0])
        self.assertEqual(check_schema({**s, "x_primary_key": ROW_ID, "x_natural_key": ["id", "n"]}, self.NAMES), [])
        self.assertIn('may only be "airmid_row_id"', check_schema({**s, "x_primary_key": "row_number"}, self.NAMES)[0])
        self.assertIn("x_natural_key fields not in the schema",
                      check_schema({**s, "x_primary_key": ROW_ID, "x_natural_key": ["zz"]}, self.NAMES)[0])
        self.assertIn("exactly one", check_schema({**self.GOOD, "x_primary_key": ROW_ID}, self.NAMES)[0])
        self.assertIn("$schema", self.problems(**{"$schema": "https://specs.frictionlessdata.io/schemas/table-schema.json"})[0])


class TestLicenceId(unittest.TestCase):
    REFS = {"LicenseRef-airmid-ema-legal-notice": {"name": "EMA legal notice"}}

    def test_spdx_and_refs(self):
        for good in ("CC-BY-4.0", "CC0-1.0", "ODbL-1.0", "OGL-UK-3.0", "OGL-Canada-2.0", "etalab-2.0", "NLOD-2.0",
                     "LicenseRef-airmid-ema-legal-notice", "CC0-1.0 AND CC-BY-4.0"):
            self.assertIsNone(licence_id_problem(good, self.REFS), good)

    def test_problems(self):
        self.assertIn("no licence_id", licence_id_problem(None, self.REFS))
        self.assertIn("no licence_id", licence_id_problem("", self.REFS))
        self.assertIn("not an allowed SPDX id", licence_id_problem("cc-by-4.0", self.REFS))
        self.assertIn("not an allowed SPDX id", licence_id_problem("CC BY 4.0", self.REFS))
        self.assertIn("not an allowed SPDX id", licence_id_problem("MIT", self.REFS))
        self.assertIn("no entry in the registry licence_refs",
                      licence_id_problem("LicenseRef-airmid-us-public-domain", self.REFS))
        self.assertIn("LicenseRef-airmid-<slug>", licence_id_problem("LicenseRef-other", self.REFS))
        self.assertIn("not an allowed SPDX id", licence_id_problem("CC0-1.0 AND Unknown-1.0", self.REFS))


class TestG1Check(unittest.TestCase):
    """`python -m airmed check` on a tiny registry, schema folder and collector set (not the real registry)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.schemas = root / "schemas"
        self.schemas.mkdir()
        base = {"status": "approved", "name": "n", "publisher": "p", "endpoint": "https://example.org/api",
                "licence": "CC BY 4.0", "licence_url": "https://creativecommons.org/licenses/by/4.0/",
                "attribution": "Source: p", "field_docs": {}}
        self.registry = {
            "sources": {
                "good_one": {**base, "fields_kept": ["code", "value"], "licence_id": "CC-BY-4.0"},
                "custom_lic": {**base, "fields_kept": ["code"], "licence_id": "LicenseRef-airmid-terms"},
                "held_one": {**base, "status": "pending", "reason": "Held: waiting", "fields_kept": ["code"]},
            },
            "licence_refs": {"LicenseRef-airmid-terms": {"name": "Publisher terms", "path": "https://example.org/terms"}},
        }
        self.collectors = {
            "good_one": SimpleNamespace(FIELDS=["code", "value"]),
            "custom_lic": SimpleNamespace(FIELDS=["code"]),
            "held_one": SimpleNamespace(FIELDS=["code"]),
        }
        self.write_schema("good_one", table([{"name": "code", "type": "string", "constraints": {"required": True}},
                                             {"name": "value", "type": "number"}], primaryKey=["code"]))
        self.write_schema("custom_lic", table([{"name": "code", "type": "string"}], x_primary_key=ROW_ID))
        self.reg_path = root / "registry.json"

    def tearDown(self):
        self.tmp.cleanup()

    def write_schema(self, key, s):
        (self.schemas / f"{key}.json").write_text(json.dumps(s, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    def run_check(self):
        self.reg_path.write_text(json.dumps(self.registry), encoding="utf-8")
        out = io.StringIO()
        with mock.patch.object(schema, "SCHEMA_DIR", self.schemas), contextlib.redirect_stdout(out):
            rc = cli.check(registry_path=self.reg_path, collectors=self.collectors)
        return rc, out.getvalue()

    def test_passes(self):
        rc, out = self.run_check()
        self.assertEqual(rc, 0, out)
        self.assertIn("ok    good_one", out)
        self.assertIn("ok    custom_lic", out)
        self.assertIn("held  held_one: Held: waiting", out)  # held sources need no schema yet

    def test_missing_schema(self):
        (self.schemas / "custom_lic.json").unlink()
        rc, out = self.run_check()
        self.assertEqual(rc, 1)
        self.assertIn("FAIL  custom_lic: no schema file sources/schemas/custom_lic.json", out)
        self.assertIn("ok    good_one", out)

    def test_each_problem_has_its_own_line(self):
        self.write_schema("good_one", table([{"name": "value", "type": "decimal"},
                                             {"name": "code", "type": "string", "constraints": {"pattern": "[a-"}}],
                                            primaryKey=["id"]))
        self.registry["sources"]["good_one"]["licence_id"] = "CC BY 4.0"
        rc, out = self.run_check()
        self.assertEqual(rc, 1)
        fails = [line for line in out.splitlines() if line.startswith("FAIL  good_one: ")]
        self.assertEqual(len(fails), 5, out)
        joined = "\n".join(fails)
        for text in ("not in the collector's FIELDS order", "type 'decimal' is not allowed", "does not compile",
                     "primaryKey fields not in the schema: ['id']", "licence_id 'CC BY 4.0'"):
            self.assertIn(text, joined)

    def test_licence_ref_needs_an_entry(self):
        self.registry["licence_refs"] = {}
        rc, out = self.run_check()
        self.assertEqual(rc, 1)
        self.assertIn("FAIL  custom_lic: licence_id 'LicenseRef-airmid-terms' has no entry", out)

    def test_missing_licence_id(self):
        del self.registry["sources"]["good_one"]["licence_id"]
        rc, out = self.run_check()
        self.assertEqual(rc, 1)
        self.assertIn("FAIL  good_one: registry entry has no licence_id", out)

    def test_bad_json_and_wrong_fields(self):
        (self.schemas / "custom_lic.json").write_text("{not json", encoding="utf-8")
        self.collectors["good_one"] = SimpleNamespace(FIELDS=["code", "value"])
        self.write_schema("good_one", table([{"name": "code", "type": "string"}], primaryKey=["code"]))
        rc, out = self.run_check()
        self.assertEqual(rc, 1)
        self.assertIn("FAIL  custom_lic: schema file sources/schemas/custom_lic.json does not parse", out)
        self.assertIn("FAIL  good_one: schema: field names differ from the collector's FIELDS: missing ['value']", out)

    def test_approved_source_without_collector(self):
        del self.collectors["custom_lic"]
        rc, out = self.run_check()
        self.assertEqual(rc, 1)
        self.assertIn("FAIL  custom_lic: approved in the registry but there is no collector", out)

    def test_schema_without_collector(self):
        self.write_schema("left_over", table([{"name": "code", "type": "string"}], primaryKey=["code"]))
        rc, out = self.run_check()
        self.assertEqual(rc, 1)
        self.assertIn("FAIL  left_over: schema file sources/schemas/left_over.json has no collector", out)

    def test_held_source_schema_is_checked_when_present(self):
        self.write_schema("held_one", table([{"name": "code", "type": "text"}], primaryKey=["code"]))
        rc, out = self.run_check()
        self.assertEqual(rc, 1)
        self.assertIn("FAIL  held_one: schema: field 'code': type 'text' is not allowed", out)
        self.write_schema("held_one", table([{"name": "code", "type": "string"}], primaryKey=["code"]))
        rc, out = self.run_check()
        self.assertEqual(rc, 0, out)
        self.assertIn("held  held_one: Held: waiting", out)

    def test_approved_source_needs_licence_id_and_schema(self):
        from airmed.registry import approved_source
        self.reg_path.write_text(json.dumps(self.registry), encoding="utf-8")
        self.assertEqual(approved_source("good_one", self.reg_path, self.schemas)["licence_id"], "CC-BY-4.0")
        with self.assertRaisesRegex(cli.SourceNotApproved, "good_one: no schema file sources/schemas/good_one.json"):
            approved_source("good_one", self.reg_path, Path(self.tmp.name))
        del self.registry["sources"]["good_one"]["licence_id"]
        self.reg_path.write_text(json.dumps(self.registry), encoding="utf-8")
        with self.assertRaisesRegex(cli.SourceNotApproved, "missing 'licence_id'"):
            approved_source("good_one", self.reg_path, self.schemas)
        # check() reports both problems itself, one line each, and does not stop at the first
        self.assertEqual(approved_source("good_one", self.reg_path, Path(self.tmp.name), ads1_checks=False)["name"], "n")
        with self.assertRaisesRegex(cli.SourceNotApproved, "status is 'pending'"):
            approved_source("held_one", self.reg_path, self.schemas)

    def test_schema_dir_argument(self):
        other = Path(self.tmp.name) / "elsewhere"
        other.mkdir()
        self.reg_path.write_text(json.dumps(self.registry), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = cli.check(registry_path=self.reg_path, schema_dir=other, collectors=self.collectors)
        self.assertEqual(rc, 1)
        self.assertIn("no schema file", out.getvalue())


class TestRealSchemas(unittest.TestCase):
    """The schema files in the repo pass the structural part of G1 (licence ids are checked by `check`)."""

    def test_every_schema_file_is_well_formed(self):
        from airmed.collectors import ALL
        for key, mod in ALL.items():  # held sources too: ADS-1 phase A writes their schemas as well
            self.assertEqual(schema.schema_problems(key, mod.FIELDS), [], key)
        # plus the derived dataset org_groups (ADS-1 phase E: built by the release, no collector)
        from airmed.orgs import GROUP_FIELDS, ORG_KEY
        self.assertEqual(schema.schema_problems(ORG_KEY, GROUP_FIELDS), [])
        self.assertEqual(sorted(schema.schema_keys()), sorted(list(ALL) + [ORG_KEY]))

    def test_kept_duplicates_and_row_id_exclusions(self):
        keep = {k for k in schema.schema_keys() if schema.read_schema_file(k).get("x_keep_exact_duplicates")}
        self.assertEqual(keep, {"fda_warning_letters", "etenders_health_awards"})
        exclude = {k: schema.read_schema_file(k).get("x_row_id_exclude") for k in schema.schema_keys()}
        self.assertEqual({k: v for k, v in exclude.items() if v}, {
            "fr_bdpm_compositions": ["source_updated"], "fr_bdpm_has_opinions": ["source_updated"],
            "fr_bdpm_availability": ["source_updated"],
            "fr_bdpm_medicines": ["specialities_file_updated", "presentations_file_updated"],
            "faers_counts": ["source_last_updated"], "fi_fimea_medicines": ["register_date"]})


if __name__ == "__main__":
    unittest.main()
