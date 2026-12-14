"""ADS-1 phase G: the release gate's pass/fail logic (tools/gate/run_gate.py). Offline and without the validators:
the frictionless, mlcroissant and pySHACL results are given as the plain structures the gate builds from them.

Covered: G3 (valid flag, package and task errors, one task per resource), G4 (load errors, too few records, warnings
counted only), G5 (only the documented spdx:algorithm vocabulary defect is ignored, any other Violation fails in every
group, warnings never fail, JSON-LD/Turtle copies must match, only the 5 documented dangling links may be dropped,
vendored shape hashes), G6 document list, the link check, the G2/G7/G8 re-check of quality.json, and main(): exit
codes, the reports folder outside the release, gate_report.json."""

import importlib.util
import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _gate():
    spec = importlib.util.spec_from_file_location("run_gate", ROOT / "tools" / "gate" / "run_gate.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gate = _gate()
BASE = "https://priyalifescience.com/opendata/airmid/v1/"
SPDX_SHA256 = "http://spdx.org/rdf/terms#checksumAlgorithm_sha256"


def fl_task(name, valid=True, errors=()):
    return {"name": name, "place": f"{name}/{name}.csv", "valid": valid, "errors": list(errors)}


def shacl(group, severity="Violation", path="http://purl.org/dc/terms/title", value="", component="MinCountConstraintComponent"):
    return {"group": group, "severity": severity, "path": path, "value": value, "focus": "https://x/ds",
            "component": component, "message": "m"}


def spdx(group="vocab", value=SPDX_SHA256):
    return shacl(group, path="http://spdx.org/rdf/terms#algorithm", value=value, component="NodeConstraintComponent")


class TestG3(unittest.TestCase):
    def report(self, tasks, valid=True, errors=()):
        return {"valid": valid, "stats": {"tasks": len(tasks), "errors": 0, "warnings": 0, "seconds": 1.0},
                "errors": list(errors), "tasks": tasks}

    def test_valid_report_passes(self):
        r = gate.evaluate_frictionless(self.report([fl_task("a"), fl_task("b")]), 2)
        self.assertEqual(r["result"], "pass", r["problems"])

    def test_invalid_task_fails(self):
        bad = fl_task("b", valid=False, errors=[{"type": "type-error", "message": "row 3: not an integer"}])
        r = gate.evaluate_frictionless(self.report([fl_task("a"), bad], valid=False), 2)
        self.assertEqual(r["result"], "fail")
        self.assertTrue(any("type-error" in p for p in r["problems"]))

    def test_package_error_fails_even_if_valid_says_true(self):
        r = gate.evaluate_frictionless(self.report([fl_task("a")], errors=[{"type": "package-error", "note": "x"}]), 1)
        self.assertEqual(r["result"], "fail")

    def test_task_with_errors_but_valid_true_fails(self):
        r = gate.evaluate_frictionless(self.report([fl_task("a", errors=[{"type": "blank-row"}])]), 1)
        self.assertEqual(r["result"], "fail")

    def test_every_resource_must_be_checked(self):
        r = gate.evaluate_frictionless(self.report([fl_task("a")]), 2)
        self.assertEqual(r["result"], "fail")
        self.assertIn("checked 1 resources", r["problems"][0])

    def test_no_report(self):
        self.assertEqual(gate.evaluate_frictionless(None, 1)["result"], "fail")

    # 14 Dec 2026: cells G2 reported (pattern misses; required blanks below 0.1%) also failed G3
    @staticmethod
    def cell_err(field, n=1, kind="constraint-error"):
        return [{"type": kind, "fieldName": field, "rowNumber": 10 + i, "message": f"cell in {field}"} for i in range(n)]

    def g2(self, field, errors, result="warn"):
        return {"ch_list": {"result": result, "fields_with_errors": {field: {"errors": errors}}}}

    def test_cells_reported_by_g2_accepted(self):
        t = {"name": "ch-list", "place": "ch_list/ch_list.csv", "valid": False, "errors": self.cell_err("ma", 6)}
        r = gate.evaluate_frictionless(self.report([t], valid=False), 1, self.g2("ma", 6))
        self.assertEqual(r["result"], "pass", r["problems"])
        self.assertEqual(len(r["accepted"]), 1)
        self.assertIn("ch_list.ma: 6 cell(s)", r["accepted"][0])

    def test_more_cells_than_g2_counted_fails(self):
        t = {"name": "ch-list", "place": "ch_list/ch_list.csv", "valid": False, "errors": self.cell_err("ma", 7)}
        r = gate.evaluate_frictionless(self.report([t], valid=False), 1, self.g2("ma", 6))
        self.assertEqual(r["result"], "fail")

    def test_other_field_or_error_type_fails(self):
        t = {"name": "ch-list", "place": "ch_list/ch_list.csv", "valid": False,
             "errors": self.cell_err("ma", 1) + self.cell_err("other", 1)}
        self.assertEqual(gate.evaluate_frictionless(self.report([t], valid=False), 1, self.g2("ma", 6))["result"], "fail")
        t["errors"] = self.cell_err("ma", 1) + [{"type": "blank-row", "rowNumber": 3}]
        self.assertEqual(gate.evaluate_frictionless(self.report([t], valid=False), 1, self.g2("ma", 6))["result"], "fail")

    def test_without_g2_cells_fail(self):
        t = {"name": "ch-list", "place": "ch_list/ch_list.csv", "valid": False, "errors": self.cell_err("ma", 1)}
        self.assertEqual(gate.evaluate_frictionless(self.report([t], valid=False), 1)["result"], "fail")
        self.assertEqual(gate.evaluate_frictionless(self.report([t], valid=False), 1,
                                                    self.g2("ma", 6, result="refused"))["result"], "fail")


class TestG4(unittest.TestCase):
    def ok(self, key, got=5, want=5, warnings=0):
        return {"file": f"{key}/croissant.json", "error": "", "warnings": warnings, "loads": {key: got},
                "want": {key: want}}

    def test_all_load(self):
        r = gate.evaluate_g4([{"file": "croissant.json", "error": "", "warnings": 0, "loads": {}, "want": {}},
                              self.ok("a"), self.ok("b", got=3, want=3)])
        self.assertEqual(r["result"], "pass", r["problems"])
        self.assertEqual(r["record_set_loads"], 2)

    def test_validation_error_fails(self):
        bad = {"file": "a/croissant.json", "error": "ValidationError: Found the following 1 error(s)", "loads": {},
               "want": {}}
        self.assertEqual(gate.evaluate_g4([bad])["result"], "fail")

    def test_too_few_records_fails(self):
        r = gate.evaluate_g4([self.ok("a", got=2, want=5)])
        self.assertEqual(r["result"], "fail")
        self.assertIn("loaded 2 records, expected 5", r["problems"][0])

    def test_load_exception_fails(self):
        r = gate.evaluate_g4([{"file": "a/croissant.json", "error": "", "loads": {"a": "ValueError: bad date"},
                               "want": {"a": 5}}])
        self.assertEqual(r["result"], "fail")

    def test_record_set_never_loaded_fails(self):
        self.assertEqual(gate.evaluate_g4([self.ok("a") | {"loads": {}}])["result"], "fail")

    def test_warnings_are_counted_not_failed(self):
        r = gate.evaluate_g4([self.ok("a", warnings=3)])
        self.assertEqual((r["result"], r["warnings"]), ("pass", 3))

    def test_mapping_points_at_the_release_folder(self):
        doc = {"distribution": [
            {"@type": "cr:FileObject", "@id": "a/a.csv", "name": "a.csv", "contentUrl": BASE + "a/a.csv"},
            {"@type": "cr:FileObject", "name": "b.csv", "contentUrl": BASE + "b/b.csv"},
            {"@type": "cr:FileObject", "@id": "ext", "contentUrl": "https://elsewhere.example/x.csv"}]}
        m = gate.croissant_mapping(doc, Path("/rel"), BASE)
        self.assertEqual(m, {"a/a.csv": str(Path("/rel") / "a/a.csv"), "b.csv": str(Path("/rel") / "b/b.csv")})


class TestG5(unittest.TestCase):
    DROPPED = {"core": 0, "full": 5, "vocab": 0, "recommend": 0, "deprec": 0}

    def test_known_spdx_defect_and_warnings_pass(self):
        results = [spdx(), spdx(), shacl("vocab", severity="Warning", path="http://purl.org/dc/terms/publisher"),
                   shacl("recommend", severity="Warning"), shacl("recommend", severity="Info")]
        r = gate.classify_shacl(results, dropped=self.DROPPED)
        self.assertEqual(r["result"], "pass", r["problems"])
        self.assertEqual(r["ignored_spdx_algorithm"], 2)
        self.assertEqual(r["by_group"]["vocab"], {"Violation": 2, "Warning": 1})

    def test_spdx_violation_outside_the_vocab_group_fails(self):
        self.assertEqual(gate.classify_shacl([spdx("core")], dropped=self.DROPPED)["result"], "fail")
        self.assertEqual(gate.classify_shacl([spdx("full")], dropped=self.DROPPED)["result"], "fail")

    def test_other_spdx_values_fail(self):
        for value in ("https://spdx.org/rdf/terms#checksumAlgorithm_sha256", "http://example.org/sha256", ""):
            with self.subTest(value=value):
                self.assertEqual(gate.classify_shacl([spdx(value=value)], dropped=self.DROPPED)["result"], "fail")

    def test_any_other_violation_fails_in_every_group(self):
        for group in gate.SHACL_GROUPS:
            with self.subTest(group=group):
                r = gate.classify_shacl([spdx(), shacl(group)], dropped=self.DROPPED)
                self.assertEqual(r["result"], "fail")
                self.assertEqual(r["blocking"], 1)

    def test_vocab_publisher_violation_is_not_ignored(self):
        v = shacl("vocab", path="http://www.w3.org/2004/02/skos/core#inScheme")
        self.assertEqual(gate.classify_shacl([v], dropped=self.DROPPED)["result"], "fail")

    def test_copies_must_hold_the_same_triples(self):
        r = gate.classify_shacl([], isomorphic=False, dropped=self.DROPPED)
        self.assertEqual(r["result"], "fail")
        self.assertIn("same triples", r["problems"][0])

    def test_only_the_documented_dangling_links_may_be_dropped(self):
        r = gate.classify_shacl([], dropped=dict(self.DROPPED, core=1))
        self.assertEqual(r["result"], "fail")

    def test_vendored_shapes_match_the_readme(self):
        self.assertEqual(gate.shape_hashes_ok(gate.SHACL_DIR), [])
        table = gate.shape_hashes((gate.SHACL_DIR / "README.md").read_text(encoding="utf-8"))
        self.assertEqual(len(table), 9)

    def test_changed_shape_file_fails(self):
        with tempfile.TemporaryDirectory() as d:
            copy = Path(d) / "shacl"
            shutil.copytree(gate.SHACL_DIR, copy)
            with open(copy / "html_shacl_shapes.ttl", "a", encoding="utf-8") as f:
                f.write("\n# edited\n")
            problems = gate.shape_hashes_ok(copy)
            self.assertEqual(len(problems), 1)
            self.assertIn("html_shacl_shapes.ttl", problems[0])


def make_dist(root: Path, *, quality=True, g8_blocking=(), g7="pass") -> Path:
    """A minimal release folder with what the link check and the report re-check read."""
    dist = root / "dist" / "v1"
    (dist / "a").mkdir(parents=True)
    for name in ("a/a.csv", "a/a.json", "a/README.md", "a/dictionary.csv", "a/croissant.json", "a/schema.json",
                 "datapackage.json", "croissant.json", "catalog.json", "quality.md"):
        (dist / name).write_text("{}" if name.endswith(".json") else "x", encoding="utf-8")
    cat = {"datapackage_url": BASE + "datapackage.json", "release": "2026-12-13T00:00:00+00:00",
           "version": "1.9.0+data.2026-12-13",
           "datasets": [{"key": "a", "card_url": BASE + "a/README.md", "dictionary_url": BASE + "a/dictionary.csv",
                         "croissant_url": BASE + "a/croissant.json", "schema_url": BASE + "a/schema.json",
                         "records": 3,
                         "files": [{"format": "csv", "url": BASE + "a/a.csv"},
                                   {"format": "json", "url": BASE + "a/a.json"}]}]}
    (dist / "catalog.json").write_text(json.dumps(cat), encoding="utf-8")
    (dist / "README.md").write_text(f"# Release\n\n- `quality.md`: the quality report\n\nSee {BASE}a/README.md.\n",
                                    encoding="utf-8")
    (dist / "llms.txt").write_text(f"# Airmid\n\n- [catalogue]({BASE}catalog.json)\n- {BASE}<key>/README.md\n",
                                   encoding="utf-8")
    dcat = {"@context": {"dcat": "http://www.w3.org/ns/dcat#"},
            "@graph": [{"@id": BASE + "a#csv", "dcat:downloadURL": {"@id": BASE + "a/a.csv"}},
                       {"@id": BASE + "a", "foaf:page": [{"@id": BASE + "a/README.md"}, {"@id": "https://x.org/"}]}]}
    (dist / "dcat.jsonld").write_text(json.dumps(dcat), encoding="utf-8")
    (dist / "provenance.json").write_text(json.dumps({"@context": {"prov": "http://www.w3.org/ns/prov#"}}),
                                          encoding="utf-8")
    if quality:
        q = {"summary": {"gates": {"G2": "warn", "G7": g7, "G8": "refused" if g8_blocking else "warn"}},
             "g8": {"result": "refused" if g8_blocking else "warn", "blocking": list(g8_blocking),
                    "warnings": ["a: stale"]}}
        (dist / "quality.json").write_text(json.dumps(q), encoding="utf-8")
    return dist


class TestLinksAndReports(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_links_pass(self):
        r = gate.check_links(make_dist(self.root))
        self.assertEqual(r["result"], "pass", r["missing"])
        self.assertGreaterEqual(r["checked"], 8)

    def test_missing_card_fails(self):
        dist = make_dist(self.root)
        (dist / "a" / "README.md").unlink()
        r = gate.check_links(dist)
        self.assertEqual(r["result"], "fail")
        self.assertEqual(r["missing"], [BASE + "a/README.md"])

    def test_file_named_only_in_the_readme_list_is_checked(self):
        dist = make_dist(self.root)
        (dist / "quality.md").unlink()
        self.assertEqual(gate.check_links(dist)["missing"], [BASE + "quality.md"])

    def test_dcat_download_url_is_checked(self):
        dist = make_dist(self.root)
        dcat = json.loads((dist / "dcat.jsonld").read_text(encoding="utf-8"))
        dcat["@graph"][0]["dcat:downloadURL"] = {"@id": BASE + "a/a.parquet"}
        (dist / "dcat.jsonld").write_text(json.dumps(dcat), encoding="utf-8")
        self.assertEqual(gate.check_links(dist)["missing"], [BASE + "a/a.parquet"])

    def test_unreadable_release_fails(self):
        dist = make_dist(self.root)
        (dist / "llms.txt").unlink()
        self.assertEqual(gate.check_links(dist)["result"], "fail")

    def test_reports_pass(self):
        self.assertEqual(gate.check_reports(make_dist(self.root))["result"], "pass")

    def test_reports_missing_quality_fails(self):
        r = gate.check_reports(make_dist(self.root, quality=False))
        self.assertEqual(r["result"], "fail")
        self.assertIn("quality_audit", r["problems"][0])

    def test_reports_g8_blocking_fails(self):
        r = gate.check_reports(make_dist(self.root, g8_blocking=["a: 4 duplicate rows"]))
        self.assertEqual(r["result"], "fail")
        self.assertTrue(any("G8 blocking" in p for p in r["problems"]))

    def test_reports_g7_refused_fails(self):
        self.assertEqual(gate.check_reports(make_dist(self.root, g7="refused"))["result"], "fail")

    def test_jsonld_documents(self):
        dist = make_dist(self.root)
        names = [str(p.relative_to(dist)).replace("\\", "/") for p in gate.jsonld_documents(dist)]
        self.assertEqual(names, ["dcat.jsonld", "croissant.json", "a/croissant.json", "provenance.json"])


class TestMain(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.dist = make_dist(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = gate.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_pass_writes_the_report_outside_the_release(self):
        reports = self.root / "gate_reports"
        code, out, _ = self.run_main("--dist", str(self.dist), "--reports", str(reports), "--only", "links,reports")
        self.assertEqual(code, 0, out)
        rep = json.loads((reports / "gate_report.json").read_text(encoding="utf-8"))
        self.assertEqual(rep["result"], "pass")
        self.assertEqual(rep["checks_run"], ["links", "reports"])
        self.assertEqual(rep["checks_skipped"], ["G3", "G4", "G5", "G6"])
        self.assertEqual(rep["version"], "1.9.0+data.2026-12-13")
        self.assertIn("GATE PASS", out)
        self.assertFalse((self.dist / "gate_report.json").exists())

    def test_a_failed_check_exits_1(self):
        (self.dist / "a" / "dictionary.csv").unlink()
        reports = self.root / "gate_reports"
        code, out, _ = self.run_main("--dist", str(self.dist), "--reports", str(reports), "--only", "links,reports")
        self.assertEqual(code, 1)
        rep = json.loads((reports / "gate_report.json").read_text(encoding="utf-8"))
        self.assertEqual((rep["result"], rep["checks"]["links"]["result"], rep["checks"]["reports"]["result"]),
                         ("fail", "fail", "pass"))
        self.assertIn("GATE FAIL", out)

    def test_reports_inside_the_release_refused(self):
        code, _, err = self.run_main("--dist", str(self.dist), "--reports", str(self.dist / "gate"), "--only", "links")
        self.assertEqual(code, 2)
        self.assertIn("inside the release folder", err)
        self.assertFalse((self.dist / "gate").exists())

    def test_not_a_release_folder(self):
        code, _, _ = self.run_main("--dist", str(self.root / "nothing"), "--reports", str(self.root / "r"))
        self.assertEqual(code, 2)

    def test_unknown_check(self):
        code, _, err = self.run_main("--dist", str(self.dist), "--reports", str(self.root / "r"), "--only", "G9")
        self.assertEqual(code, 2)

    def test_a_crashing_check_fails_never_passes(self):
        (self.dist / "quality.json").write_text("{not json", encoding="utf-8")
        orig = gate.check_reports
        gate.check_reports = lambda dist: 1 / 0
        try:
            code, out, _ = self.run_main("--dist", str(self.dist), "--reports", str(self.root / "r"),
                                         "--only", "reports")
        finally:
            gate.check_reports = orig
        self.assertEqual(code, 1)
        self.assertIn("ZeroDivisionError", out)

    def test_overall(self):
        self.assertEqual(gate.overall({}), "fail")
        self.assertEqual(gate.overall({"G3": {"result": "pass"}, "G4": {"result": "fail"}}), "fail")
        self.assertEqual(gate.overall({"G3": {"result": "pass"}}), "pass")


if __name__ == "__main__":
    unittest.main()
