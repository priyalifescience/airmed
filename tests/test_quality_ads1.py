"""ADS-1 phase C: tools/quality_audit.py (quality.json, quality.md, gate G8), tools/schema_diff.py (gate G7 and the
"Schema changes" section of CHANGELOG.md) and tools/provenance.py (provenance.json), and their use in
airmed/release.py. Offline: small synthetic release folders, and the fixture release built from
tests/fixtures/release_sample.json (tests/make_fixture_release.py)."""

import contextlib
import copy
import csv
import hashlib
import importlib.util
import io
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path

from airmed.collectors import ALL
from airmed.registry import held_sources
from airmed.release import ReleaseRefused, build
from airmed.schema import ROW_ID, SCHEMA_DIR, lei_valid

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TS_PROFILE = "https://datapackage.org/profiles/2.0/tableschema.json"
SPEC_DATASET_KEYS = {"records", "fields", "primary_key", "pk_unique", "exact_duplicates_dropped", "freshness",
                     "completeness", "type_conformance", "code_validity", "placeholders", "always_empty",
                     "org_group_coverage", "score", "known_issues"}


def load(name: str, path: Path = None):
    path = path or ROOT / "tools" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"test_{name}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


qa = load("quality_audit")
sd = load("schema_diff")
prov = load("provenance")
fx = load("make_fixture_release", HERE / "make_fixture_release.py")


def make_lei(base18: str) -> str:
    """A well-formed LEI: base + ISO 7064 mod 97-10 check digits."""
    n = int("".join(str(int(c, 36)) for c in base18 + "00"))
    return base18 + f"{98 - n % 97:02d}"


def write_csv(path: Path, header, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def read_csv(path: Path):
    with open(path, encoding="utf-8", newline="") as f:
        rows = list(csv.reader(f))
    return rows[0], rows[1:]


def table(fields, **extra):
    return {"$schema": TS_PROFILE, "fields": fields, "missingValues": [""], **extra}


def make_release(folder: Path, datasets: dict, version="1.9.0+data.2026-12-07", release="2026-12-07T05:00:00+00:00",
                 legacy=False, g2=None) -> Path:
    """A minimal release folder: catalog.json and per dataset its CSV and schema.json (or, legacy=True, the 1.8-style
    datapackage.json with an all-string inline schema and no schema.json). datasets = {key: (schema, rows) or
    (schema, rows, catalog extras)}."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    entries = []
    for key, spec in datasets.items():
        schema, rows = spec[0], spec[1]
        extra = spec[2] if len(spec) > 2 else {}
        header = [f["name"] for f in schema["fields"]]
        write_csv(folder / key / f"{key}.csv", header, rows)
        if legacy:
            pkg = {"name": key.replace("_", "-"), "resources": [
                {"name": key.replace("_", "-") + "-csv", "path": f"{key}.csv",
                 "schema": {"fields": [{"name": n, "type": "string"} for n in header]}}],
                   "airmed": {"records": len(rows), "values_blanked_by_privacy_guard": 0, "blanked_by_field": {}}}
            (folder / key / "datapackage.json").write_text(json.dumps(pkg), encoding="utf-8")
        else:
            (folder / key / "schema.json").write_text(json.dumps(schema), encoding="utf-8")
        entries.append({"key": key, "title": key, "records": len(rows), "retrieved": release,
                        "fields": [{"name": n, "description": ""} for n in header], **extra})
    catalog = {"release": release, "datasets": entries}
    if legacy:
        catalog["generator"] = "airmed " + version.split("+")[0]
    else:
        catalog["version"] = version
    (folder / "catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
    if g2 is not None:
        (folder / "g2.json").write_text(json.dumps({"gate": "G2", "result": "pass", "datasets": g2}), encoding="utf-8")
    return folder


# ---------------------------------------------------------------------------------------------- quality: synthetic

class TestQualityChecks(unittest.TestCase):
    """One synthetic dataset: every measure of a quality.json entry, computed from known values."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dist = Path(self.tmp.name) / "dist"
        good, bad = make_lei("5493001KJTIIGC8Y1R"), make_lei("5493001KJTIIGC8Y1R")[:-2] + "00"
        self.assertTrue(lei_valid(good))
        self.assertFalse(lei_valid(bad))
        schema = table([
            {"name": "id", "type": "string", "constraints": {"required": True}},
            {"name": "lei", "type": "string", "constraints": {"pattern": "[A-Z0-9]{18}[0-9]{2}"},
             "x_vocabulary": "GLEIF LEI"},
            {"name": "atc_codes", "type": "list", "delimiter": "; ", "itemType": "string", "x_vocabulary": "ATC"},
            {"name": "atc_name", "type": "string"},
            {"name": "code", "type": "string", "constraints": {"pattern": "[A-Z]{2}"}, "x_vocabulary": "Demo code"},
            {"name": "n", "type": "integer", "x_unit": "{count}"},
            {"name": "status", "type": "string", "missingValues": ["", "Unknown"],
             "x_airmid_placeholder_until": "2.0.0"},
            {"name": "blank", "type": "string"},
            {"name": "holder", "type": "string", "x_entity": "organisation"},
            {"name": "holder_org_group", "type": "string"},
            {"name": "title", "type": "string"},
        ], primaryKey=["id"])
        rows = [
            ["a", good, "A01; B02BD02", "QI07AX is not checked here", "IE", "1", "Unknown", "", "Pfizer", "og:pfizer",
             "ok"],
            ["b", bad, "VO4D", "Atc things", "ie", "1.5", "Marketed", "", "Pfizer Inc", "", "lost � char"],
            ["b", "", "", "", "", "", "", "", "", "", "x"],
        ]
        make_release(self.dist, {"demo_set": (schema, rows, {"exact_duplicates_dropped": 2})})
        self.registry = {"demo_set": {"cadence": "P7D"}}
        self.known = {"demo_set": [{"dataset": "demo_set", "kind": "source_characters", "fields": ["title"],
                                    "text": "Titles lost characters at the source."}]}
        self.q = qa.audit(self.dist, registry=self.registry, known=self.known)
        self.d = self.q["datasets"]["demo_set"]

    def tearDown(self):
        self.tmp.cleanup()

    def test_entry_has_the_spec_shape(self):
        self.assertTrue(SPEC_DATASET_KEYS <= set(self.d))
        self.assertEqual(set(self.d["freshness"]), {"retrieved", "source_updated", "age_days", "cadence_days",
                                                    "stale", "stale_reason"})
        self.assertEqual(set(self.d["score"]), {"completeness", "validity", "uniqueness", "timeliness", "overall"})
        self.assertEqual((self.d["records"], self.d["fields"], self.d["primary_key"]), (3, 11, ["id"]))
        self.assertEqual(self.d["exact_duplicates_dropped"], 2)  # from catalog.json

    def test_code_validity_only_for_declared_vocabularies(self):
        cv = self.d["code_validity"]
        self.assertEqual(set(cv), {"lei", "atc_codes", "code"})  # never atc_name: no x_vocabulary
        self.assertEqual((cv["lei"]["checked"], cv["lei"]["valid_ratio"]), (2, 0.5))  # check digits, not only shape
        self.assertIn("mod 97-10", cv["lei"]["pattern_source"])
        self.assertEqual((cv["atc_codes"]["checked"], cv["atc_codes"]["valid_ratio"]), (3, 0.6667))  # per list item
        self.assertEqual(cv["atc_codes"]["examples_invalid"], ["VO4D"])
        self.assertEqual((cv["code"]["pattern_source"], cv["code"]["valid_ratio"]), ("schema pattern", 0.5))
        self.assertEqual(cv["code"]["examples_invalid"], ["ie"])

    def test_vocabulary_patterns(self):
        """ATCvet codes (Q prefix, ADS-1 5.1), EU product numbers with a pack range, and several codes joined with
        ";" in a single-value field are valid; the values are not changed."""
        atc = re.compile(qa.VOCAB_PATTERNS["ATC"]).fullmatch
        for code in ("QL02BB04", "QI07AX", "N02BA51", "A", "A10AB04"):
            self.assertTrue(atc(code), code)
        for code in ("VO4D", "L04AA40*", "UNASSIGN", "B05B A03"):
            self.assertFalse(atc(code), code)
        eu = re.compile(qa.VOCAB_PATTERNS["EU product number"]).fullmatch
        for code in ("EU/1/96/011/001-004", "EU/1/17/1235", "EU/1/17/1235/001", "EU/1/96/005/002,004",
                     "EU/1/95/001/9,12,28", "EU/1/96/007/002,020-021", "EU/1/99/123/001-004, 006"):
            self.assertTrue(eu(code), code)
        for code in ("EU/1/17/1235/", "EU/1/99/123/01- -04", "EU/3/99/123"):
            self.assertFalse(eu(code), code)
        schema = table([{"name": "atc_code", "type": "string", "x_vocabulary": "ATC"}])
        rows = [["A10AB04;A10AD04"], ["N04; N04BX04"], ["N04;VO4D"], ["QC07FB12"]]
        d = Path(self.tmp.name) / "joined"
        make_release(d, {"one": (schema, rows)})
        cv = qa.audit(d, registry={}, known={})["datasets"]["one"]["code_validity"]["atc_code"]
        self.assertEqual((cv["checked"], cv["valid_ratio"], cv["examples_invalid"]), (4, 0.75, ["N04;VO4D"]))

    def test_completeness_placeholders_always_empty(self):
        c = self.d["completeness"]
        self.assertEqual((c["id"], c["status"], c["blank"], c["lei"]), (1.0, 0.3333, 0.0, 0.6667))
        self.assertNotIn("holder_org_group", c)  # release-time column
        self.assertEqual(self.d["placeholders"], {"status": {"Unknown": 1, "until": "2.0.0"}})
        self.assertEqual(self.d["always_empty"], ["blank"])

    def test_type_conformance_and_uniqueness(self):
        tc = self.d["type_conformance"]
        self.assertEqual(set(tc), {"n"})
        self.assertEqual((tc["n"]["declared"], tc["n"]["checked"], tc["n"]["errors"]), ("integer", 2, 1))
        self.assertFalse(self.d["pk_unique"])
        self.assertEqual(self.d["score"]["uniqueness"], round(1 - 1 / 3, 3))
        self.assertEqual(self.d["exact_duplicates_after_drop"], 0)

    def test_org_coverage_fffd_and_known_issues(self):
        self.assertEqual(self.d["org_group_coverage"], {"holder": 0.5})
        self.assertEqual(self.d["replacement_characters"], {"title": 1})
        self.assertEqual(self.d["known_issues"], ["Titles lost characters at the source."])

    def test_scores(self):
        s = self.d["score"]
        for k, v in s.items():
            self.assertTrue(0 <= v <= 1, k)
        self.assertEqual(s["overall"], round((s["completeness"] + s["validity"] + s["uniqueness"]
                                              + s["timeliness"]) / 4, 3))
        # checked values: n 2 cells (1 bad), lei 2 (1), atc_codes 3 items (1), code 2 (1)
        self.assertEqual(s["validity"], round(1 - 4 / 9, 3))
        self.assertEqual(s["timeliness"], 1.0)

    def test_freshness_against_release_time(self):
        cat = json.loads((self.dist / "catalog.json").read_text(encoding="utf-8"))
        cat["datasets"][0]["retrieved"] = "2026-11-23T05:00:00+00:00"  # 14 days before the release
        (self.dist / "catalog.json").write_text(json.dumps(cat), encoding="utf-8")
        d = qa.audit(self.dist, registry=self.registry, known={})["datasets"]["demo_set"]
        self.assertEqual((d["freshness"]["age_days"], d["freshness"]["cadence_days"], d["freshness"]["stale"]),
                         (14.0, 7.0, True))
        self.assertIn("14.0 days before the release", d["freshness"]["stale_reason"])
        self.assertEqual(d["score"]["timeliness"], 0.5)
        reg = {"demo_set": {"cadence": "P30D", "stale_reason": "Documented outage."}}
        d = qa.audit(self.dist, registry=reg, known={})["datasets"]["demo_set"]
        self.assertEqual((d["freshness"]["stale"], d["freshness"]["stale_reason"], d["score"]["timeliness"]),
                         (True, "Documented outage.", 1.0))
        # the published known issue wins over the registry's operator note (the card shows it once)
        known = {"demo_set": [{"dataset": "demo_set", "kind": "stale", "fields": [], "text": "Source outage."}]}
        d = qa.audit(self.dist, registry=reg, known=known)["datasets"]["demo_set"]
        self.assertEqual((d["freshness"]["stale_reason"], d["known_issues"]), ("Source outage.", ["Source outage."]))
        self.assertIsNone(d["freshness"]["source_updated"])  # null when the source gives no date (as provenance.json)

    def test_spec_keys_come_first_in_order(self):
        spec_order = ["records", "fields", "primary_key", "pk_unique", "exact_duplicates_dropped", "freshness",
                      "completeness", "type_conformance", "code_validity", "placeholders", "always_empty",
                      "org_group_coverage", "score", "known_issues"]
        self.assertEqual(list(self.d)[:len(spec_order)], spec_order)
        q = qa.finish(self.q, qa.gate(self.q, None, known={}))
        self.assertEqual(list(q)[:5], ["standard", "release", "version", "summary", "datasets"])
        self.assertNotIn("missing_csv", q)

    def test_text_hygiene_ragged_rows_and_descriptions(self):
        schema = table([{"name": "id", "type": "string", "description": "Row id"},
                        {"name": "note", "type": "string"}], primaryKey=["id"])
        rows = [["1", "CafÃ© 25 Â¿C"], ["2", "A &amp; B"], ["3", "bell\x07here"], ["4", "fine"],
                ["5", "line\nbreak and\ttab"], ["6", "x", "extra"]]
        dist = make_release(Path(self.tmp.name) / "text", {"text_set": (schema, rows)})
        d = qa.audit(dist, registry={}, known={})["datasets"]["text_set"]
        ti = d["text_issues"]
        self.assertEqual(set(ti), {"mojibake", "html_entities", "control_characters"})
        self.assertEqual(ti["mojibake"]["note"]["cells"], 1)
        self.assertEqual(ti["html_entities"]["note"], {"cells": 1, "examples": ["A &amp; B"]})
        self.assertEqual(ti["control_characters"]["note"]["examples"], ["bell\\x07here"])  # escaped, readable
        self.assertEqual(d["ragged_rows"], 1)
        self.assertEqual(d["fields_without_description"], ["note"])
        self.assertNotIn("text_issues", self.d)  # line breaks and tabs are allowed; U+FFFD is counted on its own
        q = qa.finish(qa.audit(dist, registry={}, known={}), {"result": "pass", "blocking": [], "warnings": [],
                                                              "accepted": []})
        md = qa.markdown(q)
        self.assertIn("Cells with html entities in `note`: 1", md)
        self.assertIn("Rows with the wrong number of cells: 1", md)

    def test_cadence_parsing(self):
        self.assertEqual(qa.cadence_days({"cadence": "P7D"}), 7.0)
        self.assertEqual(qa.cadence_days({"cadence": "P1W"}), 7.0)
        self.assertEqual(qa.cadence_days({"cadence": "P1M"}), 30.0)
        self.assertEqual(qa.cadence_days({}), 7.0)


# ---------------------------------------------------------------------------------------------- G8

class TestGateG8(unittest.TestCase):

    def report(self, **over):
        d = {"records": 10, "always_empty": [], "completeness": {"a": 1.0, "b": 1.0},
             "code_validity": {"a": {"vocabulary": "ATC", "valid_ratio": 0.99, "examples_invalid": []}},
             "org_group_coverage": {"b": 0.8}, "exact_duplicates_after_drop": 0,
             "freshness": {"stale": False, "stale_reason": ""}}
        d.update(over)
        return {"datasets": {"demo_set": d}, "missing_csv": []}

    def test_clean_with_previous_passes(self):
        g = qa.gate(self.report(), self.report(), known={})
        self.assertEqual((g["result"], g["blocking"], g["warnings"]), ("pass", [], []))

    def test_exact_duplicates_left_block(self):
        g = qa.gate(self.report(exact_duplicates_after_drop=1), self.report(), known={})
        self.assertEqual(g["result"], "fail")
        self.assertIn("1 exact duplicate rows left", g["blocking"][0])

    def test_new_always_empty_column_blocks_unless_known(self):
        cur = self.report(always_empty=["b"], completeness={"a": 1.0, "b": 0.0})
        g = qa.gate(cur, self.report(), known={})
        self.assertEqual(g["result"], "fail")
        self.assertIn("demo_set.b: always empty", g["blocking"][0])
        known = {"demo_set": [{"kind": "always_empty", "fields": ["b"], "text": "left blank by the publisher"}]}
        g = qa.gate(cur, self.report(), known=known)
        self.assertEqual((g["result"], g["blocking"], len(g["accepted"])), ("pass", [], 1))
        prev = self.report(always_empty=["b"], completeness={"a": 1.0, "b": 0.0})  # empty before too: not new
        self.assertEqual(qa.gate(cur, prev, known={})["blocking"], [])
        new_col = self.report(always_empty=["c"], completeness={"a": 1.0, "b": 1.0, "c": 0.0})
        self.assertIn("is a new column", qa.gate(new_col, self.report(), known={})["blocking"][0])

    def test_without_previous_no_comparison(self):
        g = qa.gate(self.report(always_empty=["b"]), None, known={})
        self.assertEqual((g["result"], g["blocking"]), ("warn", []))
        self.assertIn("no previous quality report", g["warnings"][0])

    def test_code_validity_drop_warns(self):
        prev = self.report()
        cur = self.report(code_validity={"a": {"vocabulary": "ATC", "valid_ratio": 0.93, "examples_invalid": ["X"]}})
        g = qa.gate(cur, prev, known={})
        self.assertEqual((g["result"], g["blocking"]), ("warn", []))
        self.assertIn("code validity (ATC) fell from 99.0% to 93.0%", g["warnings"][0])
        cur = self.report(code_validity={"a": {"vocabulary": "ATC", "valid_ratio": 0.95, "examples_invalid": []}})
        self.assertEqual(qa.gate(cur, prev, known={})["result"], "pass")  # 4 points: within the threshold

    def test_org_coverage_drop_warns_and_stale_warns(self):
        g = qa.gate(self.report(org_group_coverage={"b": 0.65}), self.report(), known={})
        self.assertIn("organisation-group coverage fell", g["warnings"][0])
        self.assertEqual(qa.gate(self.report(org_group_coverage={"b": 0.75}), self.report(), known={})["result"],
                         "pass")
        stale = self.report(freshness={"stale": True, "stale_reason": "outage"})
        self.assertEqual(qa.gate(stale, self.report(), known={})["warnings"], ["demo_set: stale (outage)"])

    def test_dataset_gone_warns(self):
        prev = self.report()
        prev["datasets"]["old_set"] = prev["datasets"]["demo_set"]
        g = qa.gate(self.report(), prev, known={})
        self.assertIn("old_set: in the previous report but not in this release", g["warnings"])

    def test_no_rows_warns(self):
        g = qa.gate(self.report(records=0), self.report(), known={})
        self.assertEqual(g["warnings"], ["demo_set: the CSV has no rows"])

    def test_new_text_issue_warns(self):
        found = {"mojibake": {"a": {"cells": 3, "examples": ["CafÃ©"]}}}
        g = qa.gate(self.report(text_issues=found), self.report(), known={})
        self.assertEqual(g["result"], "warn")
        self.assertIn("demo_set.a: 3 cells with mojibake, none in the previous report", g["warnings"][0])
        self.assertEqual(qa.gate(self.report(text_issues=found), self.report(text_issues=found), known={})["result"],
                         "pass")


# ---------------------------------------------------------------------------------------------- fixture release

class TestFixtureRelease(unittest.TestCase):
    """The fixture release (one exact duplicate row added to hpra_medicines, dropped by the release): quality.json
    and quality.md, provenance.json and the CHANGELOG schema section; a second release into the same folder is
    compared with the first (G7)."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        sample = fx.load_sample()
        cls.override = {"hpra_medicines": copy.deepcopy(sample["hpra_medicines"])
                        + copy.deepcopy(sample["hpra_medicines"][:1])}
        cls.out = fx.collect(root / "out", override=cls.override, sample=sample)
        cls.dist = root / "dist" / "v1"
        cls.result = build(cls.out, cls.dist)
        cls.catalog = json.loads((cls.dist / "catalog.json").read_text(encoding="utf-8"))
        cls.qdir = root / "quality"
        with contextlib.redirect_stdout(io.StringIO()):
            cls.q, cls.code = qa.run(cls.dist, previous=None, out=cls.qdir)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def copy_dist(self, name):
        target = Path(self.tmp.name) / name
        shutil.copytree(self.dist, target)
        return target

    # quality.json on a real release folder
    def test_quality_top_level(self):
        q = self.q
        self.assertEqual((q["standard"], q["release"], q["version"]),
                         ("ADS-1", self.catalog["release"], self.catalog["version"]))
        self.assertEqual(list(q)[:4], ["standard", "release", "version", "summary"])
        s = q["summary"]
        self.assertEqual(set(s), {"datasets", "records", "gates", "stale", "score_median"})
        self.assertEqual(s["datasets"], len(self.catalog["datasets"]))
        self.assertEqual(s["records"], sum(d["records"] for d in self.catalog["datasets"]))
        # G7 as the release recorded it in CHANGELOG.md; G8 warn: no previous report, EEA stale
        self.assertEqual(s["gates"], {"G2": "pass", "G7": "no previous release", "G8": "warn"})
        self.assertEqual(self.code, 0)
        self.assertIn("eea_industrial_emissions_ireland", s["stale"])
        self.assertTrue((self.qdir / "quality.json").exists() and (self.qdir / "quality.md").exists())
        self.assertFalse((self.dist / "quality.json").exists())  # --out was given

    def test_every_dataset_entry(self):
        self.assertEqual(set(self.q["datasets"]), set(ALL) - set(held_sources()))
        for key, d in self.q["datasets"].items():
            self.assertTrue(SPEC_DATASET_KEYS <= set(d), key)
            self.assertEqual(d["exact_duplicates_after_drop"], 0, key)
            schema = json.loads((self.dist / key / "schema.json").read_text(encoding="utf-8"))
            vocab = {f["name"] for f in schema["fields"] if f.get("x_vocabulary")}
            self.assertEqual(set(d["code_validity"]), vocab, key)  # never guessed from column names
            for name, tc in d["type_conformance"].items():
                self.assertTrue(tc["declared"] != "string" or tc.get("format") == "uri", (key, name))
        self.assertEqual(self.q["datasets"]["hpra_medicines"]["exact_duplicates_dropped"], 1)
        self.assertNotIn("atc_name", self.q["datasets"]["nl_gip_medicine_use"]["code_validity"])

    def test_known_issues_reach_the_report(self):
        ds = self.q["datasets"]
        self.assertIn("U+FFFD", ds["fda_drug_recalls"]["known_issues"][0])
        self.assertIn("U+FFFD", ds["openalex_europe_pharma"]["known_issues"][0])
        self.assertIn("HTTP 403", ds["eea_industrial_emissions_ireland"]["known_issues"][0])
        self.assertTrue(ds["eea_industrial_emissions_ireland"]["freshness"]["stale"])
        for key, field in (("hc_approvals", "therapeutic_class"), ("ema_psusa", "related_medicines"),
                           ("fda_purple_book", "exclusivity_expiry")):
            self.assertIn(field, ds[key]["known_issues"][0])

    def test_known_issues_file(self):
        path = ROOT / "sources" / "known_issues.json"
        text = path.read_text(encoding="utf-8")
        doc = json.loads(text)
        self.assertEqual(text, json.dumps(doc, ensure_ascii=False, indent=1) + "\n")  # the repo's JSON format
        for issue in doc["issues"]:
            self.assertIn(issue["dataset"], ALL)
            self.assertIn(issue["kind"], ("source_characters", "stale", "always_empty"))
            self.assertRegex(issue["checked"], r"^\d{4}-\d{2}-\d{2}$")
            schema = json.loads((SCHEMA_DIR / f"{issue['dataset']}.json").read_text(encoding="utf-8"))
            names = {f["name"] for f in schema["fields"]}
            self.assertTrue(set(issue["fields"]) <= names, issue)

    def test_quality_md(self):
        md = (self.qdir / "quality.md").read_text(encoding="utf-8")
        for text in ("# Airmid Éireann: data quality report", "## Gate G8: warn", "## Thresholds", "## Scores",
                     "| `hpra_medicines` |", "more than 5 points", "more than 10 points"):
            self.assertIn(text, md)

    def test_g8_blocks_a_duplicate_left_in_a_csv(self):
        d = self.copy_dist("dup")
        key = "ema_shortages"
        header, rows = read_csv(d / key / f"{key}.csv")
        write_csv(d / key / f"{key}.csv", header, rows + rows[:1])
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = qa.main(["--dist", str(d), "--quiet", "--previous", str(self.qdir / "quality.json")])
        self.assertEqual(code, 2)
        self.assertIn(f"block {key}: 1 exact duplicate rows left", out.getvalue())
        q = json.loads((d / "quality.json").read_text(encoding="utf-8"))
        self.assertEqual(q["summary"]["gates"]["G8"], "fail")

    def test_catalog_gets_the_quality_scores(self):
        """ADS-1 section 2.1: catalog.json gets each dataset's summary score when the report goes into the release
        folder (never when --out writes it elsewhere)."""
        self.assertNotIn("quality", self.catalog["datasets"][0])  # the fixture run used --out
        d = self.copy_dist("stamp")
        with contextlib.redirect_stdout(io.StringIO()):
            q, _ = qa.run(d)
        cat = json.loads((d / "catalog.json").read_text(encoding="utf-8"))
        self.assertEqual(cat["quality_url"], "https://priyalifescience.com/opendata/airmid/v1/quality.json")
        for entry in cat["datasets"]:
            self.assertEqual(entry["quality"], q["datasets"][entry["key"]]["score"]["overall"], entry["key"])
        before = self.catalog
        self.assertEqual([{k: v for k, v in e.items() if k != "quality"} for e in cat["datasets"]], before["datasets"])

    def test_g8_blocks_a_new_always_empty_column(self):
        d = self.copy_dist("empty")
        key, field = "hpra_medicines", "active_substances"
        self.assertGreater(self.q["datasets"][key]["completeness"][field], 0)
        header, rows = read_csv(d / key / f"{key}.csv")
        i = header.index(field)
        write_csv(d / key / f"{key}.csv", header, [r[:i] + [""] + r[i + 1:] for r in rows])
        with contextlib.redirect_stdout(io.StringIO()):
            q, code = qa.run(d, previous=self.qdir / "quality.json")
        self.assertEqual(code, 2)
        self.assertEqual(q["g8"]["blocking"], [f"{key}.{field}: always empty in this release; it had a value in "
                                               f"100.0% of rows in the previous report"])

    def test_previous_release_folder_is_audited_read_only(self):
        d = self.copy_dist("prev")
        before = sorted(p.name for p in d.iterdir())
        prev = qa.load_previous(d)
        self.assertEqual(prev["summary"]["datasets"], self.q["summary"]["datasets"])
        self.assertEqual(sorted(p.name for p in d.iterdir()), before)  # nothing written there

    def test_previous_release_from_before_ads1_uses_the_repository_schemas(self):
        """A 1.8-style folder (no schema.json, an all-string datapackage.json) is audited with the repository
        schemas, so its code validity and always-empty columns can be compared."""
        d = self.copy_dist("legacy")
        key = "hpra_medicines"
        (d / key / "schema.json").unlink()
        q = qa.audit(d)
        entry = q["datasets"][key]
        self.assertIn("repository schema", entry["schema_source"])
        self.assertIn("atc_codes", entry["code_validity"])

    def test_cli_errors(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(qa.main(["--dist", str(Path(self.tmp.name) / "nowhere")]), 1)

    def test_provenance_helpers(self):
        self.assertEqual(prov.modification_notes(
            "Source: Eurostat. Compiled into long format by Airmid Éireann. Data modified by Airmid Éireann (filtered "
            "and reshaped). Eurostat has no responsibility for this reuse."),
            ["Compiled into long format by Airmid Éireann.",
             "Data modified by Airmid Éireann (filtered and reshaped)."])
        self.assertEqual(prov.modification_notes("Source: HPRA, CC BY 4.0."), [])
        # changes stated in other words (registry attributions, 1.9.0)
        self.assertEqual(prov.modification_notes(
            "Source: SEC EDGAR. Filtered to 8-K items 1.01 and 2.01 by Airmid Éireann. Not endorsed by the SEC."),
            ["Filtered to 8-K items 1.01 and 2.01 by Airmid Éireann."])
        self.assertEqual(prov.modification_notes(
            "Source: NTPF. © National Treatment Purchase Fund. Repeated rows in the source files were summed; "
            "nothing else was changed."),
            ["Repeated rows in the source files were summed; nothing else was changed."])
        self.assertEqual(prov.modification_notes(
            "Source: CMS, national totals summed by NDC product and year by Airmid Éireann; product names from the "
            "U.S. FDA National Drug Code Directory. Not endorsed by CMS or FDA."),
            ["Source: CMS, national totals summed by NDC product and year by Airmid Éireann; product names from the "
             "U.S. FDA National Drug Code Directory."])
        self.assertEqual(prov.modification_notes("Data provided by the U.S. FDA. Not endorsed by the FDA."), [])
        with tempfile.TemporaryDirectory() as t:
            self.assertEqual(prov.git_state(Path(t)), {"commit": None, "dirty": None, "from": None})
            (Path(t) / "REVISION").write_text("d3f68f0493c89fc6c3dd30403b7d37152c46b701\n", encoding="utf-8")
            self.assertEqual(prov.git_state(Path(t)), {"commit": "d3f68f0493c89fc6c3dd30403b7d37152c46b701",
                                                       "dirty": None, "from": "REVISION file"})
            (Path(t) / "REVISION").write_text("not a commit\n", encoding="utf-8")
            self.assertIsNone(prov.git_state(Path(t))["commit"])

    # provenance.json
    def test_provenance(self):
        p = json.loads((self.dist / "provenance.json").read_text(encoding="utf-8"))
        self.assertEqual((p["standard"], p["release"], p["version"]),
                         ("ADS-1", self.catalog["release"], self.catalog["version"]))
        self.assertEqual(p["@context"], {"prov": "http://www.w3.org/ns/prov#"})
        act = p["prov:wasGeneratedBy"]
        self.assertTrue(act["software"].startswith("airmed "))
        self.assertEqual(act["prov:startedAtTime"], self.catalog["release"])
        self.assertIn("prov:endedAtTime", act)
        self.assertEqual(set(act["code_sha256"]), set(prov.SHARED_CODE))
        self.assertEqual(set(p["datasets"]), {d["key"] for d in self.catalog["datasets"]})
        for entry in self.catalog["datasets"]:
            key = entry["key"]
            d = p["datasets"][key]
            mod = ALL[key]
            self.assertEqual(d["prov:wasGeneratedBy"]["module"], mod.__name__)
            self.assertEqual(d["prov:wasGeneratedBy"]["sha256"],
                             hashlib.sha256(Path(mod.__file__).read_bytes()).hexdigest())
            self.assertEqual(d["prov:generatedAtTime"], entry["retrieved"])
            self.assertEqual(d["prov:wasDerivedFrom"]["endpoint"], entry["source_endpoint"])
            self.assertEqual(d["transformations"][0]["attribution"], entry["attribution"])
        steps = p["datasets"]["hpra_medicines"]["transformations"]
        self.assertEqual(steps[0]["modifications_stated"],
                         ["Changed by Airmid Éireann: one row per product licence, selected fields."])
        self.assertEqual(steps[2], {"step": "release", "exact_duplicate_rows_dropped": 1})
        self.assertIn({"step": "release", "column_added": ROW_ID,
                       "how": "first 16 hex characters of the SHA-256 of the canonical row (ADS-1 section 4.3)"},
                      p["datasets"]["faers_counts"]["transformations"])

    # G7 in the release
    def test_first_release_changelog_says_baseline(self):
        text = (self.dist / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn("## Schema changes", text)
        self.assertIn("No previous release to compare with", text)
        self.assertEqual(self.result["g7"], "no previous release")

    def schemas_with(self, name, key, change):
        schemas = Path(self.tmp.name) / name
        shutil.copytree(SCHEMA_DIR, schemas)
        s = json.loads((schemas / f"{key}.json").read_text(encoding="utf-8"))
        change(s)
        (schemas / f"{key}.json").write_text(json.dumps(s, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        return schemas

    def test_second_release_refused_on_an_incompatible_retype(self):
        d = self.copy_dist("g7_refused")
        release_before = json.loads((d / "catalog.json").read_text(encoding="utf-8"))["release"]

        def loosen(s):  # date -> string: typed readers would lose the date type
            next(f for f in s["fields"] if f["name"] == "authorised_date")["type"] = "string"
        schemas = self.schemas_with("schemas_loose", "hpra_medicines", loosen)
        with self.assertRaises(ReleaseRefused) as cm:
            build(self.out, d, schema_dir=schemas)
        self.assertIn("G7:", str(cm.exception))
        self.assertIn("`hpra_medicines`: `authorised_date` date -> string: incompatible type change", str(cm.exception))
        self.assertEqual(json.loads((d / "catalog.json").read_text(encoding="utf-8"))["release"], release_before)

    def test_second_release_lists_compatible_changes(self):
        d = self.copy_dist("g7_ok")

        def widen(s):  # integer -> number: every integer stays a valid number
            next(f for f in s["fields"] if f["name"] == "reports")["type"] = "number"
        schemas = self.schemas_with("schemas_widen", "faers_counts", widen)
        res = build(self.out, d, schema_dir=schemas)
        self.assertEqual(res["g7"], "pass")
        text = (d / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn("Gate G7: pass.", text)
        self.assertIn("### Other compatible type changes", text)
        self.assertIn("- `faers_counts`: `reports` integer -> number", text)
        self.assertEqual(qa.g7_result(d), "pass")
        self.assertIsNone(qa.g7_result(Path(self.tmp.name) / "nowhere"))


# ---------------------------------------------------------------------------------------------- G7, synthetic

class TestSchemaDiff(unittest.TestCase):
    FIELDS = [{"name": "id", "type": "string"}, {"name": "day", "type": "date"}, {"name": "n", "type": "integer"}]
    ROWS = [["a", "2026-01-01", "1"], ["b", "2026-01-02", "2"]]

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def release(self, name, fields=None, rows=None, pk=("id",), version="1.9.0+data.2026-12-07", legacy=False,
                g2=None, key="demo_set"):
        fields = copy.deepcopy(fields if fields is not None else self.FIELDS)
        schema = table(fields, **({"primaryKey": list(pk)} if pk else {}))
        if g2 is None:
            g2 = {key: {"fields_with_errors": {}}}
        return make_release(self.root / name, {key: (schema, rows if rows is not None else self.ROWS)},
                            version=version, legacy=legacy, g2=g2)

    def compare(self, old, new, **kw):
        return sd.compare(old, new, **kw)

    def test_same_schema_passes(self):
        r = self.compare(self.release("a"), self.release("b"))
        self.assertEqual((r["result"], r["incompatible"], r["datasets"]), ("pass", [], {}))
        self.assertIn("No schema changes.", sd.changelog_lines(r))

    def test_field_added_at_the_end(self):
        new = self.release("b", self.FIELDS + [{"name": "extra", "type": "boolean", "trueValues": ["True"],
                                                "falseValues": ["False"]}], [r + ["True"] for r in self.ROWS])
        r = self.compare(self.release("a"), new)
        self.assertEqual(r["result"], "pass")
        self.assertIn("- `demo_set`: `extra` (boolean)", sd.changelog_lines(r))

    def test_removed_renamed_reordered_and_inserted_fields_refused(self):
        old = self.release("a")
        cases = {
            "removed": (self.FIELDS[:2], [r[:2] for r in self.ROWS], "field `n` removed"),
            "renamed": (self.FIELDS[:2] + [{"name": "count", "type": "integer"}], self.ROWS,
                        "field `n` renamed to `count`"),
            "reordered": ([self.FIELDS[0], self.FIELDS[2], self.FIELDS[1]], [[r[0], r[2], r[1]] for r in self.ROWS],
                          "existing columns reordered"),
            "inserted": ([self.FIELDS[0], {"name": "x", "type": "string"}] + self.FIELDS[1:],
                         [[r[0], "x"] + r[1:] for r in self.ROWS], "new column(s) `x` placed before existing columns"),
        }
        for name, (fields, rows, text) in cases.items():
            r = self.compare(old, self.release(name, fields, rows))
            self.assertEqual(r["result"], "refused", name)
            self.assertTrue(any(text in x for x in r["incompatible"]), (name, r["incompatible"]))

    def test_type_changes(self):
        old = self.release("a")
        loose = [self.FIELDS[0], {"name": "day", "type": "string"}, self.FIELDS[2]]
        r = self.compare(old, self.release("loose", loose))
        self.assertEqual(r["result"], "refused")
        self.assertIn("`demo_set`: `day` date -> string: incompatible type change", r["incompatible"])
        unrelated = [self.FIELDS[0], {"name": "day", "type": "integer"}, self.FIELDS[2]]
        self.assertEqual(self.compare(old, self.release("unrelated", unrelated))["result"], "refused")
        wide = self.FIELDS[:2] + [{"name": "n", "type": "number"}]
        r = self.compare(old, self.release("wide", wide))
        self.assertEqual(r["result"], "pass")
        self.assertEqual(r["datasets"]["demo_set"]["retyped"], [{"field": "n", "old": "integer", "new": "number"}])

    def test_string_becoming_typed_needs_every_value_to_parse(self):
        old = self.release("a", [self.FIELDS[0], {"name": "day", "type": "string"}, self.FIELDS[2]])
        r = self.compare(old, self.release("ok"))
        self.assertEqual(r["result"], "pass")
        self.assertEqual(r["datasets"]["demo_set"]["typed"], [{"field": "day", "old": "string", "new": "date"}])
        bad_g2 = {"demo_set": {"fields_with_errors": {"day": {"by_reason": {"type": 3}}}}}
        r = self.compare(old, self.release("bad", g2=bad_g2))
        self.assertEqual(r["result"], "refused")
        self.assertIn("`demo_set`: `day` string -> date: 3 values do not parse (G2)", r["incompatible"])
        no_g2 = self.release("no_g2")
        (no_g2 / "g2.json").unlink()
        r = self.compare(old, no_g2)
        self.assertEqual(r["result"], "refused")
        self.assertIn("no G2 result shows that every value parses", r["incompatible"][0])
        pattern_only = {"demo_set": {"fields_with_errors": {"day": {"by_reason": {"pattern": 2}}}}}
        self.assertEqual(self.compare(old, self.release("pattern", g2=pattern_only))["result"], "pass")

    def test_string_becoming_a_list_needs_safe_items(self):
        old = self.release("a", [self.FIELDS[0], {"name": "day", "type": "string"}, self.FIELDS[2]])
        as_list = [self.FIELDS[0], {"name": "day", "type": "list", "delimiter": "; ", "itemType": "string"},
                   self.FIELDS[2]]
        self.assertEqual(self.compare(old, self.release("list_ok", as_list))["result"], "pass")
        unsafe = {"demo_set": {"fields_with_errors": {}, "list_delimiter_unsafe": {"day": {"cells": 2}}}}
        r = self.compare(old, self.release("list_bad", as_list, g2=unsafe))
        self.assertEqual(r["result"], "refused")
        self.assertIn("`demo_set`: `day` string -> list<string>: 2 values do not parse (G2)", r["incompatible"])

    def test_primary_key(self):
        old = self.release("a")
        r = self.compare(old, self.release("pk", pk=("id", "day")))
        self.assertEqual(r["result"], "refused")
        self.assertIn("`demo_set`: primary key changed from ['id'] to ['id', 'day']", r["incompatible"])
        r = self.compare(self.release("nokey", pk=()), self.release("key"))
        self.assertEqual(r["result"], "pass")
        self.assertEqual(r["datasets"]["demo_set"]["primary_key"]["change"], "declared")

    def test_major_version_allows_incompatible_changes(self):
        old = self.release("a")
        r = self.compare(old, self.release("v2", self.FIELDS[:2], [r[:2] for r in self.ROWS],
                                           version="2.0.0+data.2027-01-04"))
        self.assertEqual((r["result"], r["major_bump"]), ("allowed", True))
        lines = sd.changelog_lines(r)
        self.assertIn("### Incompatible changes (allowed by the MAJOR version change)", lines)

    def test_release_time_columns(self):
        old = self.release("a", self.FIELDS + [{"name": ROW_ID, "type": "string"}], [r + ["0" * 16] for r in self.ROWS],
                           pk=(ROW_ID,))
        appended = self.FIELDS + [{"name": "extra", "type": "string"}, {"name": ROW_ID, "type": "string"}]
        r = self.compare(old, self.release("b", appended, [r + ["x", "0" * 16] for r in self.ROWS], pk=(ROW_ID,)))
        self.assertEqual(r["result"], "pass")  # a new source column goes before the release-time airmid_row_id
        r = self.compare(old, self.release("c"))  # a natural key replaces airmid_row_id
        self.assertEqual(r["result"], "refused")
        self.assertIn(f"`demo_set`: release-time column `{ROW_ID}` removed", r["incompatible"])

    def test_baseline_from_a_release_before_ads1(self):
        """1.8.x: no schema.json, every field a string in datapackage.json, no key. Fields typed now are listed."""
        old = self.release("v181", version="1.8.1", legacy=True, pk=())
        r = self.compare(old, self.release("b"))
        self.assertEqual((r["result"], r["baseline"], r["old"]["version"]), ("pass", ["demo_set"], "1.8.1"))
        ch = r["datasets"]["demo_set"]
        self.assertEqual([t["field"] for t in ch["typed"]], ["day", "n"])
        self.assertEqual(ch["primary_key"]["change"], "declared")
        text = "\n".join(sd.changelog_lines(r))
        self.assertIn("no typed schema for 1 dataset(s)", text)
        self.assertIn("- `demo_set`: `day` date, `n` integer", text)
        self.assertIn("### Primary keys declared", text)
        # the same from a catalog.json alone (names only)
        cat_only = self.root / "cat_only"
        cat_only.mkdir()
        shutil.copy(old / "catalog.json", cat_only / "catalog.json")
        r = self.compare(cat_only, self.release("c"))
        self.assertEqual((r["result"], r["baseline"]), ("pass", ["demo_set"]))
        # field names as bare strings (an older catalog shape)
        cat = json.loads((cat_only / "catalog.json").read_text(encoding="utf-8"))
        cat["datasets"][0]["fields"] = [f["name"] for f in cat["datasets"][0]["fields"]]
        (cat_only / "catalog.json").write_text(json.dumps(cat), encoding="utf-8")
        self.assertEqual(self.compare(cat_only, self.release("d"))["result"], "pass")

    def test_check_old_values(self):
        rows = [["a", "01/02/2026", "1"], ["b", "2026-01-02", "2"]]
        old = self.release("v181", rows=rows, version="1.8.1", legacy=True, pk=())
        new = self.release("b")
        self.assertEqual(self.compare(old, new)["result"], "pass")
        r = self.compare(old, new, check_old_values=True)
        self.assertEqual(r["result"], "refused")
        self.assertIn("1 values of the previous release do not parse, e.g. ['01/02/2026']", r["incompatible"][0])

    def test_new_and_removed_datasets(self):
        old = self.release("a", key="old_set")
        # a source on hold may leave the release
        r = self.compare(old, self.release("b"), held={"old_set"})
        self.assertEqual((r["result"], r["removed_datasets"]), ("pass", ["old_set"]))
        # otherwise a dataset that left (removed, or renamed to demo_set) is a MAJOR change (ADS-1 section 4.5)
        refused = self.compare(old, self.release("b2"))
        self.assertEqual((refused["result"], refused["removed_datasets"]), ("refused", ["old_set"]))
        self.assertIn("old_set: dataset no longer in the release", refused["incompatible"][0])
        self.assertEqual(self.compare(self.release("a2", key="old_set", version="1.9.0"),
                                      self.release("b3", version="2.0.0"))["result"], "allowed")
        self.assertEqual(r["new_datasets"], [{"key": "demo_set", "fields": 3}])
        text = "\n".join(sd.changelog_lines(r))
        self.assertIn("### New datasets\n\n- `demo_set` (3 fields)", text)
        self.assertIn("### Datasets no longer in the release\n\n- `old_set`", text)

    def test_cli(self):
        old = self.release("a")
        bad = self.release("bad", self.FIELDS[:2], [r[:2] for r in self.ROWS])
        out = self.root / "diff.json"
        with contextlib.redirect_stdout(io.StringIO()) as so, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(sd.main(["--old", str(old), "--new", str(bad), "--json", str(out)]), 2)
            self.assertEqual(sd.main(["--old", str(old), "--new", str(self.release("ok"))]), 0)
        self.assertIn("## Schema changes", so.getvalue())
        self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["result"], "refused")


if __name__ == "__main__":
    unittest.main()
