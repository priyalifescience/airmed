"""ADS-1 registry keys (spec sections 5.2, 9 and 10): every approved or pending source carries licence_id,
licence_nal, keywords, spatial, themes, first_released, cadence and rai; the 15 most-used datasets carry a card, and so does eurostat_pharma_products_cn8 (its code-list caveats need one).

Blocked sources are never collected or released and have no licence to identify, so they are not checked."""

import datetime as dt
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = ROOT / "sources" / "registry.json"

# The SPDX ids the registry uses; anything else must be a LicenseRef-airmid-* id listed in licence_refs. A source with
# several licences uses an SPDX "A AND B" expression (pharma_company_ids: Wikidata and GLEIF CC0, CRO CC BY 4.0).
SPDX_USED = ("CC-BY-4.0", "CC0-1.0", "ODbL-1.0", "OGL-UK-3.0", "OGL-Canada-2.0", "NLOD-2.0")
_ONE_ID = r"(?:" + "|".join(re.escape(s) for s in SPDX_USED) + r"|LicenseRef-airmid-[a-z0-9-]+)"
LICENCE_ID = re.compile(r"^" + _ONE_ID + r"(?: AND " + _ONE_ID + r")*$")
# EU Publications Office licence authority codes checked to exist (2026-12-06); "" where the table has none.
NAL = "http://publications.europa.eu/resource/authority/licence/"
NAL_CODES = {"CC_BY_4_0", "CC0", "ODC_BL", "OGL_3_0", "NLOD_2_0", "COM_REUSE", "CC_PDM_1_0"}
NAL_FOR_SPDX = {"CC-BY-4.0": "CC_BY_4_0", "CC0-1.0": "CC0", "ODbL-1.0": "ODC_BL", "OGL-UK-3.0": "OGL_3_0",
                "NLOD-2.0": "NLOD_2_0"}
EU_THEMES = {"AGRI", "ECON", "EDUC", "ENER", "ENVI", "GOVE", "HEAL", "INTR", "JUST", "REGI", "SOCI", "TECH", "TRAN"}
CARD_KEYS = {"motivation", "limitations", "uses_to_avoid", "personal_data"}
CARD_DATASETS = {"ctgov_ireland", "ctgov_europe", "hpra_medicines", "ema_medicines", "ema_shortages", "fda_approvals",
                 "fda_shortages", "fda_drug_recalls", "fda_device_recalls", "cso_pharma_exports",
                 "cso_gms_medicine_use", "eu_union_register_medicines", "ema_union_critical_medicines",
                 "pcrs_reimbursable_items", "ntpf_waiting_lists", "eurostat_pharma_products_cn8"}
FIRST_RELEASE = dt.date(2026, 10, 13)   # Airmid's first public data release
LATEST_ALLOWED = dt.date(2026, 12, 18)  # 1.9.0, planned 18 Dec 2026: first release of eurostat_pharma_products_cn8
CADENCE = re.compile(r"^P\d+[DWM]$")


class TestRegistryAds1(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = REGISTRY.read_text(encoding="utf-8")
        cls.registry = json.loads(cls.text)
        cls.sources = {k: v for k, v in cls.registry["sources"].items()
                       if v.get("status") in ("approved", "pending")}

    def test_sources_present(self):
        self.assertGreaterEqual(len(self.sources), 96)

    def test_file_format_unchanged(self):
        self.assertEqual(self.text, json.dumps(self.registry, ensure_ascii=False, indent=1) + "\n")

    def test_licence_id(self):
        for key, src in self.sources.items():
            with self.subTest(key=key):
                self.assertRegex(src.get("licence_id", ""), LICENCE_ID)

    def test_licence_expression(self):
        self.assertEqual(self.sources["pharma_company_ids"]["licence_id"], "CC0-1.0 AND CC-BY-4.0")
        from airmed.schema import licence_id_problem
        refs = self.registry.get("licence_refs", {})
        for key, src in self.sources.items():
            with self.subTest(key=key):
                self.assertIsNone(licence_id_problem(src["licence_id"], refs))

    def test_licence_refs(self):
        refs = self.registry.get("licence_refs", {})
        used = {t for s in self.sources.values() for t in s["licence_id"].split(" AND ") if t.startswith("LicenseRef-")}
        self.assertEqual(used, set(refs), "every LicenseRef id needs a licence_refs entry, and no entry is unused")
        for ref, entry in refs.items():
            with self.subTest(ref=ref):
                self.assertRegex(ref, r"^LicenseRef-airmid-[a-z0-9-]+$")
                self.assertTrue(entry.get("title", "").strip())
                self.assertRegex(entry.get("path", ""), r"^https://\S+$")
        self.assertEqual(refs["LicenseRef-airmid-us-public-domain"]["path"],
                         "https://creativecommons.org/publicdomain/mark/1.0/")

    def test_licence_nal(self):
        for key, src in self.sources.items():
            with self.subTest(key=key):
                nal = src.get("licence_nal")
                self.assertIsInstance(nal, str)
                if nal:
                    self.assertTrue(nal.startswith(NAL), nal)
                    self.assertIn(nal[len(NAL):], NAL_CODES)
                expected = NAL_FOR_SPDX.get(src["licence_id"])
                if expected:
                    self.assertEqual(nal, NAL + expected)

    def test_keywords(self):
        for key, src in self.sources.items():
            with self.subTest(key=key):
                kws = src.get("keywords")
                self.assertIsInstance(kws, list)
                self.assertTrue(4 <= len(kws) <= 8, kws)
                self.assertEqual(len(kws), len(set(kws)))
                for kw in kws:
                    self.assertTrue(kw.strip())
                    self.assertEqual(kw, kw.lower())

    def test_spatial(self):
        documented = set(self.registry.get("spatial_values", {})) - {"_about"}
        self.assertEqual(documented, {"EU", "WORLD"})
        for key, src in self.sources.items():
            with self.subTest(key=key):
                spatial = src.get("spatial")
                self.assertIsInstance(spatial, list)
                self.assertTrue(spatial)
                for code in spatial:
                    self.assertTrue(re.fullmatch(r"[A-Z]{2}", code) or code in documented, code)

    def test_themes(self):
        for key, src in self.sources.items():
            with self.subTest(key=key):
                themes = src.get("themes")
                self.assertTrue(themes)
                self.assertLessEqual(set(themes), EU_THEMES)

    def test_cadence(self):
        for key, src in self.sources.items():
            with self.subTest(key=key):
                self.assertRegex(src.get("cadence", ""), CADENCE)

    def test_first_released(self):
        self.assertTrue(self.registry.get("first_released_method", "").strip())
        for key, src in self.sources.items():
            with self.subTest(key=key):
                value = src.get("first_released")
                self.assertIsInstance(value, str)
                if src["status"] == "pending" and value == "":
                    continue   # never released while held
                self.assertRegex(value, r"^\d{4}-\d{2}-\d{2}$")
                day = dt.date.fromisoformat(value)
                self.assertGreaterEqual(day, FIRST_RELEASE)
                self.assertLessEqual(day, LATEST_ALLOWED)

    def test_cards(self):
        with_card = {k for k, s in self.sources.items() if "card" in s}
        self.assertEqual(with_card, CARD_DATASETS)
        for key in with_card:
            with self.subTest(key=key):
                card = self.sources[key]["card"]
                self.assertEqual(set(card), CARD_KEYS)
                for text in card.values():
                    self.assertIsInstance(text, str)
                    self.assertTrue(text.strip())

    def test_rai(self):
        for key, src in self.sources.items():
            with self.subTest(key=key):
                rai = src.get("rai")
                self.assertEqual(set(rai), {"collection_type", "timeframe"})
                self.assertTrue(rai["collection_type"].startswith("Secondary data: "))
                self.assertTrue(rai["timeframe"].strip())

    def test_no_text_pinned_to_one_release(self):
        """rai and card text ship in every weekly release, so they state the scope only; observed ranges and counts
        are computed from the data at build time (ADS-1 section 0: nothing is written by hand twice)."""
        pinned = re.compile(r"as collected for release|\b1\.8\.1\b|held copy collected|\b\d[\d,]* (?:of \d[\d,]* )?"
                            r"entries\b")
        for key, src in self.sources.items():
            with self.subTest(key=key):
                texts = [src["rai"]["timeframe"]] + list((src.get("card") or {}).values())
                for text in texts:
                    self.assertNotRegex(text, pinned)

    def test_wording_rules(self):
        self.assertNotIn("Medically reviewed by", self.text)
        self.assertNotIn("Priya Life Sciences", self.text)


if __name__ == "__main__":
    unittest.main()
