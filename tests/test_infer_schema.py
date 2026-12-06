"""tools/infer_schema.py (ADS-1 phase A proposals): fresh inference rules and safe re-runs over reviewed files.
Offline, on a tiny synthetic out/ folder."""

import contextlib
import csv
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "infer_schema.py"


def load_tool():
    spec = importlib.util.spec_from_file_location("infer_schema", TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


FIELDS = ["case_id", "flag", "tags", "items", "label"]
RECORDS = [
    {"case_id": "A1", "flag": True, "tags": ["x", "y"], "items": ["1.01", "2.01"], "label": "one"},
    {"case_id": "A2", "flag": False, "tags": ["z"], "items": ["8.01"], "label": "two"},
    {"case_id": "A3", "flag": True, "tags": ["x"], "items": ["1.01"], "label": "two"},
]


def write_out(out: Path, key: str = "demo_set"):
    d = out / key
    d.mkdir(parents=True)
    (d / f"{key}.json").write_text(json.dumps({"records": RECORDS}), encoding="utf-8")
    with open(d / f"{key}.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(FIELDS)
        for r in RECORDS:
            w.writerow(["; ".join(r[k]) if isinstance(r[k], list) else r[k] for k in FIELDS])


class TestInferSchema(unittest.TestCase):
    def setUp(self):
        self.tool = load_tool()
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name) / "out"
        write_out(self.out)

    def tearDown(self):
        self.tmp.cleanup()

    def fields(self, schema):
        return {f["name"]: f for f in schema["fields"]}

    def test_fresh_booleans_carry_the_csv_words_and_lists_can_be_required(self):
        s = self.tool.infer("demo_set", self.out, {})
        f = self.fields(s)
        self.assertEqual(f["flag"]["type"], "boolean")
        self.assertEqual((f["flag"]["trueValues"], f["flag"]["falseValues"]), (["True"], ["False"]))
        self.assertTrue(f["flag"]["constraints"]["required"])
        self.assertEqual(f["tags"]["type"], "list")
        self.assertTrue(f["tags"]["constraints"]["required"])
        # list items that are text in JSON but look like numbers are flagged for a human look
        self.assertTrue(any(n.startswith("list items:") for n in s["x_review"]["items"]))
        self.assertEqual(s["primaryKey"], ["case_id"])

    def test_rerun_keeps_a_reviewed_file_byte_for_byte(self):
        s = self.tool.infer("demo_set", self.out, {})
        for f in s["fields"]:
            f["x_reviewed"] = True
        # root keys in the order of the reviewed files in sources/schemas
        s = {"$schema": s["$schema"], "fields": s["fields"], "missingValues": s["missingValues"],
             "x_primary_key": "airmid_row_id",  # a reviewer's choice that inference would not make
             "x_natural_key": ["case_id", "label"], "x_inference": s["x_inference"],
             "x_decisions": ["case_id: kept as airmid_row_id on purpose (test)"]}
        schemas = Path(self.tmp.name) / "schemas"
        schemas.mkdir()
        target = schemas / "demo_set.json"
        text = json.dumps(s, ensure_ascii=False, indent=1) + "\n"
        target.write_bytes(text.encode("utf-8"))
        with contextlib.redirect_stdout(io.StringIO()):
            self.tool.main(["infer_schema.py", str(self.out), str(schemas), "demo_set"])
        self.assertEqual(target.read_bytes(), text.encode("utf-8"))  # same keys, decisions, LF line endings

    def test_rerun_reinfers_a_key_whose_field_is_gone(self):
        prev = self.tool.infer("demo_set", self.out, {})
        for f in prev["fields"]:
            f["x_reviewed"] = True
        prev.pop("x_review", None)
        prev["primaryKey"] = ["old_id"]
        prev["x_decisions"] = ["old_id: the key (test)"]
        s = self.tool.infer("demo_set", self.out, {}, prev)
        self.assertEqual(s["primaryKey"], ["case_id"])
        self.assertIn("_primary_key", s["x_review"])
        self.assertEqual(s["x_decisions"], prev["x_decisions"])


if __name__ == "__main__":
    unittest.main()
