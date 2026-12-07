"""ADS-1 phase B: the typed release (airmed/release.py, airmed/output.py). Offline, on the fixture release built from
tests/fixtures/release_sample.json (tests/make_fixture_release.py).

Covered: exact duplicate rows dropped (and kept where the schema says so), the airmid_row_id column, the G2 gate's
0.1% refuse/warn threshold (type errors, key repeats, new placeholders), the CSV/JSON agreement check, the per-dataset
Data Package v2 and schema.json, the root datapackage.json, catalog.json backward compatibility (every key the 1.8
catalog had is still there) and its ADS-1 additions, and metadata regenerated from the current schema at release
time."""

import copy
import hashlib
import importlib.util
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path

from airmed import __version__
from airmed.collectors import ALL
from airmed.output import (CSV_DIALECT, data_version, licence_entry, licence_metadata, licence_tokens,
                           source_file_date, write_dataset)
from airmed.registry import approved_source, held_sources, licence_refs, load_registry
from airmed.release import G2_MAX_ERROR_RATIO, ReleaseRefused, build, g2_check
from airmed.schema import (ROW_ID, SCHEMA_DIR, SPDX_ALLOWED, SPDX_TITLES, TYPES, copies_disagree, exact_duplicate_rows,
                           load_schema, public_schema, row_ids, temporal)

HERE = Path(__file__).resolve().parent
CONCEPT_DOI_URL = "https://doi.org/10.5281/zenodo.23336432"
DP_PROFILE = "https://datapackage.org/profiles/2.0/datapackage.json"
TS_PROFILE = "https://datapackage.org/profiles/2.0/tableschema.json"

# catalog.json as released up to 1.8.1 (read by the website's /airmed page, dcat.py, kaggle_kit.py, data_archive.py,
# search_index.py, link_medicines.py, assistant.py and the trend tools): these keys must all stay.
OLD_TOP_KEYS = {"name", "publisher", "homepage", "release", "generator", "api_version", "note", "licence", "datasets"}
OLD_DATASET_KEYS = {"key", "title", "publisher", "licence", "licence_url", "attribution", "licence_notes",
                    "source_endpoint", "browse_url", "records", "retrieved", "fields", "files"}
OLD_FIELD_KEYS = {"name", "description"}
OLD_FILE_KEYS = {"format", "url", "sha256", "bytes"}
# ADS-1 section 2.1 additions (quality and doi come with later phases; a time span waits for a per-field coverage flag)
NEW_TOP_KEYS = {"standard", "version", "datapackage_url"}
NEW_DATASET_KEYS = {"version", "schema_url", "schema_sha256", "primary_key", "field_count", "exact_duplicates_dropped",
                    "licence_id", "keywords", "spatial", "first_released", "card_url", "dictionary_url",
                    "croissant_url"}


def _fixture_module():
    spec = importlib.util.spec_from_file_location("make_fixture_release", HERE / "make_fixture_release.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _read_csv(path):
    import csv
    with open(path, encoding="utf-8", newline="") as f:
        rows = list(csv.reader(f))
    return rows[0], rows[1:]


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def table(fields, **extra):
    return {"$schema": TS_PROFILE, "fields": fields, "missingValues": [""], **extra}


class TestG2Check(unittest.TestCase):
    """The 0.1% threshold (ADS-1 section 7.2): above it the release is refused, at or below it a warning."""

    SCHEMA = table([{"name": "id", "type": "string", "constraints": {"required": True}},
                    {"name": "n", "type": "integer"},
                    {"name": "code", "type": "string", "constraints": {"pattern": "[A-Z]{2}"}},
                    {"name": "tags", "type": "list", "delimiter": "; ", "itemType": "string"}], primaryKey=["id"])
    HEADER = ["id", "n", "code", "tags"]

    def rows(self, count=2000):
        return [[f"r{i}", str(i), "IE", "a; b"] for i in range(count)]

    def test_clean_table_passes(self):
        s = g2_check("demo", self.SCHEMA, self.HEADER, self.rows())
        self.assertEqual((s["result"], s["warnings"], s["rows"], s["type_error_rows"]), ("pass", [], 2000, 0))
        self.assertTrue(s["primary_key"]["unique"])

    def test_type_errors_at_the_threshold_warn_above_it_refuse(self):
        self.assertEqual(G2_MAX_ERROR_RATIO, 0.001)
        rows = self.rows()
        rows[5][1] = rows[9][1] = "1.5"  # 2 of 2,000 rows = 0.1%: not above the threshold
        s = g2_check("demo", self.SCHEMA, self.HEADER, rows)
        self.assertEqual((s["result"], s["type_error_rows"]), ("warn", 2))
        self.assertIn("n 2 (type: '1.5', row 6)", s["warnings"][0])
        self.assertEqual(s["fields_with_errors"]["n"]["by_reason"], {"type": 2})
        rows[11][0] = ""  # a third row (required): 0.15%
        with self.assertRaises(ReleaseRefused) as cm:
            g2_check("demo", self.SCHEMA, self.HEADER, rows)
        self.assertIn("demo: G2: 3 rows with type errors", str(cm.exception))

    def test_primary_key_repeats(self):
        rows = self.rows()
        rows[1][0] = "r0"
        s = g2_check("demo", self.SCHEMA, self.HEADER, rows)
        self.assertEqual((s["result"], s["primary_key"]["repeats"]), ("warn", 1))
        rows[2][0] = rows[3][0] = "r0"
        with self.assertRaises(ReleaseRefused) as cm:
            g2_check("demo", self.SCHEMA, self.HEADER, rows)
        self.assertIn("primary key ['id']: 3 repeats", str(cm.exception))

    def test_small_dataset_one_error_refuses(self):
        rows = self.rows(19)
        rows[0][1] = "x"
        with self.assertRaises(ReleaseRefused):
            g2_check("demo", self.SCHEMA, self.HEADER, rows)

    def test_pattern_misses_are_reported_not_refused(self):
        rows = [[r[0], r[1], "ireland", r[3]] for r in self.rows(50)]  # every row misses the pattern
        s = g2_check("demo", self.SCHEMA, self.HEADER, rows)
        self.assertEqual((s["result"], s["type_error_rows"], s["pattern_error_rows"]), ("warn", 0, 50))
        self.assertIn("pattern miss", s["warnings"][0])

    def test_header_and_ragged_rows_refuse(self):
        with self.assertRaises(ReleaseRefused):
            g2_check("demo", self.SCHEMA, ["id", "code", "n", "tags"], self.rows(10))
        rows = self.rows(3000)
        rows[7] = rows[7][:3]
        with self.assertRaises(ReleaseRefused) as cm:
            g2_check("demo", self.SCHEMA, self.HEADER, rows)
        self.assertIn("wrong number of cells", str(cm.exception))

    def test_list_items_containing_the_delimiter_count_as_type_errors(self):
        rows = self.rows(10)
        records = [{"id": r[0], "tags": ["a", "b"]} for r in rows]
        self.assertEqual(g2_check("demo", self.SCHEMA, self.HEADER, rows, records)["result"], "pass")
        records[3]["tags"] = ["Mixed Flora; Infection", "b"]  # looks like 3 clean items in the CSV
        with self.assertRaises(ReleaseRefused) as cm:
            g2_check("demo", self.SCHEMA, self.HEADER, rows, records)
        self.assertIn("list items containing ';'", str(cm.exception))

    PH_SCHEMA = table([{"name": "id", "type": "string", "constraints": {"required": True}},
                       {"name": "status", "type": "string", "missingValues": ["", "Unknown"],
                        "x_airmid_placeholder_until": "2.0.0"},
                       {"name": "holder", "type": "string"},
                       {"name": "country", "type": "string", "constraints": {"pattern": "[A-Z]{2}"},
                        "x_missing_meaning": {"NA": "Namibia"}},
                       {"name": "n", "type": "integer"},
                       {"name": "routes", "type": "list", "delimiter": "; ", "itemType": "string"}], primaryKey=["id"])
    PH_HEADER = ["id", "status", "holder", "country", "n", "routes"]

    def ph_rows(self, count=2000):
        return [[f"r{i}", "Authorised", "Acme Ltd", "IE", "1", "Oral use"] for i in range(count)]

    def test_new_placeholders_warn_at_the_threshold_refuse_above(self):
        """ADS-1 section 3: "the gate refuses new ones" (placeholders the schema does not declare)."""
        rows = self.ph_rows()
        rows[0][1] = "Unknown"          # declared legacy placeholder: counted, not new
        rows[1][3] = "NA"               # a real code declared in x_missing_meaning
        rows[2][5] = "Oral use; N/A"    # an item inside a longer list is not a missing cell
        rows[3][2] = "Unknown Ltd"      # a value that only contains a word
        s = g2_check("demo", self.PH_SCHEMA, self.PH_HEADER, rows)
        self.assertEqual((s["result"], s["undeclared_placeholder_rows"], s["undeclared_placeholders"]), ("pass", 0, {}))
        self.assertEqual(s["placeholders"], {"status": {"Unknown": 1}})
        rows[4][2] = " n/a "            # compared after strip() and lower(), as the quality audit does
        rows[5][5] = "Unknown"          # a whole list cell
        s = g2_check("demo", self.PH_SCHEMA, self.PH_HEADER, rows)  # 2 of 2,000 rows = 0.1%: a warning
        self.assertEqual((s["result"], s["undeclared_placeholder_rows"]), ("warn", 2))
        self.assertEqual(s["undeclared_placeholders"], {"holder": {" n/a ": 1}, "routes": {"Unknown": 1}})
        self.assertIn("new placeholders", s["warnings"][0])
        self.assertEqual(s["type_error_rows"], 0)
        rows[6][1] = "N/A"              # an undeclared word in a field that declares another one
        with self.assertRaises(ReleaseRefused) as cm:
            g2_check("demo", self.PH_SCHEMA, self.PH_HEADER, rows)
        self.assertIn("3 rows with new placeholders", str(cm.exception))
        self.assertIn("x_missing_meaning", str(cm.exception))

    def test_placeholder_in_a_typed_column_is_a_type_error(self):
        rows = self.ph_rows(10)
        rows[0][4] = "N/A"
        with self.assertRaises(ReleaseRefused) as cm:
            g2_check("demo", self.PH_SCHEMA, self.PH_HEADER, rows)
        self.assertIn("type errors", str(cm.exception))
        self.assertNotIn("placeholders", str(cm.exception))

    def test_many_new_placeholders_refuse(self):
        rows = self.ph_rows(2000)
        for i in range(500):
            rows[i][1] = "N/A"
        for i in range(600, 934):
            rows[i][2] = "-"
        with self.assertRaises(ReleaseRefused) as cm:
            g2_check("demo", self.PH_SCHEMA, self.PH_HEADER, rows)
        self.assertIn("834 rows with new placeholders", str(cm.exception))

    def test_summary_keeps_placeholders_and_natural_key(self):
        s = table([{"name": "a", "type": "string", "missingValues": ["", "N/A"], "x_airmid_placeholder_until": "2.0.0"},
                   {"name": "b", "type": "string"}], x_primary_key=ROW_ID, x_natural_key=["a"])
        out = g2_check("demo", s, ["a", "b"], [["N/A", "1"], ["x", "2"], ["x", "3"]], dropped=4)
        self.assertEqual(out["placeholders"], {"a": {"N/A": 1}})
        self.assertEqual(out["exact_duplicates_dropped"], 4)
        self.assertTrue(out["primary_key"]["content_derived"])
        self.assertEqual(out["natural_key"]["repeats"], 1)
        self.assertEqual(out["result"], "warn")


class TestHelpers(unittest.TestCase):
    def test_exact_duplicate_rows(self):
        rows = [["a", "1"], ["b", "1"], ["a", "1"], ["a", "2"], ["a", "1"], ["b", "1"]]
        self.assertEqual(exact_duplicate_rows(["x", "y"], rows), [2, 4, 5])
        self.assertEqual(exact_duplicate_rows(["x", "y"], []), [])

    def test_copies_disagree(self):
        header = ["id", "n", "tags", "flag"]
        rows = [["a", "1", "x; y", "True"], ["b", "", "", "False"]]
        records = [{"id": "a", "n": 1, "tags": ["x", "y"], "flag": True}, {"id": "b", "n": None, "tags": [], "flag": False}]
        self.assertIsNone(copies_disagree(header, rows, records))
        self.assertEqual(copies_disagree(header, rows, [records[1], records[0]]),
                         {"row": 1, "field": "id", "csv": "a", "json": "b"})
        changed = copy.deepcopy(records)
        changed[1]["tags"] = ["z"]
        self.assertEqual(copies_disagree(header, rows, changed), {"row": 2, "field": "tags", "csv": "", "json": "z"})
        self.assertEqual(copies_disagree(header, rows, [records[0], "b"])["row"], 2)

    def test_temporal(self):
        s = table([{"name": "d", "type": "date"}, {"name": "y", "type": "year"}, {"name": "m", "type": "yearmonth"},
                   {"name": "t", "type": "datetime"},
                   {"name": "p", "type": "date", "missingValues": ["", "N/A"], "x_airmid_placeholder_until": "2.0.0"},
                   {"name": "s", "type": "string"}])
        header = ["d", "y", "m", "t", "p", "s"]
        rows = [["2020-05-01", "2019", "", "", "N/A", "1900-01-01"], ["", "2024", "2024-02", "2026-12-06T10:00:00+00:00", "", ""],
                ["bad", "", "", "", "", ""]]
        self.assertEqual(temporal(s, header, rows), {"start": "2019", "end": "2026-12-06T10:00:00+00:00",
                                                     "fields": ["d", "y", "m", "t", "p"]})
        # a year covers the whole year: 2024 ends after 2024-06-30
        self.assertEqual(temporal(s, header, [["2024-06-30", "2024", "", "", "", ""]])["end"], "2024")
        self.assertEqual(temporal(s, header, [["2024-06-30", "", "2024-02", "", "", ""]])["start"], "2024-02")
        self.assertIsNone(temporal(table([{"name": "s", "type": "string"}]), ["s"], [["2020-01-01"]]))
        self.assertIsNone(temporal(s, header, [["", "", "", "", "N/A", ""]]))
        # until: values that begin after that day (expiry dates, deadlines, typos such as 2924) are left out
        future = [["2020-05-01", "2026", "", "2924-11-29T00:00:00+00:00", "", ""], ["2027-01-01", "", "", "", "", ""]]
        self.assertEqual(temporal(s, header, future, until="2026-12-07"),
                         {"start": "2020-05-01", "end": "2026", "fields": ["d", "y", "m", "t", "p"]})
        self.assertIsNone(temporal(s, header, [["2027-01-01", "", "", "", "", ""]], until="2026-12-07"))

    def test_data_version(self):
        self.assertEqual(data_version("2026-12-07T05:40:00+00:00"), f"{__version__}+data.2026-12-07")
        self.assertRegex(__version__, r"^1\.9\.\d+$")

    def test_licence_names(self):
        """A licence named by an id points to the licence text, as in the root package (Data Package v2: licence
        path = the licence text); the source's own licence page follows with the registry licence text as title."""
        refs = licence_refs()
        src = load_registry()
        hpra = licence_metadata(src["hpra_medicines"], "2026-12-06", refs)
        self.assertEqual(hpra["licenses"][0], {"name": "CC-BY-4.0", "path": "https://spdx.org/licenses/CC-BY-4.0.html",
                                               "title": "Creative Commons Attribution 4.0 International"})
        self.assertEqual(hpra["licenses"][1], {"title": src["hpra_medicines"]["licence"],
                                               "path": src["hpra_medicines"]["licence_url"]})  # the data.gov.ie record
        fda = licence_metadata(src["fda_orange_book"], "2026-12-06", refs)  # ADS-1 5.2: PD mark plus the agency page
        self.assertEqual(fda["licenses"][0], {"name": "LicenseRef-airmid-us-public-domain",
                                              "path": "https://creativecommons.org/publicdomain/mark/1.0/",
                                              "title": refs["LicenseRef-airmid-us-public-domain"]["title"]})
        self.assertEqual(fda["licenses"][1]["path"], src["fda_orange_book"]["licence_url"])
        ids = licence_metadata(src["pharma_company_ids"], "2026-12-06", refs)  # "CC0-1.0 AND CC-BY-4.0"
        self.assertNotIn("name", ids["licenses"][0])
        self.assertEqual([x["name"] for x in ids["licenses"] if "name" in x], ["CC0-1.0", "CC-BY-4.0"])
        self.assertEqual(licence_tokens("CC0-1.0 AND CC-BY-4.0"), ["CC0-1.0", "CC-BY-4.0"])
        self.assertEqual(licence_tokens(""), [])
        for key, s in src.items():
            if s.get("status") != "approved":
                continue
            lic = licence_metadata(s, "2026-12-06", refs)
            names = [x["name"] for x in lic["licenses"] if "name" in x]
            self.assertEqual(names, licence_tokens(s["licence_id"]), key)
            self.assertIn({"title": s["licence"], "path": s["licence_url"]}, lic["licenses"], key)
            for x in lic["licenses"]:
                self.assertTrue(x.get("path", "").startswith("https://"), (key, x))
                self.assertTrue(x.get("title"), (key, x))
                if "name" in x:
                    self.assertRegex(x["name"], r"^[-a-zA-Z0-9._]+$")  # the Data Package v2 licence name pattern
                    self.assertEqual(x, licence_entry(x["name"], refs), key)

    def test_spdx_titles(self):
        self.assertEqual(set(SPDX_TITLES), set(SPDX_ALLOWED))
        self.assertEqual(licence_entry("ODbL-1.0", {}), {"name": "ODbL-1.0", "path": "https://spdx.org/licenses/ODbL-1.0.html",
                                                         "title": "Open Data Commons Open Database License v1.0"})
        self.assertEqual(licence_entry("LicenseRef-airmid-unknown", {}), {"name": "LicenseRef-airmid-unknown"})

    def test_source_file_date(self):
        s = table([{"name": "a", "type": "string"}, {"name": "updated", "type": "date"}], x_primary_key=ROW_ID,
                  x_row_id_exclude=["updated"])
        self.assertEqual(source_file_date(s, [{"a": "1", "updated": "2026-11-20"}, {"a": "2", "updated": "2026-11-20"}]),
                         "2026-11-20")
        self.assertIsNone(source_file_date(s, [{"updated": "2026-11-20"}, {"updated": "2026-11-27"}]))
        self.assertIsNone(source_file_date(table([{"name": "a", "type": "string"}]), [{"a": "1"}]))


class TestFixtureRelease(unittest.TestCase):
    """One fixture release built from the sample, with an exact duplicate row added to three datasets: hpra_medicines
    (natural key: dropped), faers_counts (no natural key: dropped, airmid_row_id added) and fda_warning_letters
    (x_keep_exact_duplicates: kept, each copy with its own airmid_row_id)."""

    @classmethod
    def setUpClass(cls):
        cls.fx = _fixture_module()
        cls.sample = cls.fx.load_sample()
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.override = {k: copy.deepcopy(cls.sample[k]) + copy.deepcopy(cls.sample[k][:1])
                        for k in ("hpra_medicines", "faers_counts", "fda_warning_letters")}
        cls.out = cls.fx.collect(root / "out", override=cls.override, sample=cls.sample)
        cls.dist = root / "dist" / "v1"
        cls.result = build(cls.out, cls.dist)
        cls.catalog = json.loads((cls.dist / "catalog.json").read_text(encoding="utf-8"))
        cls.entries = {d["key"]: d for d in cls.catalog["datasets"]}
        cls.registry = load_registry()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def pkg(self, key):
        return json.loads((self.dist / key / "datapackage.json").read_text(encoding="utf-8"))

    def records(self, key):
        return json.loads((self.dist / key / f"{key}.json").read_text(encoding="utf-8"))

    def test_every_approved_dataset_released(self):
        self.assertEqual(set(self.entries), set(ALL) - set(held_sources()))
        self.assertEqual(self.result["g2"], "pass")
        self.assertEqual(self.result["exact_duplicates_dropped"], 2)

    def test_exact_duplicate_dropped_from_csv_and_json(self):
        for key in ("hpra_medicines", "faers_counts"):
            n = len(self.sample[key])
            header, rows = _read_csv(self.dist / key / f"{key}.csv")
            payload = self.records(key)
            self.assertEqual((len(rows), len(payload["records"]), payload["count"]), (n, n, n), key)
            self.assertEqual(self.entries[key]["records"], n)
            self.assertEqual(self.entries[key]["exact_duplicates_dropped"], 1)
            self.assertEqual(self.pkg(key)["airmed"]["exact_duplicates_dropped"], 1)
            self.assertEqual(self.pkg(key)["airmed"]["records"], n)
            self.assertIn("1 exact duplicate row (identical in every column) dropped", self.pkg(key)["description"])
            self.assertEqual(exact_duplicate_rows(header, rows), [])
        g2 = json.loads((self.dist / "g2.json").read_text(encoding="utf-8"))
        self.assertEqual(g2["datasets"]["hpra_medicines"]["exact_duplicates_dropped"], 1)
        self.assertEqual(g2["exact_duplicates_dropped"], 2)
        self.assertEqual(self.entries["ctgov_ireland"]["exact_duplicates_dropped"], 0)

    def test_kept_duplicates_get_their_own_row_ids(self):
        key = "fda_warning_letters"
        header, rows = _read_csv(self.dist / key / f"{key}.csv")
        self.assertEqual(len(rows), len(self.sample[key]) + 1)
        ids = [r[-1] for r in rows]
        self.assertEqual(len(set(ids)), len(ids))
        self.assertEqual(rows[0][:-1], rows[-1][:-1])
        self.assertEqual(self.entries[key]["exact_duplicates_dropped"], 0)
        g2 = json.loads((self.dist / "g2.json").read_text(encoding="utf-8"))["datasets"][key]
        self.assertEqual((g2["exact_duplicates_kept"], g2["primary_key"]["unique"]), (1, True))

    def test_row_id_column(self):
        for key in self.entries:
            schema = load_schema(key)
            header, rows = _read_csv(self.dist / key / f"{key}.csv")
            records = self.records(key)["records"]
            pub = json.loads((self.dist / key / "schema.json").read_text(encoding="utf-8"))
            if schema.get("x_primary_key") == ROW_ID:
                self.assertEqual(header, list(ALL[key].FIELDS) + [ROW_ID], key)
                expected = list(row_ids(schema, header[:-1], [r[:-1] for r in rows]))
                self.assertEqual([r[-1] for r in rows], expected, key)
                self.assertEqual([list(r)[-1] for r in records], [ROW_ID] * len(records), key)
                self.assertEqual([r[ROW_ID] for r in records], expected, key)
                self.assertEqual(pub["primaryKey"], [ROW_ID], key)
                self.assertEqual(pub["fields"][-1]["name"], ROW_ID, key)
                self.assertEqual(self.entries[key]["primary_key"], [ROW_ID])
            else:
                self.assertEqual(header, list(ALL[key].FIELDS), key)
                self.assertNotIn(ROW_ID, records[0], key)
                self.assertEqual(pub["primaryKey"], schema["primaryKey"], key)
            self.assertEqual([f["name"] for f in self.entries[key]["fields"]], header, key)

    def test_csv_byte_identical_when_nothing_changes(self):
        for key in ("ctgov_ireland", "ema_medicines", "cso_pharma_exports"):
            self.assertNotEqual(load_schema(key).get("x_primary_key"), ROW_ID)
            self.assertEqual(_sha(self.dist / key / f"{key}.csv"), _sha(self.out / key / f"{key}.csv"), key)

    def test_dataset_package_v2(self):
        version = self.catalog["version"]
        for key, entry in self.entries.items():
            pkg, folder = self.pkg(key), self.dist / key
            src = self.registry[key]
            self.assertEqual(list(pkg)[:2], ["$schema", "name"])
            self.assertEqual((pkg["$schema"], pkg["name"], pkg["version"]), (DP_PROFILE, key.replace("_", "-"), version))
            self.assertEqual(pkg["keywords"], src["keywords"], key)
            self.assertEqual(pkg["contributors"][0]["roles"], ["publisher"])
            self.assertNotIn("role", pkg["contributors"][0])
            tokens = licence_tokens(src["licence_id"])
            self.assertEqual([x["name"] for x in pkg["licenses"] if "name" in x], tokens)
            if len(tokens) == 1:  # the licence text first, as the root package names it; then the source's page
                self.assertEqual(pkg["licenses"][0], licence_entry(tokens[0], licence_refs()), key)
            self.assertIn({"title": src["licence"], "path": src["licence_url"]}, pkg["licenses"], key)
            self.assertIn("licence_notes", pkg)
            self.assertIn("values_blanked_by_privacy_guard", pkg["airmed"])
            csv_res, json_res = pkg["resources"]
            self.assertEqual((csv_res["type"], csv_res["path"], csv_res["schema"]), ("table", f"{key}.csv", "schema.json"))
            self.assertEqual(csv_res["dialect"], CSV_DIALECT)
            self.assertNotIn("type", json_res)
            for res in (csv_res, json_res):
                self.assertEqual(res["bytes"], (folder / res["path"]).stat().st_size, key)
                self.assertEqual(res["hash"], "sha256:" + _sha(folder / res["path"]), key)
            pub = json.loads((folder / "schema.json").read_text(encoding="utf-8"))
            self.assertEqual(pub, public_schema(key))
            self.assertEqual(pub["$schema"], TS_PROFILE)
            self.assertTrue(all(f["type"] in TYPES and f.get("description") for f in pub["fields"]), key)
            self.assertFalse(re.search(r'"x_(review|inference|reviewed|decisions|primary_key)"', json.dumps(pub)), key)

    def test_csv_dialect_is_what_the_writer_writes(self):
        raw = (self.dist / "hpra_medicines" / "hpra_medicines.csv").read_bytes()
        self.assertTrue(raw.endswith(b"\r\n"))
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))  # no BOM
        self.assertEqual(raw.split(b"\r\n")[0].decode("utf-8"), ",".join(ALL["hpra_medicines"].FIELDS))

    def test_root_package(self):
        root = json.loads((self.dist / "datapackage.json").read_text(encoding="utf-8"))
        self.assertEqual((root["$schema"], root["name"], root["id"]), (DP_PROFILE, "airmid-eireann", CONCEPT_DOI_URL))
        self.assertEqual(root["version"], self.catalog["version"])
        self.assertEqual(root["contributors"][0]["roles"], ["publisher", "dataCurator"])
        self.assertEqual(len(root["resources"]), len(self.entries))
        names = [r["name"] for r in root["resources"]]
        self.assertEqual(len(set(names)), len(names))
        used = {t for e in self.entries.values() for t in licence_tokens(e["licence_id"])}
        self.assertEqual({x["name"] for x in root["licenses"]}, used)
        for x in root["licenses"]:  # ADS-1 section 2.1: each with name, path and title
            self.assertEqual(set(x), {"name", "path", "title"}, x)
            self.assertTrue(x["title"] and x["path"].startswith("https://"), x)
        cc = next(x for x in root["licenses"] if x["name"] == "CC-BY-4.0")
        self.assertEqual(cc["title"], "Creative Commons Attribution 4.0 International")
        for res in root["resources"]:
            key = res["name"].replace("-", "_")
            self.assertEqual((res["type"], res["path"], res["schema"]), ("table", f"{key}/{key}.csv", f"{key}/schema.json"))
            self.assertEqual(res["hash"], "sha256:" + _sha(self.dist / res["path"]))
            self.assertEqual(res["bytes"], (self.dist / res["path"]).stat().st_size)
            self.assertTrue((self.dist / res["schema"]).is_file())
            self.assertEqual(res["licenses"], self.pkg(key)["licenses"])
            self.assertEqual(res["dialect"], CSV_DIALECT)

    def test_catalog_backward_compatible(self):
        self.assertLessEqual(OLD_TOP_KEYS, set(self.catalog))
        self.assertEqual((self.catalog["standard"], self.catalog["api_version"]), ("ADS-1", "v1"))
        self.assertEqual(self.catalog["generator"], f"airmed {__version__}")
        self.assertRegex(self.catalog["version"], r"^\d+\.\d+\.\d+\+data\.\d{4}-\d{2}-\d{2}$")
        self.assertEqual(self.catalog["version"], data_version(self.catalog["release"]))
        for key, d in self.entries.items():
            self.assertLessEqual(OLD_DATASET_KEYS | NEW_DATASET_KEYS, set(d), key)
            self.assertIsInstance(d["records"], int)
            self.assertEqual([f["format"] for f in d["files"]], ["csv", "json", "datapackage"])  # dcat.py relies on it
            for f in d["files"]:
                self.assertLessEqual(OLD_FILE_KEYS, set(f))
                self.assertEqual(f["sha256"], _sha(self.dist / key / f["url"].rsplit("/", 1)[1]))
            for f in d["fields"]:
                self.assertLessEqual(OLD_FIELD_KEYS | {"type"}, set(f))
            src = self.registry[key]
            self.assertEqual((d["licence_id"], d["keywords"], d["spatial"], d["first_released"]),
                             (src["licence_id"], src["keywords"], src["spatial"], src["first_released"]))
            self.assertEqual(d["version"], self.catalog["version"])
            self.assertEqual(d["schema_url"], f"https://priyalifescience.com/opendata/airmid/v1/{key}/schema.json")
            self.assertEqual(d["field_count"], len(d["fields"]))
            base = f"https://priyalifescience.com/opendata/airmid/v1/{key}/"
            self.assertEqual((d["card_url"], d["dictionary_url"], d["croissant_url"]),
                             (base + "README.md", base + "dictionary.csv", base + "croissant.json"))
            self.assertTrue((self.dist / key / "README.md").is_file() and (self.dist / key / "dictionary.csv").is_file())
            self.assertEqual(d["primary_key"], json.loads((self.dist / key / "schema.json").read_text(encoding="utf-8"))["primaryKey"])
            self.assertEqual(d["schema_sha256"], _sha(self.dist / key / "schema.json"), key)
            # ADS-1 section 5.3: the time span of the date-like fields, values after the release day left out
            schema = json.loads((self.dist / key / "schema.json").read_text(encoding="utf-8"))
            header, rows = _read_csv(self.dist / key / f"{key}.csv")
            span = temporal(schema, header, rows, until=self.catalog["release"][:10])
            if span is None:
                self.assertNotIn("temporal", d, key)
            else:
                self.assertEqual(d["temporal"], span, key)
                self.assertLessEqual(d["temporal"]["start"][:10], self.catalog["release"][:10])
        self.assertEqual(self.entries["ch_specialities_list"]["temporal"]["fields"],
                         ["first_listed", "valid_from", "valid_to", "last_price_change"])

    def test_catalog_top_level_additions(self):
        """ADS-1 section 2.1: the release-level `version` (the data version) and `standard`."""
        self.assertLessEqual(NEW_TOP_KEYS, set(self.catalog))
        self.assertNotIn("data_version", self.catalog)
        self.assertEqual(self.catalog["datapackage_url"], "https://priyalifescience.com/opendata/airmid/v1/datapackage.json")
        self.assertEqual(self.result["version"], self.catalog["version"])

    def test_g2_json(self):
        g2 = json.loads((self.dist / "g2.json").read_text(encoding="utf-8"))
        self.assertEqual((g2["standard"], g2["gate"], g2["result"], g2["max_error_ratio"]), ("ADS-1", "G2", "pass", 0.001))
        self.assertEqual(set(g2["datasets"]), set(self.entries))
        self.assertEqual(g2["rows"], sum(e["records"] for e in self.entries.values()))
        self.assertEqual(g2["version"], self.catalog["version"])

    def test_readme_and_index_list_the_new_files(self):
        readme = (self.dist / "README.md").read_text(encoding="utf-8")
        for text in ("`datapackage.json`", "`<dataset>/schema.json`", "`g2.json`", self.catalog["version"]):
            self.assertIn(text, readme)
        self.assertIn('href="hpra_medicines/schema.json"', (self.dist / "index.html").read_text(encoding="utf-8"))

    def test_release_writes_the_docs_outputs(self):
        """release.build runs airmed.docs_out.write_docs: cards, dictionaries and llms.txt are in the release."""
        from airmed.docs_out import read_front_matter
        for name in ("data_dictionary.csv", "DATA_DICTIONARY.md", "llms.txt", "provenance.json"):
            self.assertTrue((self.dist / name).is_file(), name)
        meta = read_front_matter((self.dist / "README.md").read_text(encoding="utf-8"))
        self.assertEqual({c["config_name"] for c in meta["configs"]}, set(self.entries))
        for key in self.entries:
            self.assertTrue((self.dist / key / "README.md").is_file(), key)
            self.assertTrue((self.dist / key / "dictionary.csv").is_file(), key)
        self.assertIn("`hpra_medicines`", (self.dist / "DATA_DICTIONARY.md").read_text(encoding="utf-8"))


class TestReleaseRefusesAndRegenerates(unittest.TestCase):
    """Each test builds its own fixture release."""

    @classmethod
    def setUpClass(cls):
        cls.fx = _fixture_module()
        cls.sample = cls.fx.load_sample()

    def test_type_error_refuses_the_release(self):
        bad = copy.deepcopy(self.sample["hpra_medicines"])
        bad[0]["authorised_date"] = "08/04/1987"  # 1 of 2 rows: far above 0.1%
        with tempfile.TemporaryDirectory() as d:
            out = self.fx.collect(Path(d) / "out", override={"hpra_medicines": bad}, sample=self.sample)
            with self.assertRaises(ReleaseRefused) as cm:
                build(out, Path(d) / "dist" / "v1")
            self.assertIn("hpra_medicines: G2", str(cm.exception))
            self.assertIn("authorised_date", str(cm.exception))
            self.assertFalse((Path(d) / "dist" / "v1").exists())

    def test_csv_and_json_must_agree(self):
        with tempfile.TemporaryDirectory() as d:
            out = self.fx.collect(Path(d) / "out", sample=self.sample)
            p = out / "ema_shortages" / "ema_shortages.json"
            payload = json.loads(p.read_text(encoding="utf-8"))
            payload["records"] = payload["records"][:1]
            p.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaises(ReleaseRefused) as cm:
                build(out, Path(d) / "dist" / "v1")
            self.assertIn("JSON copy", str(cm.exception))

    def test_json_copy_in_another_order_refused(self):
        """Collected as A, B, A with the JSON copy reordered to A, A, B (same count, e.g. a run that died between the
        CSV and the JSON write): the duplicate drop goes by position, so the release must refuse, not publish B in
        the CSV only and A twice in the JSON."""
        recs = copy.deepcopy(self.sample["hpra_medicines"][:2])
        self.assertNotEqual(recs[0], recs[1])
        with tempfile.TemporaryDirectory() as d:
            out = self.fx.collect(Path(d) / "out", override={"hpra_medicines": recs + copy.deepcopy(recs[:1])},
                                  sample=self.sample)
            p = out / "hpra_medicines" / "hpra_medicines.json"
            payload = json.loads(p.read_text(encoding="utf-8"))
            a1, b, a2 = payload["records"]
            payload["records"] = [a1, a2, b]
            p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            with self.assertRaises(ReleaseRefused) as cm:
                build(out, Path(d) / "dist" / "v1")
            self.assertIn("hpra_medicines: the CSV and the JSON copy disagree at row 2", str(cm.exception))
            self.assertFalse((Path(d) / "dist" / "v1").exists())

    def test_json_copy_with_another_value_refused(self):
        with tempfile.TemporaryDirectory() as d:
            out = self.fx.collect(Path(d) / "out", sample=self.sample)
            p = out / "ema_shortages" / "ema_shortages.json"
            payload = json.loads(p.read_text(encoding="utf-8"))
            field = ALL["ema_shortages"].FIELDS[0]
            payload["records"][-1][field] = "changed after the CSV was written"
            p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            with self.assertRaises(ReleaseRefused) as cm:
                build(out, Path(d) / "dist" / "v1")
            self.assertIn(f"disagree at row {len(payload['records'])}, field {field}", str(cm.exception))

    def test_metadata_written_again_from_current_registry_and_schema(self):
        """A 1.8-style collected package (all strings, no schema.json) is released typed; a schema edit reaches the
        release without collecting again."""
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            out = self.fx.collect(d / "out", sample=self.sample)
            key = "ema_shortages"
            old = {"name": "ema-shortages", "title": "old", "created": "2026-11-30T04:32:11+00:00",
                   "contributors": [{"title": "x", "role": "publisher"}],
                   "resources": [{"name": "ema-shortages-csv", "path": "ema_shortages.csv",
                                  "schema": {"fields": [{"name": f, "type": "string"} for f in ALL[key].FIELDS]}}],
                   "airmed": {"records": 2, "values_blanked_by_privacy_guard": 7, "blanked_by_field": {"x": 7}}}
            (out / key / "datapackage.json").write_text(json.dumps(old), encoding="utf-8")
            (out / key / "schema.json").unlink()
            schemas = d / "schemas"
            shutil.copytree(SCHEMA_DIR, schemas)
            s = json.loads((schemas / f"{key}.json").read_text(encoding="utf-8"))
            s["fields"][0]["x_vocabulary"] = "Test vocabulary"
            (schemas / f"{key}.json").write_text(json.dumps(s), encoding="utf-8")
            build(out, d / "dist" / "v1", schema_dir=schemas)
            pkg = json.loads((d / "dist" / "v1" / key / "datapackage.json").read_text(encoding="utf-8"))
            self.assertEqual(pkg["$schema"], DP_PROFILE)
            self.assertEqual(pkg["title"], approved_source(key)["name"])
            self.assertEqual(pkg["resources"][0]["schema"], "schema.json")
            self.assertEqual(pkg["airmed"]["values_blanked_by_privacy_guard"], 7)  # carried over from collection
            pub = json.loads((d / "dist" / "v1" / key / "schema.json").read_text(encoding="utf-8"))
            self.assertEqual(pub["fields"][0]["x_vocabulary"], "Test vocabulary")
            self.assertEqual(pub, public_schema(key, schema_dir=schemas))
            self.assertNotEqual({f["type"] for f in pub["fields"]}, {"string"})


class TestCollectedPackage(unittest.TestCase):
    """output.write_dataset (collection): the same v2 shape, a schema.json without the release-time airmid_row_id."""

    def test_write_dataset(self):
        fx = _fixture_module()
        sample = fx.load_sample()
        with tempfile.TemporaryDirectory() as d:
            out = fx.collect(Path(d), sample=sample)
            for key in ("faers_counts", "hpra_medicines"):
                pkg = json.loads((out / key / "datapackage.json").read_text(encoding="utf-8"))
                self.assertEqual((pkg["$schema"], pkg["resources"][0]["type"]), (DP_PROFILE, "table"))
                self.assertTrue(pkg["version"].startswith(f"{__version__}+data."))
                pub = json.loads((out / key / "schema.json").read_text(encoding="utf-8"))
                self.assertNotIn(ROW_ID, [f["name"] for f in pub["fields"]])
                self.assertEqual([f["name"] for f in pub["fields"]], list(ALL[key].FIELDS))
            self.assertNotIn("primaryKey", json.loads((out / "faers_counts" / "schema.json").read_text(encoding="utf-8")))
            # faers_counts carries openFDA's refresh date on every row: it becomes the source version
            dates = {r["source_last_updated"] for r in sample["faers_counts"]}
            src = json.loads((out / "faers_counts" / "datapackage.json").read_text(encoding="utf-8"))["sources"][0]
            if len(dates) == 1:
                self.assertEqual(src["version"], dates.pop())

    def test_collected_schema_has_no_primary_key_its_csv_breaks(self):
        """The release drops exact duplicate rows before the primary key holds, so a collected CSV that repeats a row
        gets a collected schema.json without primaryKey (the released one has it)."""
        fx = _fixture_module()
        recs = fx.load_sample()["hpra_medicines"]
        key, fields, src = "hpra_medicines", ALL["hpra_medicines"].FIELDS, approved_source("hpra_medicines")
        with tempfile.TemporaryDirectory() as d:
            write_dataset(key, src, fields, copy.deepcopy(recs), Path(d) / "a", {})
            self.assertEqual(json.loads((Path(d) / "a" / key / "schema.json").read_text(encoding="utf-8"))["primaryKey"],
                             load_schema(key)["primaryKey"])
            write_dataset(key, src, fields, copy.deepcopy(recs + recs[:1]), Path(d) / "b", {})
            pub = json.loads((Path(d) / "b" / key / "schema.json").read_text(encoding="utf-8"))
            self.assertNotIn("primaryKey", pub)
            self.assertEqual([f["name"] for f in pub["fields"]], list(fields))


if __name__ == "__main__":
    unittest.main()
