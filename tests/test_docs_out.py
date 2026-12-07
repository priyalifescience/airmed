"""ADS-1 phase F: data dictionaries, dataset cards, the release card and llms.txt (airmed/docs_out.py), and the tools
that package or describe a release (tools/data_archive.py, tools/kaggle_kit.py, tools/zenodo_meta.py,
tools/link_medicines.py). Offline: on a fixture release built from tests/fixtures/release_sample.json."""

import csv
import hashlib
import importlib.util
import json
import re
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path

from airmed import docs_out
from airmed.docs_out import (DICTIONARY_COLUMNS, PERSISTENT_BASE, REPO_URL, STANDARD_DOC_URL, THEME_URI,
                             dictionary_rows, front_matter, hf_licence, read_front_matter, size_category,
                             split_front_matter, tag, urls_in, write_docs)
from airmed.registry import load_registry_document
from airmed.release import LICENCE_SUMMARY
from airmed.schema import ROW_ID, validate_table

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent / "tools"
SECTIONS = ["1. Summary", "2. Motivation", "3. Composition", "4. Collection", "5. Preprocessing", "6. Uses",
            "7. Personal and sensitive data", "8. Known limitations", "9. Licence and attribution", "10. Maintenance",
            "11. Cite"]
KAGGLE_TYPES = {"string", "boolean", "numeric", "datetime", "id", "uuid", "latitude", "longitude", "coordinates",
                "country", "province", "postalcode", "address", "email", "url", "integer", "decimal", "city"}


def _module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _read_csv(path: Path):
    with open(path, encoding="utf-8", newline="") as f:
        rows = list(csv.reader(f))
    return rows[0], rows[1:]


def _headings(card: str) -> list:
    return [line[3:] for line in card.split("\n") if line.startswith("## ")]


class TestHelpers(unittest.TestCase):
    def test_size_category(self):
        self.assertEqual([size_category(n) for n in (0, 999, 1000, 9999, 10_000, 99_999, 100_000, 2_772_894,
                                                     10_000_000)],
                         ["n<1K", "n<1K", "1K<n<10K", "1K<n<10K", "10K<n<100K", "10K<n<100K", "100K<n<1M",
                          "1M<n<10M", "10M<n<100M"])

    def test_hf_licence(self):
        refs = {"LicenseRef-airmid-x": {"title": "X terms", "path": "https://x.example/terms"}}
        self.assertEqual(hf_licence("CC-BY-4.0", refs), {"license": "cc-by-4.0"})
        self.assertEqual(hf_licence("CC0-1.0", refs), {"license": "cc0-1.0"})
        self.assertEqual(hf_licence("ODbL-1.0", refs), {"license": "odbl"})
        self.assertEqual(hf_licence("LicenseRef-airmid-x", refs),
                         {"license": "other", "license_name": "licenseref-airmid-x",
                          "license_link": "https://x.example/terms"})
        self.assertEqual(hf_licence("OGL-UK-3.0", refs)["license_link"], "https://spdx.org/licenses/OGL-UK-3.0.html")
        both = hf_licence("CC0-1.0 AND CC-BY-4.0", refs, "https://statement.example/")
        self.assertEqual(both, {"license": "other", "license_name": "cc0-1.0-and-cc-by-4.0",
                                "license_link": "https://statement.example/"})

    def test_tag_and_urls(self):
        self.assertEqual(tag("Atc codes"), "atc-codes")
        self.assertEqual(tag("R&D (BERD)"), "r-d-berd")
        self.assertEqual(urls_in("https://api.fda.gov/drug/event.json (count= queries only)"),
                         ["https://api.fda.gov/drug/event.json"])
        self.assertEqual(urls_in("a https://x.ie/a; https://y.ie/b. and https://x.ie/a"),
                         ["https://x.ie/a", "https://y.ie/b"])
        self.assertEqual(urls_in("no address"), [])

    def test_front_matter_round_trip(self):
        meta = {"pretty_name": 'EMA: "quoted": Éireann \\ back', "license": "other", "language": ["en"],
                "tags": ["tabular", "a-b"], "size_categories": ["1K<n<10K"], "empty": [],
                "configs": [{"config_name": "default", "data_files": "x.csv"},
                            {"config_name": "two", "data_files": "two/two.csv"}]}
        text = front_matter(meta) + "\n# Title\n\nBody: --- not a header\n"
        self.assertTrue(text.startswith("---\n"))
        self.assertEqual(read_front_matter(text), meta)
        yaml_text, body = split_front_matter(text)
        self.assertNotIn("# Title", yaml_text)
        self.assertTrue(body.startswith("# Title"))
        self.assertEqual(split_front_matter("# no header\n"), ("", "# no header\n"))

    def test_dictionary_rows(self):
        schema = {"fields": [
            {"name": "code", "type": "string", "constraints": {"pattern": "[A-Z]{2}"}, "x_vocabulary": "ISO 3166-1 alpha-2"},
            {"name": "holder", "type": "string", "x_entity": "organisation", "description": "Holder"},
            {"name": "amount", "type": "number", "x_unit": "{count}", "x_currency": "EUR"},
            {"name": "status", "type": "string", "missingValues": ["", "Unknown"], "x_airmid_placeholder_until": "2.0.0",
             "x_missing_meaning": {"NA": "Not applicable; a code"}},
            {"name": "site", "type": "string", "format": "uri", "constraints": {"required": True}},
        ], "missingValues": [""], "primaryKey": ["code"]}
        rows = dictionary_rows("demo_set", schema)
        self.assertEqual([r["field"] for r in rows], ["code", "holder", "amount", "status", "site"])
        self.assertEqual([r["position"] for r in rows], ["1", "2", "3", "4", "5"])
        self.assertTrue(all(set(r) == set(DICTIONARY_COLUMNS) for r in rows))
        code, holder, amount, status, site = rows
        self.assertEqual((code["required"], code["primary_key"], code["pattern"], code["vocabulary"]),
                         ("true", "true", "[A-Z]{2}", "ISO 3166-1 alpha-2"))
        self.assertEqual((holder["entity"], holder["required"], holder["description"]), ("organisation", "false", "Holder"))
        self.assertEqual((amount["unit"], amount["currency"], amount["type"]), ("{count}", "EUR", "number"))
        self.assertEqual(status["missing_values"], "Unknown")
        self.assertEqual(json.loads(status["missing_meaning"]), {"NA": "Not applicable; a code"})
        self.assertEqual((site["format"], site["required"]), ("uri", "true"))
        self.assertEqual(code["field_uri"], "https://priyalifescience.com/opendata/airmid/v1/demo_set/#code")

    def test_pct_never_rounds_a_miss_up_to_100(self):
        self.assertEqual([docs_out._pct(r) for r in (0.75, 0.9996, 0.99999, 0.9999999, 1.0)],
                         ["75.0%", "99.96%", "99.999%", "more than 99.999%", "100.0%"])

    def test_card_from_registry_facts_only(self):
        """A dataset without a registry card block: missing values merged per field, codes that are values, quality
        lines, and no section text that is not a registry, schema, catalog or quality fact."""
        schema = {"fields": [
            {"name": "town", "type": "string", "missingValues": ["", ".", ","], "x_airmid_placeholder_until": "2.0.0",
             "description": "Town"},
            {"name": "phase", "type": "string", "x_missing_meaning": {"NA": "Not applicable (a phase code)"},
             "description": "Phase"},
            {"name": "airmid_row_id", "type": "string", "description": "Row id"}],
            "missingValues": [""], "primaryKey": ["airmid_row_id"], "x_natural_key": ["town", "phase"]}
        d = {"key": "demo_set", "title": "Demo: a set", "publisher": "Demo Agency", "licence": "CC BY 4.0",
             "licence_url": "https://demo.example/licence", "licence_id": "CC-BY-4.0", "attribution": "Source: Demo.",
             "licence_notes": ["Keep this note."], "records": 3, "retrieved": "2026-12-07T05:00:00+00:00",
             "version": "1.9.0+data.2026-12-07", "source_endpoint": "https://demo.example/data.csv",
             "exact_duplicates_dropped": 2}
        source = {"endpoint": "https://demo.example/data.csv (weekly file)", "cadence": "P7D",
                  "fields_never": ["names of people"]}
        ctx = {"refs": {}, "version": d["version"], "base_url": PERSISTENT_BASE, "concept_doi": "10.5281/zenodo.1",
               "version_doi": None, "release": "2026-12-07T05:40:00+00:00", "spatial_values": {},
               "release_description": "Open datasets, collected from official public sources."}
        quality = {"known_issues": ["Outage at the source."],
                   "freshness": {"stale": True, "stale_reason": "Outage at the source."},
                   "pk_unique": False, "pk_problem": "1 repeats, 0 empty",
                   "code_validity": {"phase": {"vocabulary": "Phase", "valid_ratio": 0.9996,
                                               "examples_invalid": ["X"]}}}
        card = docs_out.dataset_card(d, schema, source, ctx, quality=quality)
        self.assertEqual(_headings(card), SECTIONS)
        self.assertIn("- `town`: `.`, `,` also mean missing (legacy placeholders, to be blanked by 2.0.0).", card)
        self.assertIn("- `phase`: `NA` is a value, not missing: Not applicable (a phase code).", card)
        self.assertIn("2 exact duplicate rows (identical in every column) dropped", card)
        self.assertIn("`airmid_row_id` added as the last column", card)
        self.assertIn("`town` + `phase` are unique together where filled", card)
        self.assertIn("Never collected: names of people.", card)
        self.assertIn("Airmid Éireann carries this dataset as part of its collection: Open datasets", card)
        limits = card.split("## 8. Known limitations", 1)[1].split("## 9.", 1)[0]
        self.assertEqual(limits.count("Outage at the source."), 1)  # the stale reason is a known issue already
        self.assertIn("The primary key is not unique in this release (1 repeats, 0 empty)", limits)
        self.assertIn("`phase`: 99.96% of values match the Phase pattern (not matching, e.g. `X`).", limits)
        self.assertIn("- Keep this note.", card)
        self.assertIn("Nothing here is medical advice.", card)
        meta = read_front_matter(card)
        self.assertEqual(meta["source_datasets"], ["https://demo.example/data.csv"])
        self.assertEqual(meta["license"], "cc-by-4.0")


class TestFixtureDocs(unittest.TestCase):
    """write_docs on one fixture release (every approved dataset, a few real rows each)."""

    @classmethod
    def setUpClass(cls):
        cls.fx = _module(HERE / "make_fixture_release.py", "make_fixture_release")
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.dist = root / "dist" / "v1"
        cls.fx.build_fixture_release(cls.dist, root / "out")
        cls.catalog = json.loads((cls.dist / "catalog.json").read_text(encoding="utf-8"))
        cls.entries = {d["key"]: d for d in cls.catalog["datasets"]}
        cls.doc = load_registry_document()
        cls.sources = cls.doc["sources"]
        cls.with_card = next(k for k in cls.entries if cls.sources[k].get("card"))
        cls.without_card = next(k for k in cls.entries if not cls.sources[k].get("card"))
        cls.quality_key = cls.without_card
        cls.quality = {"standard": "ADS-1", "summary": {"stale": [cls.quality_key]}, "datasets": {cls.quality_key: {
            "known_issues": ["A known issue from the source."],
            "freshness": {"retrieved": "2026-11-30T05:00:00+00:00", "stale": True, "stale_reason": "source outage"},
            "pk_unique": True,
            "placeholders": {"some_field": {"Unknown": 12, "until": "2.0.0"}},
            "always_empty": ["empty_field"],
            "code_validity": {"code_field": {"vocabulary": "ATC", "valid_ratio": 0.75, "examples_invalid": ["VO4D"]},
                              "other": {"vocabulary": "ATC", "valid_ratio": None, "examples_invalid": []}}}}}
        cls.result = write_docs(cls.dist, cls.catalog, cls.quality)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def card(self, key):
        return (self.dist / key / "README.md").read_text(encoding="utf-8")

    def schema(self, key):
        return json.loads((self.dist / key / "schema.json").read_text(encoding="utf-8"))

    def test_every_dataset_has_a_dictionary_matching_its_schema(self):
        total = 0
        for key in self.entries:
            path = self.dist / key / "dictionary.csv"
            raw = path.read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), key)
            self.assertIn(b"\r\n", raw)
            header, rows = _read_csv(path)
            self.assertEqual(header, list(DICTIONARY_COLUMNS))
            fields = self.schema(key)["fields"]
            self.assertEqual([r[1] for r in rows], [f["name"] for f in fields], key)
            self.assertEqual([r[3] for r in rows], [f.get("type", "string") for f in fields], key)
            self.assertEqual([r[-1] for r in rows], [f"{PERSISTENT_BASE}{key}/#{f['name']}" for f in fields])
            self.assertEqual([r[14] for r in rows], [f.get("description", "") for f in fields], key)
            total += len(rows)
        header, rows = _read_csv(self.dist / "data_dictionary.csv")
        self.assertEqual(header, list(DICTIONARY_COLUMNS))
        self.assertEqual(len(rows), total)
        self.assertEqual(self.result["dictionary_rows"], total)
        self.assertEqual([r[0] for r in rows if r[2] == "1"], list(self.entries))  # catalog order

    def test_row_id_and_primary_key_in_the_dictionary(self):
        key = next(k for k, d in self.entries.items() if d["primary_key"] == [ROW_ID])
        _, rows = _read_csv(self.dist / key / "dictionary.csv")
        last = dict(zip(DICTIONARY_COLUMNS, rows[-1]))
        self.assertEqual((last["field"], last["primary_key"], last["required"]), (ROW_ID, "true", "true"))
        key = next(k for k, d in self.entries.items() if d["primary_key"] and d["primary_key"] != [ROW_ID])
        _, rows = _read_csv(self.dist / key / "dictionary.csv")
        pk = [r[1] for r in rows if r[11] == "true"]
        names = [x["name"] for x in self.schema(key)["fields"]]
        self.assertEqual(pk, [f for f in names if f in self.entries[key]["primary_key"]])

    def test_cards_yaml_header(self):
        for key, d in self.entries.items():
            meta = read_front_matter(self.card(key))
            self.assertEqual(meta["pretty_name"], d["title"])
            # English field names and docs; values in the source's language where it is not English
            self.assertEqual(meta["language"], ["en"] + ([docs_out.VALUE_LANGUAGES[key]]
                                                         if key in docs_out.VALUE_LANGUAGES else []), key)
            self.assertEqual(meta["configs"], [{"config_name": "default", "data_files": f"{key}.csv"}])
            self.assertEqual(meta["size_categories"], [size_category(d["records"])])
            self.assertEqual(meta["tags"][0], "tabular")
            self.assertIn("mlcroissant", meta["tags"])
            self.assertTrue(meta["source_datasets"] and all(u.startswith("http") for u in meta["source_datasets"]), key)
            if meta["license"] == "other":
                self.assertTrue(meta["license_name"] and meta["license_link"].startswith("http"), key)
            else:
                self.assertIn(meta["license"], docs_out.HF_LICENCES.values())
                self.assertEqual(docs_out.HF_LICENCES[d["licence_id"]], meta["license"])

    def test_cards_have_the_eleven_sections_in_order(self):
        for key in self.entries:
            self.assertEqual(_headings(self.card(key)), SECTIONS, key)

    def test_card_facts_come_from_the_registry_and_catalog(self):
        for key, d in self.entries.items():
            card = self.card(key)
            self.assertIn(d["attribution"], card, key)
            for note in d["licence_notes"]:
                self.assertIn(note, card, key)
            self.assertIn(f"{d['records']:,} records", card)
            self.assertIn(d["version"], card)
            for f in self.schema(key)["fields"]:
                self.assertIn(f"`{f['name']}`", card)
            for never in self.sources[key].get("fields_never") or []:
                self.assertIn(never, card, key)
            for url in (self.sources[key].get("licence_urls") or {}).values():
                self.assertIn(url, card, key)
            for quote in (self.sources[key].get("licence_quotes") or {}).values():
                self.assertIn(f'"{quote}"', card.split("## 9.", 1)[1], key)
            self.assertNotIn("Medically reviewed by", card)
            self.assertNotIn("Priya Life Sciences", card)

    def test_card_text_from_the_registry_card_block(self):
        block = self.sources[self.with_card]["card"]
        card = self.card(self.with_card)
        for part in ("motivation", "limitations", "uses_to_avoid", "personal_data"):
            self.assertIn(block[part], card)
        plain = self.card(self.without_card)
        self.assertIn("Airmid Éireann carries this dataset as part of its collection", plain)

    def test_known_limitations_from_quality(self):
        card = self.card(self.quality_key)
        limits = card.split("## 8. Known limitations", 1)[1].split("## 9.", 1)[0]
        for text in ("A known issue from the source.", "Stale at this release: source outage", "`Unknown` (12 rows)",
                     "to be blanked by 2.0.0", "Always empty in this release: `empty_field`",
                     "`code_field`: 75.0% of values match the ATC pattern", "`VO4D`"):
            self.assertIn(text, limits)
        self.assertNotIn("`other`", limits)
        other = self.card(self.with_card).split("## 8. Known limitations", 1)[1].split("## 9.", 1)[0]
        self.assertNotIn("A known issue from the source.", other)

    def test_release_card(self):
        readme = (self.dist / "README.md").read_text(encoding="utf-8")
        meta = read_front_matter(readme)
        self.assertEqual(meta["configs"], [{"config_name": k, "data_files": f"{k}/{k}.csv"} for k in self.entries])
        self.assertEqual(meta["license"], "other")
        self.assertEqual(meta["size_categories"], [size_category(sum(d["records"] for d in self.entries.values()))])
        # what README.md held before phase F is still there
        for text in ("`datapackage.json`", "`<dataset>/schema.json`", "`g2.json`", "`catalog.json`",
                     "`DATA_DICTIONARY.md`", self.catalog["version"], f"Release: {self.catalog['release']}",
                     LICENCE_SUMMARY, '"Airmid Éireann, Priya Life Science". Nothing here is medical advice.',
                     f"Priya Life Science ({self.catalog['release'][:4]}). Airmid Éireann: Ireland's Open Pharma Data "
                     f"Project. https://priyalifescience.com/opendata/airmid/v1/catalog.json",
                     "https://doi.org/10.5281/zenodo.23336432", STANDARD_DOC_URL):
            self.assertIn(text, readme)
        for d in self.entries.values():
            for note in d["licence_notes"]:
                self.assertIn(note, readme)
            self.assertIn(f"[README]({d['key']}/README.md)", readme)
        self.assertIn(f"Stale at this release: `{self.quality_key}`", readme)
        self.assertEqual(meta["language"], docs_out.card_languages(self.entries))
        self.assertEqual(meta["language"][0], "en")
        self.assertIn("fr", meta["language"])
        self.assertIn("- `CHANGELOG.md`: record counts compared with the previous release, then the schema changes "
                      "(gate G7)", readme)
        self.assertNotIn("links/medicine_links.csv", readme)  # the fixture release has no links/ folder

    def test_publisher_names(self):
        self.assertEqual(docs_out.publisher_names([
            "Centers for Medicare & Medicaid Services", "U.S. Centers for Medicare & Medicaid Services (CMS)",
            "European Commission", "European Commission / Publications Office of the European Union, CORDIS",
            "U.S. Food and Drug Administration (openFDA)"]),
            ["European Commission", "Publications Office of the European Union",
             "U.S. Centers for Medicare & Medicaid Services", "U.S. Food and Drug Administration"])

    def test_links_listed_when_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            dist = Path(tmp)
            d = dict(self.entries[self.with_card])
            (dist / d["key"]).mkdir()
            (dist / d["key"] / "schema.json").write_bytes((self.dist / d["key"] / "schema.json").read_bytes())
            (dist / "links").mkdir()
            (dist / "links" / "medicine_links.csv").write_text("substance\n", encoding="utf-8")
            write_docs(dist, dict(self.catalog, datasets=[d]))
            readme = (dist / "README.md").read_text(encoding="utf-8")
        for name, _ in docs_out.LINK_FILES:
            self.assertIn(f"- `{name}`:", readme)

    def test_data_dictionary_md(self):
        dd = (self.dist / "DATA_DICTIONARY.md").read_text(encoding="utf-8")
        self.assertTrue(dd.startswith("# Airmid Éireann: data dictionary"))
        for key, d in self.entries.items():
            self.assertIn(f"## `{key}`: {d['title']}", dd)
            self.assertIn(f"Attribution: {d['attribution']}", dd)
            for note in d["licence_notes"]:
                self.assertIn(f"Licence note: {note}", dd)
        self.assertIn("| Field | Type | Unit | Vocabulary | Missing values | Description |", dd)

    def test_llms_txt(self):
        text = (self.dist / "llms.txt").read_text(encoding="utf-8")
        lines = text.split("\n")
        self.assertTrue(lines[0].startswith("# "))
        self.assertTrue(any(line.startswith("> ") for line in lines[:4]))
        for name in ("catalog.json", "datapackage.json", "croissant.json", "quality.json", "data_dictionary.csv"):
            self.assertIn(f"({PERSISTENT_BASE}{name})", text)
        for key, d in self.entries.items():
            line = next(x for x in lines if x.startswith(f"- [{key}]("))
            self.assertIn(d["licence_id"], line)
            self.assertIn(f"{key}/README.md", line)
        licences = text.split("## Licences", 1)[1].split("## Datasets", 1)[0]
        ids = {t for d in self.entries.values() for t in re.split(r" (?:AND|OR) ", d["licence_id"])}
        self.assertEqual({x[3:].split(":", 1)[0].split("]", 1)[0] for x in licences.split("\n") if x.startswith("- [")},
                         ids)
        self.assertIn("[CC-BY-4.0: Creative Commons Attribution 4.0 International](https://spdx.org/licenses/"
                      "CC-BY-4.0.html)", licences)

    def test_rewrite_is_identical(self):
        files = self.result["files"]
        before = {f: (self.dist / f).read_bytes() for f in files}
        write_docs(self.dist, self.catalog, self.quality)
        self.assertEqual({f: (self.dist / f).read_bytes() for f in files}, before)

    def test_command_line_and_line_ends(self):
        with tempfile.TemporaryDirectory() as tmp:
            dist = Path(tmp) / "v1"
            shutil.copytree(self.dist, dist)
            self.assertEqual(docs_out.main(["--dist", str(dist)]), 0)  # no quality.json in this folder
            for f in self.result["files"]:
                raw = (dist / f).read_bytes()
                if not f.endswith(".csv"):
                    self.assertNotIn(b"\r\n", raw, f)
                if f.startswith(self.quality_key + "/") or f == "README.md":
                    continue  # these list the quality findings given to write_docs in setUpClass
                self.assertEqual(raw, (self.dist / f).read_bytes(), f)

    def test_version_doi_is_cited_when_given(self):
        with tempfile.TemporaryDirectory() as tmp:
            dist = Path(tmp)
            d = dict(self.entries[self.with_card])
            (dist / d["key"]).mkdir()
            (dist / d["key"] / "schema.json").write_bytes((self.dist / d["key"] / "schema.json").read_bytes())
            cat = dict(self.catalog, datasets=[d])
            write_docs(dist, cat, version_doi="10.5281/zenodo.99999999")
            card = (dist / d["key"] / "README.md").read_text(encoding="utf-8")
            self.assertIn("https://doi.org/10.5281/zenodo.99999999", card.split("## 11. Cite", 1)[1])
            self.assertIn("this version", (dist / "README.md").read_text(encoding="utf-8"))

    # ------------------------------------------------------------------------------------------ tools

    def test_data_archive(self):
        archive = _module(TOOLS / "data_archive.py", "data_archive")
        with tempfile.TemporaryDirectory() as tmp:
            zpath, mpath, manifest = archive.build_archive(self.dist, Path(tmp), self.sources)
            with zipfile.ZipFile(zpath) as z:
                names = set(z.namelist())
                sums = dict(reversed(line.split("  ", 1)) for line in z.read("SHA256SUMS.txt").decode().splitlines())
            for key in self.entries:
                for name in (f"{key}.csv", "datapackage.json", "schema.json", "README.md", "dictionary.csv"):
                    self.assertIn(f"{key}/{name}", names)
                self.assertNotIn(f"{key}/{key}.json", names)
            for name in ("catalog.json", "datapackage.json", "README.md", "llms.txt", "data_dictionary.csv",
                         "DATA_DICTIONARY.md", "g2.json"):
                self.assertIn(name, names)
            self.assertEqual(set(sums), names - {"SHA256SUMS.txt"})
            # ADS-1 section 4.5: the archive's Croissant files are frozen (no live file is copied): checksums, and
            # contentUrl pointing at the CSV inside the archive
            with zipfile.ZipFile(zpath) as z:
                for key, d in self.entries.items():
                    raw = z.read(f"{key}/croissant.json")
                    self.assertEqual(sums[f"{key}/croissant.json"], hashlib.sha256(raw).hexdigest())
                    doc = json.loads(raw)
                    fo = doc["distribution"][0]
                    self.assertIs(doc["isLiveDataset"], False)
                    self.assertEqual((fo["contentUrl"], fo["sha256"]),
                                     (f"{key}.csv", next(f["sha256"] for f in d["files"] if f["format"] == "csv")))
                    self.assertEqual(fo["sha256"], sums[f"{key}/{key}.csv"])
                root = json.loads(z.read("croissant.json"))
                self.assertIs(root["isLiveDataset"], False)
                self.assertEqual({fo["contentUrl"] for fo in root["distribution"]},
                                 {f"{k}/{k}.csv" for k in self.entries})
            meta = json.loads(mpath.read_text(encoding="utf-8"))["metadata"]
        rel = {(r["identifier"], r["relation"]) for r in meta["related_identifiers"]}
        self.assertIn((REPO_URL, "isSupplementTo"), rel)
        self.assertIn((STANDARD_DOC_URL, "isDocumentedBy"), rel)
        self.assertIn(("10.5281/zenodo.23336432", "isSupplementedBy"), rel)
        self.assertTrue(meta["subjects"] and all(s["identifier"].startswith(THEME_URI) for s in meta["subjects"]))
        self.assertEqual(meta["subjects"][0]["term"], "Health")
        self.assertEqual(meta["dates"][0]["type"], "Collected")
        self.assertEqual(meta["version"], self.catalog["version"])

    def test_kaggle_metadata(self):
        kit = _module(TOOLS / "kaggle_kit.py", "kaggle_kit")
        cat, schemas, card = kit.load_release(self.dist)
        meta = kit.dataset_metadata(cat, schemas, card)
        self.assertTrue(6 <= len(meta["title"]) <= 50)
        self.assertTrue(20 <= len(meta["subtitle"]) <= 80)
        self.assertEqual(meta["licenses"], [{"name": "other"}])
        self.assertFalse(meta["description"].startswith("---"))
        self.assertIn(LICENCE_SUMMARY, meta["description"])
        by_path = {r["path"]: r for r in meta["resources"]}
        for key in self.entries:
            res = by_path[f"{key}/{key}.csv"]
            fields = self.schema(key)["fields"]
            self.assertEqual([f["name"] for f in res["schema"]["fields"]], [f["name"] for f in fields])
            self.assertTrue({f["type"] for f in res["schema"]["fields"]} <= KAGGLE_TYPES)
            for kf, f in zip(res["schema"]["fields"], fields):
                self.assertTrue(kf["description"].startswith(f.get("description", "")))
        with tempfile.TemporaryDirectory() as tmp:
            kit.main(["--out", tmp, "--dist", str(self.dist)])
            written = sorted(p.name for p in Path(tmp).iterdir())
            self.assertEqual(len(written), 5)
            json.loads((Path(tmp) / "kaggle_5_dataset-metadata.json").read_text(encoding="utf-8"))

    def test_zenodo_meta_writes_only_where_told(self):
        zm = _module(TOOLS / "zenodo_meta.py", "zenodo_meta")
        repo_file = TOOLS.parent / ".zenodo.json"
        before = repo_file.read_bytes()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "zenodo.json"
            zm.main(["--version", "9.9.9", "--catalog", str(self.dist / "catalog.json"), "--out", str(out)])
            z = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(repo_file.read_bytes(), before)
        self.assertEqual(z["version"], "9.9.9")
        rel = [(r["identifier"], r["relation"]) for r in z["related_identifiers"]]
        self.assertEqual(len(rel), len(set(rel)))
        self.assertIn((REPO_URL, "isSupplementTo"), rel)
        self.assertIn((STANDARD_DOC_URL, "isDocumentedBy"), rel)
        self.assertEqual(z["subjects"][0], {"term": "Health", "identifier": THEME_URI + "HEAL", "scheme": "url"})
        days = sorted(d["retrieved"][:10] for d in self.entries.values())
        self.assertEqual((z["dates"][0]["start"], z["dates"][0]["end"]), (days[0], days[-1]))
        self.assertIn(f"{len(self.entries)} datasets", z["description"])

    def test_medicine_links_schema_and_root_resource(self):
        lm = _module(TOOLS / "link_medicines.py", "link_medicines")
        with tempfile.TemporaryDirectory() as tmp:
            dist = Path(tmp)
            (dist / "links").mkdir()
            rows = [["estradiol", "G03CA03;G03CA04", "13", "ema_medicines;hpra_medicines", "ema_medicines=3;hpra_medicines=32"],
                    ["zinc", "", "2", "fda_approvals;hpra_medicines", "fda_approvals=1;hpra_medicines=2"]]
            with open(dist / "links" / "medicine_links.csv", "w", encoding="utf-8", newline="") as f:
                w = csv.writer(f)
                w.writerow([x["name"] for x in lm.LINKS_SCHEMA["fields"]])
                w.writerows(rows)
            header, got = _read_csv(dist / "links" / "medicine_links.csv")
            rep = validate_table(lm.LINKS_SCHEMA, header, got)
            self.assertTrue(rep["header_ok"])
            self.assertEqual((rep["errors"], rep["pk"]["unique"]), (0, True))
            self.assertFalse(lm.add_to_root_package(dist))  # no root package: nothing written
            (dist / "datapackage.json").write_text(json.dumps({"resources": [{"name": "x"}], "licenses": []}),
                                                   encoding="utf-8")
            self.assertTrue(lm.add_to_root_package(dist))
            self.assertTrue(lm.add_to_root_package(dist))  # replaced, not added twice
            pkg = json.loads((dist / "datapackage.json").read_text(encoding="utf-8"))
        names = [r["name"] for r in pkg["resources"]]
        self.assertEqual(names, ["x", "medicine-links"])
        res = pkg["resources"][-1]
        self.assertEqual((res["path"], res["schema"], res["type"]), ("links/medicine_links.csv", "links/schema.json", "table"))
        self.assertEqual(res["licenses"][0]["name"], "CC-BY-4.0")
        self.assertEqual([x["name"] for x in pkg["licenses"]], ["CC-BY-4.0"])
        self.assertTrue(re.fullmatch(r"sha256:[0-9a-f]{64}", res["hash"]))


if __name__ == "__main__":
    unittest.main()
