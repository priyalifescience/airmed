"""ADS-1 phase E: the organisation crosswalk (airmed/orgs.py, tools/build_org_groups.py, tools/org_report.py and the
release option org_groups). Offline.

Covered: the normaliser (section 6.2 cases from the 2026-11-09 audit: PFIZER / PFIZER INC / PFIZER, INC; ALK - ABELLO;
Dr. Reddy's in four spellings; one legal form only; never the whole name), exact matching only (no fuzzy matching),
withheld and person-looking names never grouped, list columns, merged and retired groups, the crosswalk checks, the
auto-layer build from identifier links only (a CRO match by name gives no alias), the coverage report, the crosswalk
in the repository, and a fixture release with and without org_groups."""

import copy
import csv
import importlib.util
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from airmed import orgs
from airmed.orgs import (ALIAS_FIELDS, GROUP_FIELDS, Matcher, apply, crosswalk_problems, foreign_keys, group_field,
                         is_normal, load_aliases, norm_org, org_columns, resolve_groups, withheld)
from airmed.release import ReleaseRefused, build
from airmed.schema import ROW_ID, read_schema_file

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _write(path: Path, fields: list, rows: list) -> None:
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in fields})


def _dict_rows(path: Path) -> list:
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def group(gid, label="Label", status="auto", kind="pharma", **extra):
    return {"org_group_id": gid, "label": label, "status": status, "kind": kind, **extra}


def alias(norm, gid, basis="manual", raw=None, verified="True", **extra):
    return {"alias_norm": norm, "org_group_id": gid, "basis": basis, "example_raw": raw or norm,
            "verified": verified, **extra}


def crosswalk(folder: Path, groups: list, aliases: list) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    _write(folder / "groups.csv", GROUP_FIELDS, groups)
    _write(folder / "aliases.csv", ALIAS_FIELDS, aliases)
    return folder


class TestNormaliser(unittest.TestCase):
    def test_pfizer_spellings(self):
        for name in ("PFIZER", "Pfizer Inc", "Pfizer, Inc.", "PFIZER INC.", "pfizer   inc", "Pfizer Limited",
                     "Pfizer Ltd.", "ＰＦＩＺＥＲ"):  # the last one fullwidth: NFKC folds it
            self.assertEqual(norm_org(name), "PFIZER", name)

    def test_pharmaceutical_words_are_kept(self):
        self.assertEqual(norm_org("Pfizer Pharmaceuticals Inc."), "PFIZER PHARMACEUTICALS")
        self.assertNotEqual(norm_org("Pfizer Pharmaceuticals"), norm_org("Pfizer"))

    def test_alk_abello(self):
        self.assertEqual(norm_org("ALK -  ABELLO A/S"), "ALK ABELLO")
        self.assertEqual(norm_org("ALK-Abello A/S"), "ALK ABELLO")
        # accents are kept: a different spelling stays unmatched until a manual alias joins it
        self.assertEqual(norm_org("ALK-Abelló A/S"), "ALK ABELLÓ")

    def test_dr_reddys_four_spellings(self):
        same = {norm_org(n) for n in ("Dr. Reddy's Laboratories Ltd", "Dr. Reddy's Laboratories Limited",
                                       "DR. REDDY'S LABORATORIES LTD.", "Dr.Reddy's Laboratories Ltd.")}
        self.assertEqual(same, {"DR REDDY S LABORATORIES"})
        # without the apostrophe the name stays different (section 6.2: such cases are manual aliases, no rule)
        self.assertEqual(norm_org("Dr Reddys Laboratories Limited"), "DR REDDYS LABORATORIES")

    def test_ampersand_and_lost_ampersand(self):
        self.assertEqual(norm_org("Merck Sharp & Dohme B.V."), "MERCK SHARP AND DOHME")
        self.assertEqual(norm_org("Merck Sharp  Dohme"), "MERCK SHARP DOHME")  # stays distinct (manual alias)
        self.assertEqual(norm_org("Johnson & Johnson"), norm_org("JOHNSON AND JOHNSON"))

    def test_multi_word_legal_forms(self):
        self.assertEqual(norm_org("Chiesi Farmaceutici S.p.A."), "CHIESI FARMACEUTICI")
        self.assertEqual(norm_org("Novo Nordisk A/S"), "NOVO NORDISK")
        self.assertEqual(norm_org("Teva B.V."), "TEVA")
        self.assertEqual(norm_org("Bayer AG"), "BAYER")
        self.assertEqual(norm_org("Fresenius SE & Co. KGaA"), "FRESENIUS SE AND CO KGAA")  # KGAA is not in the list

    def test_one_trailing_form_only_never_the_whole_name(self):
        self.assertEqual(norm_org("Perrigo Company plc"), "PERRIGO COMPANY")
        self.assertEqual(norm_org("Limited"), "LIMITED")
        self.assertEqual(norm_org("A/S"), "A S")
        self.assertEqual(norm_org("Inc Research Ltd"), "INC RESEARCH")  # a leading form is a word of the name

    def test_missing(self):
        for v in (None, "", "   ", 42, ["Pfizer"]):
            self.assertEqual(norm_org(v), "")

    def test_is_normal(self):
        self.assertTrue(is_normal("PERRIGO COMPANY"))  # an output of norm_org although norm_org would strip again
        self.assertTrue(is_normal("ALK ABELLÓ"))
        for bad in ("", "Pfizer", "PFIZER, INC", "PFIZER  INC", " PFIZER"):
            self.assertFalse(is_normal(bad), bad)


class TestWithheld(unittest.TestCase):
    def test_withheld_names(self):
        for v in (None, "", "   ", "[name withheld]", "[sole trader withheld]", "John Smith", "Dr Mary Byrne",
                  "Mary O'Brien"):
            self.assertTrue(withheld(v), v)

    def test_company_names_are_not_withheld(self):
        for v in ("Pfizer Inc", "ICON plc", "Johnson & Johnson", "MeiraGTx", "AbbVie Ireland Limited", "GSK"):
            self.assertFalse(withheld(v), v)


class TestMatcher(unittest.TestCase):
    ALIASES = {"PFIZER": "og:pfizer", "JOHN SMITH": "og:john-smith-ltd", "ICON": "og:icon"}

    def test_exact_normalised_match_only(self):
        m = Matcher(self.ALIASES)
        self.assertEqual(m.group("Pfizer, Inc."), "og:pfizer")
        self.assertEqual(m.group("ICON plc"), "og:icon")
        for near in ("Pfzer Inc", "Pfizer Pharmaceuticals", "Pfizer Ireland", "Pfizers", "PFIZER IRELAND LIMITED",
                     "Iconic Ltd", "The Pfizer"):
            self.assertEqual(m.group(near), "", near)  # no fuzzy, prefix or substring matching

    def test_withheld_never_grouped_even_with_an_alias(self):
        m = Matcher(self.ALIASES)
        self.assertEqual(m.group("John Smith"), "")
        self.assertEqual(m.group("[name withheld]"), "")
        self.assertEqual(m.group(None), "")
        self.assertEqual(m.group("John Smith Limited"), "og:john-smith-ltd")  # a company of that name is grouped

    def test_list_of_names(self):
        m = Matcher(self.ALIASES)
        self.assertEqual(m.groups(["Unknown Ltd", "ICON plc", "Pfizer Inc", "ICON PLC", "Mary Byrne"]),
                         ["og:icon", "og:pfizer"])
        self.assertEqual(m.groups([]), [])


class TestApply(unittest.TestCase):
    ALIASES = {"PFIZER": "og:pfizer", "ICON": "og:icon"}

    def test_string_and_list_columns(self):
        records = [{"holder": "Pfizer Ltd", "partners": ["ICON plc", "Mary Byrne", "Pfizer Inc", "Nobody Ltd"]},
                   {"holder": "John Smith", "partners": []},
                   {"holder": "", "partners": None},
                   {"holder": "Unknown Ltd", "partners": ["ICON plc", "ICON"]}]
        out = apply(records, {"holder": False, "partners": True}, aliases=self.ALIASES)
        self.assertEqual(out, [{"holder_org_group": "og:pfizer", "partners_org_group": ["og:icon", "og:pfizer"]},
                               {"holder_org_group": "", "partners_org_group": []},
                               {"holder_org_group": "", "partners_org_group": []},
                               {"holder_org_group": "", "partners_org_group": ["og:icon"]}])
        self.assertEqual(records[0]["holder"], "Pfizer Ltd")  # the source values are not changed

    def test_list_column_as_csv_text_and_detected_lists(self):
        out = apply([{"p": "ICON plc; Pfizer Inc"}], {"p": True}, aliases=self.ALIASES)
        self.assertEqual(out[0]["p_org_group"], ["og:icon", "og:pfizer"])
        out = apply([{"p": ["ICON plc"], "h": "ICON plc"}], ["p", "h"], aliases=self.ALIASES)
        self.assertEqual(out, [{"p_org_group": ["og:icon"], "h_org_group": "og:icon"}])

    def test_org_columns_and_fields(self):
        schema = {"fields": [{"name": "holder", "type": "string", "x_entity": "organisation"},
                             {"name": "partners", "type": "list", "x_entity": "organisation"},
                             {"name": "city", "type": "string"}]}
        self.assertEqual(org_columns(schema), {"holder": False, "partners": True})
        f, g = group_field("holder", False), group_field("partners", True)
        self.assertEqual((f["name"], f["type"], f["constraints"]["pattern"]), ("holder_org_group", "string",
                                                                                orgs.GROUP_ID_RE.pattern))
        self.assertEqual((g["type"], g["delimiter"], g["itemType"]), ("list", "; ", "string"))
        self.assertEqual(foreign_keys([f, g, {"name": "city", "type": "string"}]),
                         [{"fields": ["holder_org_group"],
                           "reference": {"resource": "org-groups", "fields": ["org_group_id"]}}])


class TestCrosswalkFiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "org_groups"

    def tearDown(self):
        self.tmp.cleanup()

    def test_merged_retired_and_slips(self):
        crosswalk(self.dir,
                  [group("og:wyeth", status="merged_into:og:pfizer"), group("og:pfizer"),
                   group("og:old", status="retired"), group("og:loop-a", status="merged_into:og:loop-b"),
                   group("og:loop-b", status="merged_into:og:loop-a"), group("og:gone", status="merged_into:og:old")],
                  [alias("WYETH", "og:wyeth"), alias("PFIZER", "og:pfizer"), alias("OLD CO", "og:old"),
                   alias("LOOP", "og:loop-a"), alias("GONE", "og:gone"), alias("NOWHERE", "og:unknown"),
                   alias("Pfizer Inc", "og:pfizer")])
        self.assertEqual(load_aliases(self.dir), {"WYETH": "og:pfizer", "PFIZER": "og:pfizer"})
        self.assertEqual(resolve_groups(orgs.load_groups(self.dir))["og:loop-a"], "")

    def test_clean_crosswalk_has_no_problems(self):
        crosswalk(self.dir, [group("og:pfizer", verified_by="SP", verified_date="2026-12-11", status="verified")],
                  [alias("PFIZER", "og:pfizer", basis="lei", raw="PFIZER INC.", verified="False",
                         entity_lei="765LHXWGK1KXCLTFYQ30")])
        self.assertEqual(crosswalk_problems(self.dir), [])

    def test_problems(self):
        crosswalk(self.dir,
                  [group("og:pfizer", verified_by="Sreeja Example"), group("og:pfizer"), group("OG:Bad"),
                   group("og:x", status="merged_into:og:nowhere", kind="bank")],
                  [alias("PFIZER", "og:pfizer", basis="lei"), alias("PFIZER", "og:pfizer"),
                   alias("JOHN SMITH", "og:pfizer", raw="John Smith"), alias("ICON", "og:none"), alias("Icon plc", "og:pfizer"),
                   alias("ABC", "og:pfizer", basis="fuzzy"), alias("ACME", "og:pfizer", raw="Other Name Ltd")])
        text = "\n".join(crosswalk_problems(self.dir))
        for want in ("repeated org_group_id og:pfizer", "verified_by must be initials", "'OG:Bad' does not match",
                     "merged into an unknown group", "kind 'bank'", "basis lei but no entity_lei",
                     "'PFIZER' is listed twice", "'JOHN SMITH' looks like a person", "unknown group 'og:none'",
                     "'Icon plc' is not a normalised name", "basis 'fuzzy'", "normalises to 'OTHER NAME'"):
            self.assertIn(want, text)

    def test_missing_files(self):
        self.assertTrue(crosswalk_problems(self.dir)[0].startswith("groups.csv not found"))


class TestBuildAutoLayer(unittest.TestCase):
    """tools/build_org_groups.py on a small pharma_company_ids table: groups from identifier links only."""

    COLS = ["record_basis", "wikidata_qid", "label", "sector_basis", "parent_qids", "parent_labels", "lei",
            "lei_source", "gleif_legal_name", "gleif_ultimate_parent_lei", "cro_company_number", "cro_company_name",
            "cro_match_method"]

    @classmethod
    def setUpClass(cls):
        cls.b = _load(ROOT / "tools" / "build_org_groups.py", "test_build_org_groups")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def rows(self):
        L1, L2, L3 = "AAAAAAAAAAAAAAAAAA11", "BBBBBBBBBBBBBBBBBB22", "CCCCCCCCCCCCCCCCCC33"
        return [
            {"record_basis": "wikidata", "wikidata_qid": "Q1", "label": "Bigpharma", "lei": L1,
             "lei_source": "wikidata_P1278", "gleif_legal_name": "BIGPHARMA INC.",
             "sector_basis": "pharmaceutical company"},
            {"record_basis": "wikidata", "wikidata_qid": "Q2", "label": "Bigpharma Ireland", "parent_qids": "Q1",
             "parent_labels": "Bigpharma", "cro_company_number": "123", "cro_company_name": "BIGPHARMA IRELAND LIMITED",
             "cro_match_method": "wikidata_P9679"},
            {"record_basis": "gleif_irish_group_entity", "lei": L2, "lei_source": "gleif_ultimate_child",
             "gleif_legal_name": "BIGPHARMA HOLDINGS IRELAND UNLIMITED COMPANY", "gleif_ultimate_parent_lei": L1},
            # same NAME as a Bigpharma alias, no identifier link: its own group, and the name is dropped for both
            {"record_basis": "wikidata", "wikidata_qid": "Q9", "label": "Bigpharma Inc", "sector_basis": "biotechnology"},
            # a CRO number matched by exact name only: no cro alias, and the LEI found through it is not used
            {"record_basis": "wikidata", "wikidata_qid": "Q5", "label": "Smallco", "lei": L3,
             "lei_source": "gleif_by_cro_number", "gleif_legal_name": "SMALLCO GROUP DAC", "cro_company_number": "999",
             "cro_company_name": "SMALLCO GROUP DESIGNATED ACTIVITY COMPANY",
             "cro_match_method": "exact_name_wikidata_label"},
            # a label that reads like a person's name: never an alias
            {"record_basis": "wikidata", "wikidata_qid": "Q7", "label": "Becton Dickinson",
             "sector_basis": "medical device company"},
        ]

    def src(self, rows):
        folder = self.root / "src" / "pharma_company_ids"
        folder.mkdir(parents=True, exist_ok=True)
        _write(folder / "pharma_company_ids.csv", self.COLS, rows)
        (folder / "pharma_company_ids.json").write_text(json.dumps({"retrieved": "2026-12-01T00:00:00+00:00"}),
                                                        encoding="utf-8")
        return self.root / "src"

    def test_identifier_rows(self):
        out = self.b.identifier_rows(self.rows())
        smallco = next(r for r in out if r.get("wikidata_qid") == "Q5")
        self.assertEqual((smallco["lei"], smallco["cro_company_number"], smallco["gleif_legal_name"]), ("", "", ""))
        self.assertEqual(next(r for r in out if r.get("wikidata_qid") == "Q2")["cro_company_number"], "123")
        self.assertEqual(self.rows()[4]["lei"], "CCCCCCCCCCCCCCCCCC33")  # the input is not changed

    def test_build(self):
        out = self.root / "org_groups"
        meta = self.b.build(self.src(self.rows()), out, today="2026-12-11")
        groups = {g["org_group_id"]: g for g in _dict_rows(out / "groups.csv")}
        aliases = {a["alias_norm"]: a for a in _dict_rows(out / "aliases.csv")}
        self.assertEqual(crosswalk_problems(out), [])
        big = groups["og:bigpharma"]
        self.assertEqual((big["parent_qid"], big["parent_lei"], big["kind"], big["status"]),
                         ("Q1", "AAAAAAAAAAAAAAAAAA11", "pharma", "auto"))
        self.assertEqual(aliases["BIGPHARMA IRELAND"]["org_group_id"], "og:bigpharma")  # Q2 via P749
        self.assertEqual(aliases["BIGPHARMA HOLDINGS IRELAND UNLIMITED"]["basis"], "gleif_child")
        self.assertEqual(aliases["BIGPHARMA IRELAND"]["entity_cro"], "123")
        # "BIGPHARMA" is claimed by Q1 (label, LEI name) and by the unrelated Q9 ("Bigpharma Inc"): dropped
        self.assertNotIn("BIGPHARMA", aliases)
        self.assertEqual(meta["conflicts"]["BIGPHARMA"], sorted(meta["conflicts"]["BIGPHARMA"]))
        self.assertEqual(len(meta["conflicts"]["BIGPHARMA"]), 2)
        self.assertIn("SMALLCO", aliases)  # its Wikidata label (QID)
        self.assertNotIn("SMALLCO GROUP", aliases)  # GLEIF name of an LEI found through a name match
        self.assertFalse(any("DESIGNATED" in n for n in aliases))  # CRO name matched by name
        self.assertNotIn("BECTON DICKINSON", aliases)
        self.assertEqual(meta["dropped_names_looking_personal"], 1)
        for a in aliases.values():
            self.assertIn(a["basis"], ("lei", "qid", "gleif_child", "cro"))
            self.assertEqual(a["verified"], "False")

    def test_ids_are_stable_and_never_reused(self):
        out = self.root / "org_groups"
        self.b.build(self.src(self.rows()), out, today="2026-12-11")
        hand = list(_dict_rows(out / "aliases.csv"))
        hand.append(alias("BIGPHARMA", "og:bigpharma", raw="Bigpharma"))  # hand layer settles the conflict
        _write(out / "aliases.csv", ALIAS_FIELDS, hand)
        rows = [r for r in self.rows() if r.get("wikidata_qid") != "Q5"]  # Smallco no longer in the data
        self.b.build(self.src(rows), out, today="2026-12-18")
        groups = {g["org_group_id"]: g for g in _dict_rows(out / "groups.csv")}
        aliases = {a["alias_norm"]: a for a in _dict_rows(out / "aliases.csv")}
        self.assertEqual(groups["og:smallco"]["status"], "retired")
        self.assertEqual(groups["og:bigpharma"]["status"], "auto")
        self.assertEqual((aliases["BIGPHARMA"]["basis"], aliases["BIGPHARMA"]["verified"]), ("manual", "True"))


class TestOrgReport(unittest.TestCase):
    def test_scan_and_report(self):
        rep_mod = _load(ROOT / "tools" / "org_report.py", "test_org_report")
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            (data / "demo").mkdir(parents=True)
            _write(data / "demo" / "demo.csv", ["holder", "partners"],
                   [{"holder": "Pfizer Inc", "partners": "ICON plc; Acme Ltd"},
                    {"holder": "Acme Ltd", "partners": ""},
                    {"holder": "John Smith", "partners": "Mary Byrne"},
                    {"holder": "", "partners": ""}])
            schema = {"fields": [{"name": "holder", "type": "string", "x_entity": "organisation"},
                                 {"name": "partners", "type": "list", "delimiter": "; ",
                                  "x_entity": "organisation"}]}
            (data / "demo" / "schema.json").write_text(json.dumps(schema), encoding="utf-8")
            res = rep_mod.scan(data, Matcher({"PFIZER": "og:pfizer", "ICON": "og:icon"}))
            d = res["datasets"]["demo"]
            self.assertEqual((d["rows"], d["rows_named"], d["rows_grouped"]), (4, 3, 1))
            self.assertEqual(d["columns"]["holder"]["withheld_names"], 1)
            self.assertEqual(d["columns"]["partners"]["grouped_any"], 1)
            self.assertEqual(d["columns"]["partners"]["grouped_all"], 0)
            self.assertEqual(set(res["unmatched"]), {"ACME"})  # person names are never listed
            rep = rep_mod.report(res)
            self.assertEqual(rep["unmatched_top"][0]["rows"], 2)
            self.assertIn("ACME", rep_mod.markdown(rep))
            # the queue is never written into a release folder
            (data / "catalog.json").write_text('{"datasets": []}', encoding="utf-8")
            self.assertEqual(rep_mod.main(["--data", str(data), "--out", str(data / "q")]), 2)


class TestRepositoryCrosswalk(unittest.TestCase):
    """sources/org_groups/ as committed: the auto layer from pharma_company_ids, identifier-derived only."""

    def test_crosswalk_is_clean(self):
        self.assertEqual(crosswalk_problems(), [])

    def test_auto_layer_rules(self):
        groups, aliases = orgs.load_groups(), orgs.load_alias_rows()
        self.assertTrue(groups and aliases)
        for a in aliases:
            if a["verified"] == "False":
                self.assertIn(a["basis"], ("lei", "qid", "gleif_child", "cro"), a)
                self.assertTrue(a["entity_lei"] or a["entity_qid"] or a["entity_cro"], a)
            self.assertFalse(withheld(a["example_raw"]), a)
            self.assertEqual(norm_org(a["example_raw"]), a["alias_norm"], a)
        for g in groups:
            self.assertTrue(g["parent_lei"] or g["parent_qid"], g)
            if g["status"] == "auto":
                self.assertEqual((g["verified_by"], g["verified_date"]), ("", ""))

    def test_schema_and_registry_agree(self):
        reg = json.loads((ROOT / "sources" / "registry.json").read_text(encoding="utf-8"))["sources"]["org_groups"]
        self.assertEqual(reg["status"], orgs.DERIVED_STATUS)
        self.assertEqual(reg["fields_kept"], GROUP_FIELDS)
        self.assertEqual([f["name"] for f in read_schema_file("org_groups")["fields"]], GROUP_FIELDS)
        self.assertEqual([f["name"] for f in orgs.ALIAS_SCHEMA["fields"]], ALIAS_FIELDS)
        self.assertEqual(set(reg["field_docs"]), set(GROUP_FIELDS))


class TestReleaseWithOrgGroups(unittest.TestCase):
    """A fixture release with org_groups=True and a small crosswalk made for the sample's names."""

    @classmethod
    def setUpClass(cls):
        fx = _load(HERE / "make_fixture_release.py", "test_orgs_fixture")
        sample = fx.load_sample()
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        over = {k: copy.deepcopy(sample[k]) for k in ("fda_shortages", "cordis_health", "hpra_medicines")}
        over["fda_shortages"][0]["company_name"] = "Pfizer, Inc."
        over["fda_shortages"][1]["company_name"] = "Pfizer Pharmaceuticals"
        over["cordis_health"][0]["participant_organisations"] = ["ICON PLC", "Mary Byrne", "Pfizer Ltd", "ICON plc"]
        over["cordis_health"][1]["participant_organisations"] = ["Unknown University"]
        over["hpra_medicines"][0]["holder"] = "John Smith"
        over["hpra_medicines"][1]["holder"] = "Pfizer Limited"
        cls.over = over
        cls.org_dir = crosswalk(root / "org_groups",
                                [group("og:pfizer", "Pfizer", parent_qid="Q206921"),
                                 group("og:icon", "ICON plc", parent_qid="Q78151302", kind="cro"),
                                 group("og:john-smith", "John Smith Ltd", kind="other")],
                                [alias("PFIZER", "og:pfizer", basis="qid", raw="Pfizer", verified="False",
                                       entity_qid="Q206921"),
                                 alias("ICON", "og:icon", raw="ICON plc"),
                                 alias("JOHN SMITH", "og:john-smith", raw="John Smith Ltd")])
        (cls.org_dir / "build.json").write_text(json.dumps({"built": "2026-12-11"}), encoding="utf-8")
        out = fx.collect(root / "out", override=over, sample=sample)
        cls.dist = root / "dist" / "v1"
        cls.result = build(out, cls.dist, org_groups=True, org_dir=cls.org_dir)
        cls.catalog = json.loads((cls.dist / "catalog.json").read_text(encoding="utf-8"))
        cls.root_pkg = json.loads((cls.dist / "datapackage.json").read_text(encoding="utf-8"))
        cls.out = out
        cls.root = root

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def csv(self, key):
        with open(self.dist / key / f"{key}.csv", encoding="utf-8", newline="") as f:
            rows = list(csv.reader(f))
        return rows[0], rows[1:]

    def json_records(self, key):
        return json.loads((self.dist / key / f"{key}.json").read_text(encoding="utf-8"))["records"]

    def test_string_column_after_row_id(self):
        header, rows = self.csv("fda_shortages")
        self.assertEqual(header[-2:], [ROW_ID, "company_name_org_group"])
        col = header.index("company_name_org_group")
        self.assertEqual([r[col] for r in rows[:2]], ["og:pfizer", ""])  # "Pfizer Pharmaceuticals": no fuzzy match
        self.assertEqual(rows[0][header.index("company_name")], "Pfizer, Inc.")  # source name unchanged
        recs = self.json_records("fda_shortages")
        self.assertEqual(list(recs[0])[-2:], [ROW_ID, "company_name_org_group"])
        self.assertEqual(recs[0]["company_name_org_group"], "og:pfizer")
        schema = json.loads((self.dist / "fda_shortages" / "schema.json").read_text(encoding="utf-8"))
        self.assertEqual([f["name"] for f in schema["fields"]], header)

    def test_list_column(self):
        header, rows = self.csv("cordis_health")
        col = header.index("participant_organisations_org_group")
        self.assertEqual([r[col] for r in rows[:2]], ["og:icon; og:pfizer", ""])  # no item matched: empty list
        self.assertEqual(self.json_records("cordis_health")[0]["participant_organisations_org_group"],
                         ["og:icon", "og:pfizer"])
        f = next(f for f in json.loads((self.dist / "cordis_health" / "schema.json").read_text(encoding="utf-8"))
                 ["fields"] if f["name"] == "participant_organisations_org_group")
        self.assertEqual(f["type"], "list")

    def test_person_looking_name_never_grouped(self):
        header, rows = self.csv("hpra_medicines")
        col = header.index("holder_org_group")
        self.assertEqual([r[col] for r in rows[:2]], ["", "og:pfizer"])  # "John Smith" has an alias, still empty

    def test_g2_passes_and_coverage(self):
        self.assertEqual(self.result["g2"], "pass")
        cov = self.result["org_groups"]
        self.assertEqual(cov["datasets"]["fda_shortages"]["company_name"]["grouped"], 1)
        self.assertEqual(cov["datasets"]["hpra_medicines"]["holder"]["grouped"], 1)
        self.assertEqual(cov["cells_grouped"], sum(c["grouped"] for d in cov["datasets"].values() for c in d.values()))
        self.assertTrue(0 < cov["coverage"] < 1)

    def test_org_groups_dataset(self):
        folder = self.dist / "org_groups"
        for name in ("org_groups.csv", "org_groups.json", "aliases.csv", "schema.json", "aliases.schema.json",
                     "datapackage.json", "README.md", "dictionary.csv"):
            self.assertTrue((folder / name).exists(), name)
        self.assertEqual((folder / "org_groups.csv").read_bytes(), (self.org_dir / "groups.csv").read_bytes())
        entry = next(d for d in self.catalog["datasets"] if d["key"] == "org_groups")
        self.assertEqual((entry["records"], entry["aliases"], entry["licence_id"]), (3, 3, "CC0-1.0 AND CC-BY-4.0"))
        self.assertEqual([f["url"].rsplit("/", 1)[-1] for f in entry["files"]][-1], "aliases.csv")
        pkg = json.loads((folder / "datapackage.json").read_text(encoding="utf-8"))
        self.assertEqual([r["path"] for r in pkg["resources"]], ["org_groups.csv", "org_groups.json", "aliases.csv"])

    def test_root_package_foreign_keys(self):
        res = {r["name"]: r for r in self.root_pkg["resources"]}
        self.assertEqual(res["org-groups"]["schema"], "org_groups/schema.json")
        fk = {"fields": ["company_name_org_group"], "reference": {"resource": "org-groups", "fields": ["org_group_id"]}}
        self.assertIn(fk, res["fda-shortages"]["schema"]["foreignKeys"])
        cordis_fk = [k["fields"][0] for k in res["cordis-health"]["schema"]["foreignKeys"]]
        self.assertEqual(cordis_fk, ["coordinator_organisation_org_group"])  # list columns get no foreign key
        self.assertEqual(res["ema-orphans"]["schema"], "ema_orphans/schema.json")  # no organisation column
        self.assertEqual(res["org-groups-aliases"]["schema"]["foreignKeys"][0]["reference"]["resource"], "org-groups")
        ids = {r["org_group_id"] for r in _dict_rows(self.dist / "org_groups" / "org_groups.csv")}
        header, rows = self.csv("fda_shortages")
        col = header.index("company_name_org_group")
        self.assertTrue({r[col] for r in rows if r[col]} <= ids)
        self.assertEqual(res["hpra-medicines"]["schema"].get("foreignKeys")[0]["fields"], ["holder_org_group"])

    def test_quality_and_provenance(self):
        qa = _load(ROOT / "tools" / "quality_audit.py", "test_orgs_quality")
        q = qa.audit(self.dist)
        self.assertEqual(q["datasets"]["fda_shortages"]["org_group_coverage"]["company_name"],
                         round(self.result["org_groups"]["datasets"]["fda_shortages"]["company_name"]["grouped"]
                               / self.result["org_groups"]["datasets"]["fda_shortages"]["company_name"]["named"], 4))
        s = q["summary"]["org_group_coverage"]
        self.assertEqual((s["cells_named"], s["cells_grouped"]),
                         (self.result["org_groups"]["cells_named"], self.result["org_groups"]["cells_grouped"]))
        self.assertIn("Organisation groups:", qa.markdown(qa.finish(q, qa.gate(q, None, known={}))))
        prov = json.loads((self.dist / "provenance.json").read_text(encoding="utf-8"))
        text = json.dumps(prov)
        self.assertIn("company_name_org_group", text)

    def test_croissant_references(self):
        cr = _load(ROOT / "tools" / "croissant.py", "test_orgs_croissant")
        with tempfile.TemporaryDirectory() as tmp:
            dist = Path(tmp) / "v1"
            shutil.copytree(self.dist, dist)
            cr.build(dist)
            doc = json.loads((dist / "croissant.json").read_text(encoding="utf-8"))
        fields = {f["name"]: f for rs in doc["recordSet"] if rs["name"] == "fda_shortages" for f in rs["field"]}
        self.assertEqual(fields["company_name_org_group"]["references"]["field"]["@id"],
                         "https://priyalifescience.com/opendata/airmid/v1/org_groups/#org_group_id")
        self.assertNotIn("references", fields["company_name"])

    def test_bad_crosswalk_refuses(self):
        bad = crosswalk(self.root / "bad", [group("og:pfizer")], [alias("Pfizer Inc", "og:pfizer")])
        with self.assertRaises(ReleaseRefused):
            build(self.out, self.root / "dist2" / "v1", org_groups=True, org_dir=bad)

    def test_without_the_option_nothing_is_added(self):
        dist = self.root / "dist3" / "v1"
        res = build(self.out, dist)
        self.assertIsNone(res["org_groups"])
        self.assertFalse((dist / "org_groups").exists())
        with open(dist / "fda_shortages" / "fda_shortages.csv", encoding="utf-8") as f:
            self.assertFalse(any(h.endswith("_org_group") for h in next(csv.reader(f))))


if __name__ == "__main__":
    unittest.main()
