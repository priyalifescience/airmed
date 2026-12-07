"""tools/croissant.py (ADS-1 phase D): Croissant 1.1 + RAI 1.0 per dataset and for the whole release.

Offline. Unit tests on small hand-made inputs (type mapping, record sets, one licence per dataset, the root file's
mixed licences, live and frozen copies), then the tool on a fixture release built from tests/fixtures (every approved
dataset, a few real rows each). The validators (mlcroissant) run in the gate environment, not here."""

import importlib.util
import json
import re
import tempfile
import unittest
from pathlib import Path

from airmed.registry import licence_refs, load_registry
from airmed.schema import croissant_type

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent / "tools"


def _module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cr = _module(TOOLS / "croissant.py", "croissant_tool")

DATA_TYPES = {"sc:Text", "sc:Integer", "sc:Float", "sc:Boolean", "sc:Date", "sc:DateTime", "sc:URL"}
REFS = {"LicenseRef-airmid-demo-terms": {"title": "Demo publisher terms", "path": "https://demo.example/terms"}}
BASE = "https://priyalifescience.com/opendata/airmid/v1/"
SCHEMA = {
    "$schema": "https://datapackage.org/profiles/2.0/tableschema.json",
    "fields": [
        {"name": "case_id", "type": "string", "description": "Case number.", "constraints": {"required": True}},
        {"name": "site", "type": "string", "format": "uri", "description": "Page of the case"},
        {"name": "cases", "type": "integer", "description": "Cases (count)", "x_unit": "{count}"},
        {"name": "spend", "type": "number", "description": "Spending", "x_unit": "1", "x_currency": "EUR"},
        {"name": "opened", "type": "date", "description": "Opened"},
        {"name": "updated_at", "type": "datetime", "description": "Updated"},
        {"name": "year", "type": "year", "description": "Year"},
        {"name": "month", "type": "yearmonth", "description": "Month"},
        {"name": "orphan", "type": "boolean", "trueValues": ["yes"], "falseValues": ["no"],
         "description": "Orphan medicine"},
        {"name": "is_oa", "type": "boolean", "trueValues": ["True"], "falseValues": ["False"],
         "description": "Open access"},
        {"name": "atc_codes", "type": "list", "delimiter": "; ", "itemType": "string",
         "description": "ATC codes", "x_vocabulary": "ATC"},
        {"name": "dates", "type": "list", "delimiter": "; ", "itemType": "date", "description": "Dates"},
        {"name": "phase", "type": "string", "description": "Trial phase (as published)",
         "missingValues": ["", "Unknown"], "x_missing_meaning": {"NA": "Not applicable (ClinicalTrials.gov)"}},
    ],
    "missingValues": [""],
    "primaryKey": ["case_id"],
}


def entry(key="demo_set", licence_id="CC-BY-4.0", publisher="Demo Agency", records=3, browse_url=None):
    return {
        "key": key, "title": f"Demo: {key}", "publisher": publisher,
        "licence": "CC BY 4.0, as stated by the publisher.", "licence_url": "https://demo.example/licence",
        "attribution": (f"Source: {publisher}, CC BY 4.0, retrieved 2026-12-07. Changed by Airmid Éireann: selected "
                        "fields. More text."),
        "licence_notes": ["A licence note."],
        "source_endpoint": "https://demo.example/api/cases.csv (weekly file)",
        "browse_url": browse_url or "https://priyalifescience.com/airmed",
        "records": records, "retrieved": "2026-12-07T05:00:00+00:00",
        "files": [{"format": "csv", "url": f"{BASE}{key}/{key}.csv", "sha256": "ab" * 32, "bytes": 1234},
                  {"format": "json", "url": f"{BASE}{key}/{key}.json", "sha256": "cd" * 32, "bytes": 2345},
                  {"format": "datapackage", "url": f"{BASE}{key}/datapackage.json", "sha256": "ef" * 32,
                   "bytes": 345}],
        "version": "1.9.0+data.2026-12-07", "licence_id": licence_id, "keywords": ["demo", "cases"],
        "spatial": ["IE"], "first_released": "2026-10-13",
    }


SRC = {"rai": {"collection_type": "Secondary data: copied from the publisher's published data files",
               "timeframe": "Current list at each collection"},
       "card": {"limitations": "Selected fields only.", "uses_to_avoid": "Not for advertising.",
                "personal_data": "No personal names."},
       "cadence": "P7D", "fields_never": ["contact_email"]}
PKG = {"description": "Collected by Airmid Éireann from Demo Agency.",
       "airmed": {"values_blanked_by_privacy_guard": 2, "exact_duplicates_dropped": 1}}


class TestFieldTypes(unittest.TestCase):
    def test_plain_types_follow_schema_croissant_type(self):
        for f in SCHEMA["fields"]:
            if f["type"] in ("string", "integer", "number", "date", "datetime", "yearmonth"):
                dtype, is_array, _ = cr.field_type(f)
                self.assertEqual(dtype, croissant_type(f), f["name"])
                self.assertFalse(is_array)
        self.assertEqual(cr.field_type({"name": "u", "type": "string", "format": "uri"})[0], "sc:URL")

    def test_loader_adaptations(self):
        # booleans that pandas reads as booleans stay sc:Boolean; others are text with the meaning in the note
        self.assertEqual(cr.field_type(SCHEMA["fields"][9])[:2], ("sc:Boolean", False))
        dtype, is_array, note = cr.field_type(SCHEMA["fields"][8])
        self.assertEqual((dtype, is_array), ("sc:Text", False))
        self.assertIn("'yes' = true", note)
        self.assertIn("'no' = false", note)
        # a year is an integer for the loader (sc:Date would read 2015 as a timestamp)
        self.assertEqual(cr.field_type(SCHEMA["fields"][6])[0], "sc:Integer")

    def test_lists_are_arrays_of_the_item_type(self):
        self.assertEqual(cr.field_type(SCHEMA["fields"][10])[:2], ("sc:Text", True))
        self.assertEqual(cr.field_type(SCHEMA["fields"][11])[:2], ("sc:Date", True))

    def test_description_carries_schema_facts(self):
        f = {name: cr.field_description(x) for x in SCHEMA["fields"] for name in [x["name"]]}
        self.assertEqual(f["case_id"], "Case number.")
        self.assertEqual(f["site"], "Page of the case.")
        self.assertIn("Unit (UCUM): {count}.", f["cases"])
        self.assertIn("Currency (ISO 4217): EUR.", f["spend"])
        self.assertIn("A list: items joined with '; ' in the CSV.", f["atc_codes"])
        self.assertIn("Vocabulary: ATC.", f["atc_codes"])
        self.assertIn("Also read as missing: 'Unknown'.", f["phase"])
        self.assertIn("'NA' is a value, not a missing one: Not applicable (ClinicalTrials.gov).", f["phase"])
        self.assertEqual(cr.field_description({"name": "x", "description": "Licence number (PA or EU)"}),
                         "Licence number (PA or EU).")
        self.assertEqual(cr.field_description({"name": "x", "description": "Two sentences. (One aside.)"}),
                         "Two sentences. (One aside.)")


class TestRecordSet(unittest.TestCase):
    def setUp(self):
        self.rs = cr.record_set("demo_set", SCHEMA, "demo_set.csv", "demo_set", "Rows.")

    def test_one_field_per_column_in_order(self):
        self.assertEqual(self.rs["@type"], "cr:RecordSet")
        self.assertEqual([f["name"] for f in self.rs["field"]], [f["name"] for f in SCHEMA["fields"]])
        for f in self.rs["field"]:
            self.assertEqual(f["@type"], "cr:Field")
            self.assertEqual(f["@id"], BASE + "demo_set/#" + f["name"])  # ADS-1 section 4.4 field URI
            self.assertIn(f["dataType"], DATA_TYPES)
            self.assertEqual(f["source"]["fileObject"], {"@id": "demo_set.csv"})
            self.assertEqual(f["source"]["extract"], {"column": f["name"]})

    def test_list_field_split_by_separator(self):
        atc = next(f for f in self.rs["field"] if f["name"] == "atc_codes")
        self.assertTrue(atc["isArray"])
        self.assertEqual(atc["source"]["transform"], {"separator": "; "})
        self.assertNotIn("isArray", next(f for f in self.rs["field"] if f["name"] == "case_id"))

    def test_key_from_primary_key(self):
        self.assertEqual(self.rs["key"], {"@id": BASE + "demo_set/#case_id"})
        two = cr.record_set("demo_set", dict(SCHEMA, primaryKey=["case_id", "opened"]), "f", "demo_set", "")
        self.assertEqual(two["key"], [{"@id": BASE + "demo_set/#case_id"}, {"@id": BASE + "demo_set/#opened"}])
        none = cr.record_set("demo_set", {k: v for k, v in SCHEMA.items() if k != "primaryKey"}, "f", "demo_set", "")
        self.assertNotIn("key", none)

    def test_vocabulary_equivalent_property(self):
        """ADS-1 section 5.1: a vocabulary with a Wikidata property names it in equivalentProperty."""
        by_name = {f["name"]: f for f in self.rs["field"]}
        self.assertEqual(by_name["atc_codes"]["equivalentProperty"], "http://www.wikidata.org/prop/direct/P267")
        self.assertNotIn("equivalentProperty", by_name["case_id"])
        rs = cr.record_set("x", {"fields": [{"name": "nct_id", "type": "string", "x_vocabulary": "NCT ID"},
                                            {"name": "lei", "type": "string", "x_vocabulary": "GLEIF LEI"},
                                            {"name": "bnf", "type": "string", "x_vocabulary": "BNF"}]}, "f", "x", "")
        self.assertEqual([f.get("equivalentProperty") for f in rs["field"]],
                         ["http://www.wikidata.org/prop/direct/P3098", "http://www.wikidata.org/prop/direct/P1278",
                          None])

    def test_loader_notes(self):
        """Values a type-guessing loader changes are named in the field descriptions; the RecordSet says to read
        the CSV as text."""
        schema = {"missingValues": [""], "fields": [
            {"name": "din", "type": "string"}, {"name": "phase", "type": "string",
                                                "x_missing_meaning": {"NA": "Not applicable"}},
            {"name": "status", "type": "string", "missingValues": ["", "N/A"]},
            {"name": "title", "type": "string"}, {"name": "n", "type": "integer"}]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.csv"
            path.write_text("din,phase,status,title,n\r\n00000019,NA,N/A,Aspirin 100,1\r\n"
                            "00000027,PHASE1,Active,Ibuprofen,2\r\n4949729,NA,,3,3\r\n", encoding="utf-8")
            notes = cr.loader_notes(path, schema)
            self.assertEqual(cr.loader_notes(Path(tmp) / "missing.csv", schema), {})
        self.assertEqual(set(notes), {"din", "phase"})  # N/A is declared missing in status; title is mostly text
        self.assertIn("'00000019'", notes["din"][0])
        self.assertIn("leading zeros", notes["din"][0])
        self.assertIn("'NA' (2 rows)", notes["phase"][0])
        rs = cr.record_set("x", schema, "x.csv", "x", "Rows.", notes)
        self.assertIn(cr.READ_AS_TEXT, rs["description"])
        phase = next(f for f in rs["field"] if f["name"] == "phase")
        self.assertIn("'NA' is a value, not a missing one: Not applicable.", phase["description"])
        self.assertIn("load as missing with pandas defaults", phase["description"])
        self.assertNotIn(cr.READ_AS_TEXT, cr.record_set("x", schema, "x.csv", "x", "Rows.")["description"])


class TestDatasetDoc(unittest.TestCase):
    def doc(self, **kw):
        d = entry(**kw)
        return d, cr.dataset_doc(d, SCHEMA, SRC, PKG, REFS, d["version"])

    def test_shape(self):
        d, doc = self.doc()
        self.assertEqual(doc["@context"], cr.CONTEXT)
        self.assertEqual(doc["@type"], "sc:Dataset")
        self.assertEqual(doc["@id"], BASE + "demo_set/")
        self.assertEqual(doc["conformsTo"], ["http://mlcommons.org/croissant/1.1", "http://mlcommons.org/croissant/RAI/1.0"])
        for k in ("name", "description", "url", "license", "creator", "publisher", "citeAs", "datePublished",
                  "version", "distribution", "recordSet"):
            self.assertTrue(doc.get(k), k)
        self.assertEqual(doc["creator"]["name"], "Priya Life Science")
        self.assertEqual(doc["publisher"]["name"], "Priya Life Science")
        self.assertEqual(doc["version"], "1.9.0+data.2026-12-07")
        self.assertEqual(doc["sdVersion"], "1.0")
        self.assertEqual(doc["datePublished"], "2026-10-13")
        self.assertIn("@misc{airmid_demo_set_20261207", doc["citeAs"])
        self.assertEqual(doc["isBasedOn"]["url"], "https://demo.example/api/cases.csv")
        self.assertEqual(doc["isBasedOn"]["publisher"]["name"], "Demo Agency")
        self.assertEqual(len(doc["recordSet"]), 1)
        self.assertEqual(doc["recordSet"][0]["name"], "demo_set")
        # the context is the Croissant 1.1 one (Appendix 1), with schema.org as https (see the module docstring)
        self.assertEqual(doc["@context"]["@vocab"], "https://schema.org/")
        self.assertEqual(doc["@context"]["cr"], "http://mlcommons.org/croissant/")
        self.assertEqual(doc["@context"]["rai"], "http://mlcommons.org/croissant/RAI/")
        self.assertEqual(doc["@context"]["dataType"], {"@id": "cr:dataType", "@type": "@vocab"})

    def test_url_is_own_page_or_card(self):
        self.assertEqual(self.doc()[1]["url"], "https://priyalifescience.com/airmed#ds-demo_set")
        self.assertEqual(self.doc(browse_url="https://priyalifescience.com/medicines")[1]["url"],
                         "https://priyalifescience.com/medicines")

    def test_single_licence_per_dataset(self):
        self.assertEqual(self.doc()[1]["license"], ["https://spdx.org/licenses/CC-BY-4.0.html"])
        self.assertEqual(self.doc(licence_id="LicenseRef-airmid-demo-terms")[1]["license"],
                         ["https://demo.example/terms"])
        both = self.doc(licence_id="CC0-1.0 AND CC-BY-4.0")[1]["license"]
        self.assertEqual(both, ["https://spdx.org/licenses/CC0-1.0.html", "https://spdx.org/licenses/CC-BY-4.0.html"])
        usage = self.doc()[1]["usageInfo"]
        self.assertIn("CC BY 4.0, as stated by the publisher.", usage["text"])
        self.assertIn("A licence note.", usage["text"])
        self.assertEqual(usage["url"], "https://demo.example/licence")

    def test_live_copy_has_no_checksums(self):
        _, doc = self.doc()
        self.assertIs(doc["isLiveDataset"], True)
        fo = doc["distribution"][0]
        self.assertEqual(fo["@type"], "cr:FileObject")
        self.assertEqual(fo["encodingFormat"], "text/csv")
        self.assertEqual(fo["contentUrl"], BASE + "demo_set/demo_set.csv")
        self.assertEqual(fo["contentSize"], "1234 B")
        self.assertNotIn("sha256", fo)
        self.assertNotIn("md5", fo)

    def test_frozen_copy_has_checksums(self):
        d = entry()
        doc = cr.dataset_doc(d, SCHEMA, SRC, PKG, REFS, d["version"], frozen=True)
        self.assertIs(doc["isLiveDataset"], False)
        self.assertEqual(doc["distribution"][0]["sha256"], "ab" * 32)
        # the CSV next to the frozen file, never the website file the next refresh replaces
        self.assertEqual(doc["distribution"][0]["contentUrl"], "demo_set.csv")

    def test_temporal_coverage(self):
        d = dict(entry(), temporal={"start": "2013", "end": "2026-11-30", "fields": ["year", "updated"]})
        doc = cr.dataset_doc(d, SCHEMA, SRC, PKG, REFS, d["version"])
        self.assertEqual(doc["temporalCoverage"], "2013/2026-11-30")
        self.assertNotIn("temporalCoverage", self.doc()[1])

    def test_rai_from_registry_and_package(self):
        _, doc = self.doc()
        self.assertIn("Demo Agency", doc["rai:dataCollection"])
        self.assertIn("Current list at each collection", doc["rai:dataCollection"])
        self.assertEqual(doc["rai:dataCollectionType"], SRC["rai"]["collection_type"])
        self.assertIn("contact_email", doc["rai:dataCollectionRawData"])
        self.assertIn("Changed by Airmid Éireann: selected fields.", doc["rai:dataManipulationProtocol"])
        self.assertIn("1 exact duplicate row", doc["rai:dataManipulationProtocol"])
        self.assertEqual(doc["rai:personalSensitiveInformation"][0], "No personal names.")
        self.assertIn("2 values blanked", doc["rai:personalSensitiveInformation"][1])
        self.assertEqual(doc["rai:dataLimitations"], ["Selected fields only.", "Not for advertising.",
                                                      "Not medical advice."])
        self.assertIn("Zenodo", doc["rai:dataReleaseMaintenancePlan"])

    def test_catalog_note_not_repeated(self):
        src = dict(SRC, card=dict(SRC["card"], uses_to_avoid="Not medical advice (Airmid catalog note)."))
        d = entry()
        doc = cr.dataset_doc(d, SCHEMA, src, PKG, REFS, d["version"])
        self.assertEqual(sum("medical advice" in x.lower() for x in doc["rai:dataLimitations"]), 1)

    def test_json_serialisable(self):
        json.dumps(self.doc()[1], ensure_ascii=False)


class TestRootDoc(unittest.TestCase):
    def setUp(self):
        self.entries = [(entry("demo_set"), SCHEMA, SRC, PKG),
                        (entry("other_set", licence_id="LicenseRef-airmid-demo-terms", publisher="Other Office"),
                         SCHEMA, SRC, PKG),
                        (entry("third_set", licence_id="CC-BY-4.0"), SCHEMA, {}, {})]
        self.catalog = {"version": "1.9.0+data.2026-12-07", "release": "2026-12-07T05:40:00+00:00",
                        "homepage": "https://priyalifescience.com/airmed",
                        "datasets": [e[0] for e in self.entries]}
        self.doc = cr.root_doc(self.catalog, self.entries, {"id": "https://doi.org/10.5281/zenodo.1",
                                                            "title": "Airmid"}, REFS, citation="@misc{x}")

    def test_mixed_licences_listed_once_each(self):
        self.assertEqual(self.doc["license"], ["https://spdx.org/licenses/CC-BY-4.0.html", "https://demo.example/terms"])
        for text in (self.doc["description"], self.doc["usageInfo"]["text"]):
            self.assertIn("each RecordSet keeps the licence of its source dataset", text)
            self.assertIn("<key>/croissant.json", text)

    def test_one_file_and_record_set_per_dataset(self):
        self.assertEqual([fo["@id"] for fo in self.doc["distribution"]],
                         ["demo_set/demo_set.csv", "other_set/other_set.csv", "third_set/third_set.csv"])
        self.assertEqual([rs["name"] for rs in self.doc["recordSet"]], ["demo_set", "other_set", "third_set"])
        for rs in self.doc["recordSet"]:
            key = rs["name"]
            self.assertIn(f"{BASE}{key}/croissant.json", rs["description"])
            for f in rs["field"]:
                self.assertEqual(f["source"]["fileObject"], {"@id": f"{key}/{key}.csv"})
        other = self.doc["recordSet"][1]["description"]
        self.assertIn("Demo publisher terms", other)
        self.assertIn("https://demo.example/terms", other)

    def test_root_metadata(self):
        self.assertEqual(self.doc["identifier"], "https://doi.org/10.5281/zenodo.1")
        self.assertEqual(self.doc["citeAs"], "@misc{x}")
        self.assertEqual(self.doc["datePublished"], "2026-10-13")
        self.assertEqual(self.doc["dateModified"], "2026-12-07T05:40:00+00:00")
        self.assertIs(self.doc["isLiveDataset"], True)
        self.assertEqual(self.doc["rai:dataCollectionType"], [SRC["rai"]["collection_type"]])
        self.assertIn("4 values blanked", self.doc["rai:personalSensitiveInformation"][0])
        ids = [x["@id"] for x in self.doc["distribution"]] + [x["@id"] for x in self.doc["recordSet"]] + \
              [f["@id"] for rs in self.doc["recordSet"] for f in rs["field"]]
        self.assertEqual(len(ids), len(set(ids)))


class TestFixtureRelease(unittest.TestCase):
    """build() on a fixture release: every approved dataset, a few real rows each."""

    @classmethod
    def setUpClass(cls):
        fx = _module(HERE / "make_fixture_release.py", "make_fixture_release")
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dist = Path(cls.tmp.name) / "dist" / "v1"
        fx.build_fixture_release(cls.dist, Path(cls.tmp.name) / "out")
        cls.result = cr.build(cls.dist)
        cls.catalog = json.loads((cls.dist / "catalog.json").read_text(encoding="utf-8"))
        cls.root = json.loads((cls.dist / "croissant.json").read_text(encoding="utf-8"))
        cls.registry = load_registry()
        cls.refs = licence_refs()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_every_dataset_has_its_file(self):
        keys = [d["key"] for d in self.catalog["datasets"]]
        self.assertEqual(self.result["datasets"], len(keys))
        self.assertEqual([rs["name"] for rs in self.root["recordSet"]], keys)
        for d in self.catalog["datasets"]:
            doc = json.loads((self.dist / d["key"] / "croissant.json").read_text(encoding="utf-8"))
            schema = json.loads((self.dist / d["key"] / "schema.json").read_text(encoding="utf-8"))
            self.assertEqual(doc["license"], cr.licence_urls(d["licence_id"], self.refs), d["key"])
            self.assertEqual(len(doc["license"]), len(d["licence_id"].split(" AND ")), d["key"])
            rs = doc["recordSet"][0]
            self.assertEqual([f["name"] for f in rs["field"]], [f["name"] for f in schema["fields"]], d["key"])
            field_ids = {f["@id"] for f in rs["field"]}
            keys_ = rs.get("key", [])
            for k in keys_ if isinstance(keys_, list) else [keys_]:
                self.assertIn(k["@id"], field_ids, d["key"])
            self.assertEqual(bool(rs.get("key")), bool(schema.get("primaryKey")), d["key"])
            self.assertTrue(all(f["dataType"] in DATA_TYPES for f in rs["field"]), d["key"])
            self.assertIs(doc["isLiveDataset"], True)
            self.assertNotIn("sha256", doc["distribution"][0])
            for k in ("rai:dataCollection", "rai:personalSensitiveInformation", "rai:dataLimitations"):
                self.assertTrue(doc.get(k), f"{d['key']} {k}")
            self.assertEqual(doc["version"], self.catalog["version"])

    def test_root_lists_every_licence(self):
        wanted = []
        for d in self.catalog["datasets"]:
            for u in cr.licence_urls(d["licence_id"], self.refs):
                if u not in wanted:
                    wanted.append(u)
        self.assertEqual(self.root["license"], wanted)
        self.assertGreater(len(wanted), 5)

    def test_text_rules(self):
        for p in [self.dist / "croissant.json"] + sorted(self.dist.glob("*/croissant.json")):
            text = p.read_text(encoding="utf-8")
            self.assertNotIn("Medically reviewed", text, p)
            self.assertNotIn("Priya Life Sciences", text, p)
            self.assertIsNone(re.search(r"\bx_(review|inference|reviewed|decisions)\b", text), p)

    def test_frozen_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            import shutil
            frozen = Path(tmp) / "v1"
            shutil.copytree(self.dist, frozen)
            cr.build(frozen, frozen=True)
            root = json.loads((frozen / "croissant.json").read_text(encoding="utf-8"))
            self.assertIs(root["isLiveDataset"], False)
            sha = {d["key"]: d["files"][0]["sha256"] for d in self.catalog["datasets"]}
            for fo in root["distribution"]:
                self.assertEqual(fo["sha256"], sha[fo["@id"].split("/")[0]])
                self.assertEqual(fo["contentUrl"], fo["@id"])  # <key>/<key>.csv, relative to the root file
            for d in self.catalog["datasets"]:
                doc = json.loads((frozen / d["key"] / "croissant.json").read_text(encoding="utf-8"))
                self.assertEqual(doc["distribution"][0]["contentUrl"], f"{d['key']}.csv")
                self.assertTrue((frozen / d["key"] / doc["distribution"][0]["contentUrl"]).exists())
        # frozen_docs() writes nothing: the live files stay live
        before = (self.dist / "croissant.json").read_bytes()
        docs = cr.frozen_docs(self.dist)
        self.assertEqual((self.dist / "croissant.json").read_bytes(), before)
        self.assertIs(docs["croissant.json"]["isLiveDataset"], False)
        self.assertEqual(len(docs), len(self.catalog["datasets"]) + 1)

    def test_field_ids_are_field_uris(self):
        for rs in self.root["recordSet"]:
            for f in rs["field"]:
                self.assertEqual(f["@id"], f"{BASE}{rs['name']}/#{f['name']}")


if __name__ == "__main__":
    unittest.main()
