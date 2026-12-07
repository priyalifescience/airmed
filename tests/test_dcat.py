"""tools/dcat.py (ADS-1 phase D, section 5.3): DCAT-AP 3.0.1 JSON-LD and Turtle for a release.

Offline. Unit tests on a small hand-made catalog (licences on the Distributions, rights statements, rights holders,
conformsTo links, per-dataset identifier, version, issued, spatial, keywords, themes and landing pages, labelled
vocabulary terms), then the tool on a fixture release built from tests/fixtures. The SHACL validation (pySHACL with the
DCAT-AP 3.0.1 shapes in tools/gate/shacl/) runs in the gate environment, not here."""

import contextlib
import importlib.util
import io
import json
import re
import tempfile
import unittest
from pathlib import Path

from airmed.output import DATAPACKAGE_PROFILE
from airmed.registry import load_registry

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent / "tools"


def _module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


dcat = _module(TOOLS / "dcat.py", "dcat_tool")

BASE = "https://priyalifescience.com/opendata/airmid/v1/"
EU = "http://publications.europa.eu/resource/authority/"
NAL_CC_BY = EU + "licence/CC_BY_4_0"
REFS = {"LicenseRef-airmid-demo-terms": {"title": "Demo publisher terms", "path": "https://demo.example/terms"}}


def entry(key, publisher="Demo Agency", licence_id="CC-BY-4.0", browse_url="https://priyalifescience.com/airmed",
          **extra):
    d = {"key": key, "title": f"Demo: {key}", "publisher": publisher,
         "licence": f"Licence text of {key}.", "licence_url": f"https://demo.example/{key}/licence",
         "attribution": f"Source: {publisher}.", "licence_notes": [f"Note for {key}."],
         "source_endpoint": "https://demo.example/api/{table}/rows.csv", "browse_url": browse_url,
         "records": 1234, "retrieved": "2026-12-07T05:00:00+00:00",
         "files": [{"format": "csv", "url": f"{BASE}{key}/{key}.csv", "sha256": "ab" * 32, "bytes": 10},
                   {"format": "json", "url": f"{BASE}{key}/{key}.json", "sha256": "cd" * 32, "bytes": 20},
                   {"format": "datapackage", "url": f"{BASE}{key}/datapackage.json", "sha256": "ef" * 32,
                    "bytes": 30}],
         "version": "1.9.0+data.2026-12-07", "schema_url": f"{BASE}{key}/schema.json", "licence_id": licence_id,
         "keywords": [f"{key} words", "demo"], "spatial": ["IE"], "first_released": "2026-10-13"}
    d.update(extra)
    return d


CATALOG = {
    "name": "Airmid Éireann: Ireland's Open Pharma Data Project", "homepage": "https://priyalifescience.com/airmed",
    "release": "2026-12-07T05:40:00+00:00", "version": "1.9.0+data.2026-12-07",
    "datasets": [
        entry("alpha_set", browse_url="https://priyalifescience.com/medicines", spatial=["IE", "GB"],
              temporal={"start": "2013", "end": "2022-06-30"}),
        entry("beta_set", publisher="Other Office", licence_id="LicenseRef-airmid-demo-terms", spatial=["EU"],
              first_released="2026-11-07"),
        entry("gamma_set", licence_id="CC0-1.0 AND CC-BY-4.0", spatial=["WORLD", "US"]),
        entry("delta_set", publisher="Demo Agency!", spatial=["XX"]),  # same slug as "Demo Agency"; no URI for XX
    ],
}
REGISTRY = {
    "alpha_set": {"licence_nal": NAL_CC_BY, "themes": ["HEAL", "ECON"], "cadence": "P7D"},
    "beta_set": {"licence_nal": "", "themes": ["HEAL"], "cadence": "P1M"},
    "gamma_set": {"licence_nal": "", "themes": ["HEAL", "TECH"]},
    "delta_set": {"licence_nal": NAL_CC_BY, "themes": ["HEAL"]},
}


def build(catalog=CATALOG, registry=REGISTRY, refs=REFS, dist=None):
    with contextlib.redirect_stderr(io.StringIO()) as err:
        doc = dcat.build(catalog, registry=registry, refs=refs, dist=dist)
    return doc, err.getvalue()


def nodes(doc):
    return {n["@id"]: n for n in doc["@graph"] if "@id" in n}


def as_list(v):
    return v if isinstance(v, list) else [v]


class TestDcat(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc, cls.err = build()
        cls.nodes = nodes(cls.doc)
        cls.ds = {n["dct:identifier"]: n for n in cls.doc["@graph"] if n.get("@type") == "dcat:Dataset"}

    def dists(self, key):
        return {d["@id"].split("/")[-1].split("#")[0]: d for d in self.ds[key]["dcat:distribution"]}

    def test_licence_only_on_distributions(self):
        for key, ds in self.ds.items():
            self.assertNotIn("dct:license", ds, key)
            self.assertNotIn("dct:rights", ds, key)
            for dist in ds["dcat:distribution"]:
                lic = self.nodes[dist["dct:license"]["@id"]]
                self.assertEqual(lic["@type"], "dct:LicenseDocument")
                self.assertTrue(lic["rdfs:label"]["@value"])
                rights = self.nodes[dist["dct:rights"]["@id"]]
                self.assertEqual(rights["@type"], "dct:RightsStatement")

    def test_licence_document_nal_and_type(self):
        lic = self.nodes[self.dists("alpha_set")["alpha_set.csv"]["dct:license"]["@id"]]
        self.assertEqual(lic["@id"], NAL_CC_BY)
        self.assertEqual(lic["skos:inScheme"], {"@id": EU + "licence"})
        self.assertEqual(lic["rdfs:seeAlso"], {"@id": "https://spdx.org/licenses/CC-BY-4.0.html"})
        self.assertEqual(lic["dct:type"], [{"@id": "http://purl.org/adms/licencetype/Attribution"}])
        attribution = self.nodes["http://purl.org/adms/licencetype/Attribution"]
        self.assertEqual(attribution["skos:prefLabel"]["@value"], "Attribution")
        self.assertEqual(attribution["skos:inScheme"], {"@id": "http://purl.org/adms/licencetype/1.0"})
        # no EU authority URI: the licence's own page, titled from licence_refs, no licence type
        beta = self.nodes[self.dists("beta_set")["beta_set.csv"]["dct:license"]["@id"]]
        self.assertEqual(beta["@id"], "https://demo.example/terms")
        self.assertEqual(beta["rdfs:label"]["@value"], "Demo publisher terms")
        self.assertNotIn("dct:type", beta)
        # two licences together: one node naming both, linking each licence page
        gamma = self.nodes[self.dists("gamma_set")["gamma_set.csv"]["dct:license"]["@id"]]
        self.assertEqual(gamma["@id"], BASE + "gamma_set/#licence")
        self.assertIn("(CC0-1.0) AND", gamma["rdfs:label"]["@value"])
        self.assertEqual([x["@id"] for x in gamma["rdfs:seeAlso"]],
                         ["https://spdx.org/licenses/CC0-1.0.html", "https://spdx.org/licenses/CC-BY-4.0.html"])
        # alpha and delta share one licence node
        self.assertEqual(sum(1 for n in self.doc["@graph"] if n.get("@id") == NAL_CC_BY), 1)

    def test_rights_statement(self):
        rights = self.nodes[BASE + "alpha_set/#rights"]
        self.assertEqual(rights["rdfs:label"]["@value"], "Licence text of alpha_set.")
        self.assertEqual([c["@value"] for c in rights["rdfs:comment"]],
                         ["Attribution: Source: Demo Agency.", "Note for alpha_set."])
        self.assertEqual(rights["rdfs:seeAlso"], {"@id": "https://demo.example/alpha_set/licence"})

    def test_rights_holder_agent_per_publisher(self):
        holders = {k: ds["dct:rightsHolder"]["@id"] for k, ds in self.ds.items()}
        self.assertEqual(holders["alpha_set"], holders["gamma_set"])
        self.assertNotEqual(holders["alpha_set"], holders["beta_set"])
        self.assertNotEqual(holders["alpha_set"], holders["delta_set"])  # same slug, other publisher
        self.assertEqual(self.nodes[holders["alpha_set"]], {"@id": holders["alpha_set"], "@type": "foaf:Agent",
                                                            "foaf:name": "Demo Agency"})
        self.assertEqual(self.nodes[holders["delta_set"]]["foaf:name"], "Demo Agency!")
        for ds in self.ds.values():
            self.assertEqual(ds["dct:publisher"], {"@id": "https://priyalifescience.com/#organization"})

    def test_distributions_and_conformance(self):
        d = self.dists("alpha_set")
        self.assertEqual(sorted(d), ["alpha_set.csv", "alpha_set.json", "croissant.json", "datapackage.json"])
        csv = d["alpha_set.csv"]
        self.assertEqual(csv["dct:conformsTo"], {"@id": BASE + "alpha_set/schema.json", "@type": "dct:Standard"})
        self.assertEqual(csv["dct:format"], {"@id": EU + "file-type/CSV"})
        self.assertEqual(csv["dcat:mediaType"]["@id"], "https://www.iana.org/assignments/media-types/text/csv")
        self.assertEqual(csv["dcat:accessURL"], {"@id": BASE + "alpha_set/"})
        self.assertEqual(csv["dcat:downloadURL"], {"@id": BASE + "alpha_set/alpha_set.csv"})
        self.assertEqual(csv["dcat:byteSize"]["@value"], "10")
        self.assertEqual(csv["spdx:checksum"]["spdx:checksumValue"]["@value"], "ab" * 32)
        self.assertEqual(csv["spdx:checksum"]["spdx:algorithm"]["@id"], "spdx:checksumAlgorithm_sha256")
        self.assertNotIn("dct:conformsTo", d["alpha_set.json"])
        pkg = d["datapackage.json"]
        self.assertEqual(pkg["dct:format"], {"@id": EU + "file-type/JSON"})
        self.assertEqual(pkg["dct:conformsTo"], {"@id": DATAPACKAGE_PROFILE})
        self.assertEqual(self.nodes[DATAPACKAGE_PROFILE]["@type"], "dct:Standard")
        cro = d["croissant.json"]
        self.assertEqual(cro["dct:format"], {"@id": EU + "file-type/JSON_LD"})
        self.assertTrue(cro["dcat:mediaType"]["@id"].endswith("application/ld+json"))
        self.assertEqual(cro["dct:conformsTo"], {"@id": "http://mlcommons.org/croissant/1.1"})
        self.assertNotIn("dcat:byteSize", cro)  # no release folder given

    def test_dataset_properties(self):
        a = self.ds["alpha_set"]
        self.assertEqual(a["@id"], BASE + "alpha_set/")
        self.assertEqual(a["dcat:version"], "1.9.0+data.2026-12-07")
        self.assertEqual(a["dct:issued"], {"@value": "2026-10-13", "@type": "xsd:date"})
        self.assertEqual(a["dct:modified"], {"@value": "2026-12-07T05:00:00+00:00", "@type": "xsd:dateTime"})
        self.assertEqual([k["@value"] for k in a["dcat:keyword"]], ["alpha_set words", "demo"])
        self.assertEqual(a["dcat:theme"], [{"@id": EU + "data-theme/HEAL"}, {"@id": EU + "data-theme/ECON"}])
        self.assertEqual(a["dct:accrualPeriodicity"], {"@id": EU + "frequency/WEEKLY"})
        self.assertEqual(self.ds["beta_set"]["dct:accrualPeriodicity"], {"@id": EU + "frequency/MONTHLY"})
        self.assertEqual(a["dct:accessRights"], {"@id": EU + "access-right/PUBLIC"})
        self.assertEqual(a["prov:wasDerivedFrom"], {"@id": "https://demo.example/api/"})
        self.assertEqual(a["dct:conformsTo"], {"@id": dcat.ADS1_URI})
        self.assertEqual(a["foaf:page"], {"@id": BASE + "quality.json"})
        self.assertEqual(self.nodes[BASE + "quality.json"]["@type"], "foaf:Document")
        self.assertEqual(self.nodes[dcat.ADS1_URI]["@type"], "dct:Standard")
        self.assertEqual(a["dct:temporal"], {"@type": "dct:PeriodOfTime",
                                             "dcat:startDate": {"@value": "2013", "@type": "xsd:gYear"},
                                             "dcat:endDate": {"@value": "2022-06-30", "@type": "xsd:date"}})
        self.assertNotIn("dct:temporal", self.ds["beta_set"])  # the catalog gives no span
        self.assertNotIn("dct:language", a)

    def test_landing_page_only_for_own_pages(self):
        self.assertEqual(self.ds["alpha_set"]["dcat:landingPage"]["@id"], "https://priyalifescience.com/medicines")
        for key in ("beta_set", "gamma_set", "delta_set"):
            self.assertNotIn("dcat:landingPage", self.ds[key], key)

    def test_spatial_per_dataset(self):
        sp = {k: [x["@id"] for x in ds.get("dct:spatial", [])] for k, ds in self.ds.items()}
        self.assertEqual(sp["alpha_set"], [EU + "country/IRL", EU + "country/GBR"])
        self.assertEqual(sp["beta_set"], [EU + "continent/EUROPE"])
        self.assertEqual(sp["gamma_set"], ["https://sws.geonames.org/6295630/", EU + "country/USA"])
        self.assertEqual(sp["delta_set"], [])  # XX has no authority URI: left out, with a warning
        self.assertIn("'XX'", self.err)
        self.assertEqual(self.nodes[EU + "country/IRL"]["skos:prefLabel"]["@value"], "Ireland")
        self.assertEqual(self.nodes[EU + "continent/EUROPE"]["skos:inScheme"], {"@id": EU + "continent"})
        self.assertEqual(self.nodes["https://sws.geonames.org/6295630/"]["@type"], "dct:Location")

    def test_vocabulary_terms_labelled_once(self):
        graph = self.doc["@graph"]
        ids = [n["@id"] for n in graph if "@id" in n]
        self.assertEqual(len(ids), len(set(ids)))
        concepts = [n for n in graph if "skos:Concept" in as_list(n.get("@type"))]
        self.assertGreater(len(concepts), 8)
        for n in concepts:
            self.assertTrue(n.get("skos:prefLabel", {}).get("@value"), n["@id"])
            self.assertTrue(n.get("skos:inScheme"), n["@id"])
        self.assertEqual(self.nodes[EU + "data-theme/HEAL"]["skos:prefLabel"]["@value"], "Health")
        self.assertEqual(self.nodes[EU + "file-type/JSON_LD"]["skos:prefLabel"]["@value"], "JSON-LD")
        self.assertNotIn("no label", self.err)

    def test_catalogue(self):
        cat = self.nodes[BASE + "dcat.jsonld#catalog"]
        for k in ("dct:title", "dct:description", "dct:publisher"):
            self.assertTrue(cat.get(k), k)
        self.assertNotIn("dct:license", cat)
        self.assertEqual(cat["dct:issued"], {"@value": "2026-10-13", "@type": "xsd:date"})
        self.assertEqual(cat["dcat:themeTaxonomy"]["dct:title"]["@value"], "Data theme")
        self.assertEqual([x["@id"] for x in cat["dcat:dataset"]], [BASE + k + "/" for k in
                                                                    ("alpha_set", "beta_set", "gamma_set",
                                                                     "delta_set")])
        self.assertEqual(len(cat["dct:spatial"]), 5)
        publisher = self.nodes["https://priyalifescience.com/#organization"]
        self.assertEqual(publisher["foaf:name"], "Priya Life Science")

    def test_croissant_byte_size_from_release_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "alpha_set").mkdir()
            (Path(tmp) / "alpha_set" / "croissant.json").write_bytes(b"{}\n")
            doc, _ = build(dist=Path(tmp))
        ds = next(n for n in doc["@graph"] if n.get("dct:identifier") == "alpha_set")
        cro = next(d for d in ds["dcat:distribution"] if d["@id"].endswith("croissant.json#distribution"))
        self.assertEqual(cro["dcat:byteSize"]["@value"], "3")

    def test_iri(self):
        self.assertEqual(dcat.iri("https://x.example/api/{table}/rows"), "https://x.example/api/")
        self.assertEqual(dcat.iri("https://x.example/a b"), "https://x.example/a%20b")
        self.assertEqual(dcat.when("2026-12"), {"@value": "2026-12", "@type": "xsd:gYearMonth"})


class TestTurtle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc, _ = build()
        cls.ttl = dcat.to_turtle(cls.doc)
        cls.blocks = {}
        for block in cls.ttl.split("\n\n"):
            m = re.match(r"<([^>]+)>\n", block)
            if m:
                cls.blocks[m.group(1)] = block

    def test_prefixes_and_subjects(self):
        for k, v in dcat.CONTEXT.items():
            self.assertIn(f"@prefix {k}: <{v}> .", self.ttl)
        ids = [n["@id"] for n in self.doc["@graph"]]
        for i in ids:
            self.assertIn(i, self.blocks)
        dist_ids = [d["@id"] for n in self.doc["@graph"] if n.get("@type") == "dcat:Dataset"
                    for d in n["dcat:distribution"]]
        for i in dist_ids:  # distributions become their own subjects
            self.assertIn(i, self.blocks)

    def test_licence_on_distribution_subjects_only(self):
        ds = self.blocks[BASE + "alpha_set/"]
        self.assertNotIn("dct:license", ds)
        self.assertIn("dct:rightsHolder <", ds)
        csv = self.blocks[BASE + "alpha_set/alpha_set.csv#distribution"]
        self.assertIn(f"dct:license <{NAL_CC_BY}>", csv)
        self.assertIn("dct:conformsTo <" + BASE + "alpha_set/schema.json>", csv)
        self.assertIn('"Ireland"@en', self.blocks[EU + "country/IRL"])

    def test_literals_escaped(self):
        cat = dict(CATALOG, datasets=[entry("alpha_set", title='Quote " and \\ and\nline')])
        ttl = dcat.to_turtle(build(catalog=cat)[0])
        self.assertIn('Quote \\" and \\\\ and\\nline', ttl)


class TestFixtureRelease(unittest.TestCase):
    """main() on a fixture release (every approved dataset, a few real rows each), after tools/croissant.py."""

    @classmethod
    def setUpClass(cls):
        fx = _module(HERE / "make_fixture_release.py", "make_fixture_release")
        cr = _module(TOOLS / "croissant.py", "croissant_tool_for_dcat")
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dist = Path(cls.tmp.name) / "dist" / "v1"
        fx.build_fixture_release(cls.dist, Path(cls.tmp.name) / "out")
        cr.build(cls.dist)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            dcat.main(["--dist", str(cls.dist)])
        cls.err = err.getvalue()
        cls.catalog = json.loads((cls.dist / "catalog.json").read_text(encoding="utf-8"))
        cls.doc = json.loads((cls.dist / "dcat.jsonld").read_text(encoding="utf-8"))
        cls.ttl = (cls.dist / "dcat.ttl").read_text(encoding="utf-8")
        cls.registry = load_registry()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_every_dataset(self):
        ns = nodes(self.doc)
        ds = {n["dct:identifier"]: n for n in self.doc["@graph"] if n.get("@type") == "dcat:Dataset"}
        self.assertEqual(list(ds), [d["key"] for d in self.catalog["datasets"]])
        self.assertEqual(self.err, "")  # every spatial value and vocabulary term is known
        for d in self.catalog["datasets"]:
            key, src, n = d["key"], self.registry[d["key"]], ds[d["key"]]
            self.assertNotIn("dct:license", n, key)
            self.assertEqual([k["@value"] for k in n["dcat:keyword"]], src["keywords"], key)
            self.assertEqual(len(n["dct:spatial"]), len(src["spatial"]), key)
            self.assertEqual([t["@id"].rsplit("/", 1)[-1] for t in n["dcat:theme"]], src["themes"], key)
            self.assertEqual(n["dct:issued"]["@value"], src["first_released"], key)
            self.assertEqual(n["dcat:version"], self.catalog["version"], key)
            self.assertEqual(len(n["dcat:distribution"]), 4, key)
            self.assertEqual("dcat:landingPage" in n, bool(dcat.own_page(d)), key)
            for dist in n["dcat:distribution"]:
                self.assertIn(dist["dct:license"]["@id"], ns, key)
                self.assertIn(dist["dct:rights"]["@id"], ns, key)
            cro = n["dcat:distribution"][-1]
            self.assertEqual(int(cro["dcat:byteSize"]["@value"]),
                             (self.dist / key / "croissant.json").stat().st_size, key)
            lic = ns[n["dcat:distribution"][0]["dct:license"]["@id"]]
            if src.get("licence_nal"):
                self.assertEqual(lic["@id"], src["licence_nal"], key)

    def test_files(self):
        self.assertIn("dcat:Catalog", self.ttl)
        self.assertNotIn("Medically reviewed", self.ttl)
        self.assertNotIn("Priya Life Sciences", self.ttl)
        json.loads((self.dist / "dcat.jsonld").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
