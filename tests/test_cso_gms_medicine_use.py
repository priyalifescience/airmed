"""Offline test for the CSO GMS medicine-use parser (fixture: the real PxStat JSON-stat cubes GMSA01-GMSA04, sliced
to 2022-2023, all sexes / female, Ireland / HSE Midwest HR, a few age groups, ATC groups A10B and B01A, ATC1 groups
A and C, and 1+, 1 and 20+ distinct substances)."""

import json
import unittest
from pathlib import Path

from airmed.collectors import cso_gms_medicine_use as m
from airmed.privacy import check_fields

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = Path(__file__).parent / "fixtures" / "cso_gms_medicine_use.json"
MIDWEST = "c7359538-84af-455a-aa37-f9c43f8850cf"


class TestCsoGmsMedicineUse(unittest.TestCase):
    def setUp(self):
        self.raw = FIXTURE.read_bytes()
        self.rows = m.parse(self.raw, min_rows={})

    def pick(self, table, year, **codes):
        return [r for r in self.rows if r["table"] == table and r["year"] == year
                and all(r[k] == v for k, v in codes.items())]

    def test_shape(self):
        check_fields(m.FIELDS)
        self.assertEqual(len(self.rows), 232)
        for r in self.rows:
            self.assertEqual(list(r), m.FIELDS)
        self.assertEqual(list(dict.fromkeys(r["table"] for r in self.rows)), m.TABLES)

    def test_gms_population(self):
        rows = self.pick("GMSA01", "2022", sex_code="-", health_region_code="IE", age_group_code="-")
        got = {r["statistic_code"]: (r["value"], r["unit"]) for r in rows}
        self.assertEqual(got["GMSA01C01"], (5149140.0, "Number"))
        self.assertEqual(got["GMSA01C02"], (1354190.0, "Number"))
        self.assertEqual(got["GMSA01C03"], (26.3, "%"))

    def test_atc3_use(self):
        (a10b,) = self.pick("GMSA02", "2023", statistic_code="GMSA02C01", sex_code="-", health_region_code="IE",
                            age_group_code="-", atc_code="A10B")
        self.assertEqual(a10b["value"], 86510.0)
        self.assertIn("(A10B)", a10b["atc"])

    def test_co_prescribing_ireland_only(self):
        (both,) = self.pick("GMSA04", "2023", statistic_code="GMSA04C01", sex_code="-", age_group_code="-",
                            base_atc1_code="C", atc_code="B01A")
        self.assertEqual(both["value"], 259010.0)
        self.assertEqual({r["health_region_code"] for r in self.rows if r["table"] == "GMSA04"}, {"IE"})

    def test_region_never_crossed_with_sex_or_age(self):
        for r in self.rows:
            if r["table"] in ("GMSA02", "GMSA03") and r["health_region_code"] != "IE":
                self.assertEqual((r["sex_code"], r["age_group_code"]), ("-", "-"), r)
        self.assertTrue(self.pick("GMSA02", "2023", health_region_code=MIDWEST, sex_code="-", age_group_code="-"))
        self.assertTrue(self.pick("GMSA02", "2023", health_region_code="IE", sex_code="2", age_group_code="5641"))

    def test_polypharmacy_breakdown(self):
        self.assertEqual({r["distinct_substances_code"] for r in self.rows if r["table"] == "GMSA03"},
                         {"11", "10", "30"})

    def test_value_count_mismatch_refused(self):
        data = json.loads(self.raw)
        data["GMSA02"]["value"].append(1.0)
        with self.assertRaises(RuntimeError):
            m.parse(json.dumps(data).encode(), min_rows={})

    def test_missing_table_refused(self):
        data = json.loads(self.raw)
        del data["GMSA03"]
        with self.assertRaises(RuntimeError):
            m.parse(json.dumps(data).encode(), min_rows={})

    def test_short_reply_refused(self):
        with self.assertRaises(RuntimeError):
            m.parse(self.raw)   # the real floors are far above the fixture

    def test_unknown_breakdown_refused(self):
        data = json.loads(self.raw)
        cube = data["GMSA01"]
        cube["id"] = [d if d != "C02199V02655" else "C09999V09999" for d in cube["id"]]
        cube["dimension"]["C09999V09999"] = cube["dimension"].pop("C02199V02655")
        with self.assertRaises(RuntimeError):
            m.parse(json.dumps(data).encode(), min_rows={})
