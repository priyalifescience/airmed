"""Propose a Table Schema v2 (ADS-1) for every dataset from the collected data (phase A of ADS-1).

Usage: python tools/infer_schema.py <out folder> <schemas folder> [key ...]

Reads <out>/<key>/<key>.json (the authoritative copy: lists are real lists, numbers are numbers) and writes
<schemas>/<key>.json. Rules (docs/standard/ADS-1.md, section 3):
- a field gets a non-string type only when 100% of its non-empty values parse as that type;
- codes and identifiers are always strings, even when every value is digits (decided by the field name);
- lists become `list` (delimiter "; ") only when no item contains ";";
- a pattern from the identifier table is added only when 100% of values match it;
- the primary key is the first single field, or pair of fields, that is non-empty and unique in every row; when there
  is none, the schema asks for the content-derived `airmid_row_id`.
Every proposal that needs a human look is listed under `x_review`. Re-running keeps hand edits: fields whose schema
entry carries `"x_reviewed": true` are left exactly as they are, and a reviewed dataset (one with `x_decisions`)
keeps its primaryKey / x_primary_key / x_natural_key and decisions unless a key field has gone from the data.
"""

import csv
import datetime as dt
import itertools
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = ROOT / "sources" / "registry.json"

INT_RE = re.compile(r"^-?(0|[1-9]\d*)$")
NUM_RE = re.compile(r"^-?(0|[1-9]\d*)(\.\d+)?([eE][-+]?\d+)?$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})$")
YEAR_RE = re.compile(r"^(1[89]|20)\d{2}$")
YEARMONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
# Patterns written into schemas carry no ^/$ (XML Schema style, ADS-1); they are applied with re.fullmatch.
PARTIAL_DATE_RE = r"\d{4}(-\d{2}(-\d{2})?)?"
URL_RE = re.compile(r"^https?://\S+$")

# Field names that hold codes or identifiers: always string, never integer (leading zeros, check digits, schemes).
CODE_NAME = re.compile(r"(^|_)(id|ids|code|codes|number|numbers|no|ndc|nct|din|fei|cro|cip13|cis|aic|zip|postcode|"
                       r"lei|qid|ror|doi|isbn|issn|unii|atc|nace|nuts|cpv|hs|cn|sitc|eic|ref|reference|key|"
                       r"licence|license|registration|application|procedure|recall|event|product_ndc|"
                       r"package_ndc|labeler|nhs|bnf|pzn|vat|duns|cas)($|_)", re.I)

# Identifier patterns (ADS-1 section 5.1). Added only when every value matches.
PATTERNS = [
    (re.compile(r"(^|_)atc(_code)?s?$", re.I), r"[A-Z](\d{2}([A-Z]([A-Z](\d{2})?)?)?)?", "ATC"),
    (re.compile(r"(^|_)nct(_id)?s?$", re.I), r"NCT\d{8}", "NCT ID"),
    (re.compile(r"(^|_)lei$", re.I), r"[A-Z0-9]{18}\d{2}", "GLEIF LEI"),
    (re.compile(r"(^|_)(wikidata_)?qid$", re.I), r"Q[1-9]\d*", "Wikidata QID"),
    (re.compile(r"(^|_)ror(_id)?$", re.I), r"0[a-z0-9]{6}\d{2}", "ROR"),
    (re.compile(r"(^|_)unii$", re.I), r"[A-Z0-9]{10}", "UNII"),
    (re.compile(r"(^|_)(country_)?iso2$|(^|_)country_code$", re.I), r"[A-Z]{2}", "ISO 3166-1 alpha-2"),
    (re.compile(r"(^|_)eu_(product_)?number$", re.I), r"EU/[1-2]/\d{2}/\d{3,4}(/\d{3,4})?", "EU product number"),
]


def _str(v):
    return "" if v is None else str(v)


def _all(values, test):
    return bool(values) and all(test(v) for v in values)


def _valid_date(s):
    try:
        dt.date.fromisoformat(s)
        return True
    except ValueError:
        return False


def infer_field(name: str, values: list, doc: str) -> tuple:
    """(field dict, review notes) for one column; `values` are the JSON values of every record (None included)."""
    field = {"name": name}
    if doc:
        field["description"] = doc
    review = []
    present = [v for v in values if v is not None and v != "" and v != []]
    n_empty = len(values) - len(present)

    if present and all(isinstance(v, list) for v in present):
        items = [i for v in present for i in v]
        if any(";" in _str(i) for i in items):
            field["type"] = "string"
            review.append("list with ';' inside an item: kept as string (JSON copy is authoritative)")
        else:
            field.update(type="list", delimiter="; ")
            sub, sub_review = infer_field(name + "[]", items, "")
            field["itemType"] = sub["type"] if sub["type"] in ("string", "integer", "number", "date", "boolean") else "string"
            review.extend(f"list items: {r}" for r in sub_review)  # e.g. 8-K item numbers "1.01" are codes
        return _required(field, values, n_empty), review

    if present and all(isinstance(v, bool) for v in present):
        # the CSV writer turns JSON true/false into True/False (output._cell keeps the value, csv writes str())
        field.update(type="boolean", trueValues=["True"], falseValues=["False"])
        return _required(field, values, n_empty), review

    strs = [_str(v) for v in present]
    is_code = bool(CODE_NAME.search(name))

    if present and all(isinstance(v, int) and not isinstance(v, bool) for v in present):
        field["type"] = "string" if is_code else "integer"
        if is_code:
            review.append("JSON integers but the name says code/identifier: string")
    elif present and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in present):
        field["type"] = "number"
    elif _all(strs, lambda s: DATETIME_RE.match(s)):
        field.update(type="datetime")
    elif _all(strs, lambda s: DATE_RE.match(s) and _valid_date(s)):
        field.update(type="date")
    elif _all(strs, lambda s: YEARMONTH_RE.match(s)):
        field.update(type="yearmonth")
    elif _all(strs, lambda s: YEAR_RE.match(s)) and re.search(r"year|period", name, re.I):
        field.update(type="year")
    elif _all(strs, lambda s: re.fullmatch(PARTIAL_DATE_RE, s)) and re.search(r"date|_at$|period", name, re.I):
        field.update(type="string", constraints={"pattern": PARTIAL_DATE_RE})
        review.append("partial dates (YYYY / YYYY-MM / YYYY-MM-DD) in one column: string + pattern")
    elif _all(strs, lambda s: INT_RE.match(s)) and not is_code:
        field["type"] = "integer"
        review.append("integers stored as text in JSON: check it is a quantity, not a code")
    elif _all(strs, lambda s: NUM_RE.match(s)) and not is_code:
        field["type"] = "number"
        review.append("numbers stored as text in JSON: check it is a quantity, not a code")
    else:
        field["type"] = "string"
        if strs and _all(strs, lambda s: URL_RE.match(s)):
            field["format"] = "uri"
        # near-misses worth a human look
        for label, rx in (("date", DATE_RE), ("number", NUM_RE)):
            ok = sum(1 for s in strs if rx.match(s))
            if strs and 0.9 <= ok / len(strs) < 1 and not is_code:
                bad = [s for s in strs if not rx.match(s)][:5]
                review.append(f"{ok}/{len(strs)} values parse as {label}; failing examples {bad}")

    if field["type"] == "string" and strs:
        for name_rx, pattern, vocab in PATTERNS:
            if name_rx.search(name):
                rx = re.compile(pattern)
                bad = [s for s in strs if not rx.fullmatch(s)]
                if not bad:
                    field.setdefault("constraints", {})["pattern"] = pattern
                    field["x_vocabulary"] = vocab
                else:
                    field["x_vocabulary"] = vocab
                    review.append(f"{vocab}: {len(bad)} of {len(strs)} values do not match the pattern, "
                                  f"e.g. {sorted(set(bad))[:5]}; no pattern set")
                break

    return _required(field, values, n_empty), review


def _required(field: dict, values: list, n_empty: int) -> dict:
    """Mark a field required when it is never empty today."""
    if n_empty == 0 and values:
        field.setdefault("constraints", {})["required"] = True
    return field


def primary_key(names: list, records: list, dimension_types: dict = None) -> list:
    """First single field, then pair, then all dimension fields together, whose values are non-empty and unique in
    every row; [] when none."""
    dimension_types = dimension_types or {}
    def key_ok(cols):
        seen = set()
        for r in records:
            k = tuple(json.dumps(r.get(c), sort_keys=True) for c in cols)
            if any(r.get(c) in (None, "", []) for c in cols) or k in seen:
                return False
            seen.add(k)
        return True

    ranked = sorted(names, key=lambda n: (0 if CODE_NAME.search(n) else 1, names.index(n)))
    for n in ranked:
        if key_ok([n]):
            return [n]
    for a, b in itertools.combinations(ranked[:12], 2):
        if key_ok([a, b]):
            return [a, b]
    # statistical tables: every dimension column together (all columns except measures and free text)
    dims = [n for n in names if dimension_types.get(n) in ("string", "year", "yearmonth", "date") and not MEASURE.search(n)]
    full = [n for n in dims if all(r.get(n) not in (None, "", []) for r in records)]
    codes = [n for n in full if re.search(r"(_code|^code|year|month|period|^table$|^dataset$|_id$)", n)]
    for cand in (codes, full):
        if 2 <= len(cand) <= 12 and key_ok(cand):
            return cand
    return []


MEASURE = re.compile(r"(^|_)(value|values|amount|cost|costs|price|prices|quantity|count|total|pct|percent|rate|description|title|label|note|notes|flag|flags|status|obs)(_|$)|^number_of_", re.I)


def natural_key(names: list, records: list, types: dict) -> list:
    """All dimension fields together (empty values allowed) when they identify every row; [] otherwise."""
    dims = [n for n in names if types.get(n) in ("string", "year", "yearmonth", "date") and not MEASURE.search(n)]
    if not dims or len(dims) > 16:
        return []
    seen = set()
    for r in records:
        k = tuple(json.dumps(r.get(n), sort_keys=True) for n in dims)
        if k in seen:
            return []
        seen.add(k)
    return dims


def infer(key: str, out_dir: Path, registry: dict, previous: dict = None) -> dict:
    data = json.loads((out_dir / key / f"{key}.json").read_text(encoding="utf-8"))
    records = data["records"]
    reg = registry.get(key, {})
    docs = reg.get("field_docs") or {}
    names = list(reg.get("fields_kept") or (records[0].keys() if records else []))
    # the CSV header is the contract: take the order from the CSV when it exists
    csv_path = out_dir / key / f"{key}.csv"
    if csv_path.exists():
        with open(csv_path, encoding="utf-8", newline="") as f:
            names = next(csv.reader(f))
    prev_fields = {f["name"]: f for f in (previous or {}).get("fields", []) if f.get("x_reviewed")}
    fields, review = [], {}
    for n in names:
        if n in prev_fields:
            fields.append(prev_fields[n])
            continue
        f, notes = infer_field(n, [r.get(n) for r in records], docs.get(n, ""))
        if not docs.get(n):
            notes.append("no description in the registry field_docs")
        fields.append(f)
        if notes:
            review[n] = notes
    schema = {
        "$schema": "https://datapackage.org/profiles/2.0/tableschema.json",
        "fields": fields,
        "missingValues": [""],
    }
    prev = previous or {}
    # A reviewed dataset (it carries x_decisions, or the older x_reviewed_primary_key flag) keeps its hand-chosen key
    # and decisions; the key is re-inferred only when one of its fields has gone from the data.
    reviewed_root = "x_decisions" in prev or bool(prev.get("x_reviewed_primary_key"))
    key_fields = list(prev.get("primaryKey") or []) + list(prev.get("x_natural_key") or [])
    if reviewed_root and (prev.get("primaryKey") or prev.get("x_primary_key")) and set(key_fields) <= set(names):
        for k in ("primaryKey", "x_primary_key", "x_natural_key", "x_reviewed_primary_key"):
            if k in prev:
                schema[k] = prev[k]
    else:
        if reviewed_root:
            review["_primary_key"] = ["the reviewed key names a field that is no longer in the data: key re-inferred"]
        pk = primary_key(names, records, {f["name"]: f["type"] for f in fields})
        if pk:
            schema["primaryKey"] = pk
        else:
            schema["x_primary_key"] = "airmid_row_id"
            natural = natural_key(names, records, {f["name"]: f["type"] for f in fields})
            if natural:
                # unique, but some of these fields are empty in some rows (not applicable), which a primaryKey forbids
                schema["x_natural_key"] = natural
                review.setdefault("_primary_key", []).append(
                    f"airmid_row_id; rows are unique on {natural} (some empty where not applicable)")
            else:
                review.setdefault("_primary_key", []).append(
                    "no natural key: content-derived airmid_row_id (ADS-1 section 4.3)")
    if reviewed_root and not review and "x_inference" in prev:
        schema["x_inference"] = prev["x_inference"]  # nothing new was inferred: a re-run leaves the file as it was
    else:
        schema["x_inference"] = {"records": len(records), "inferred_on": dt.date.today().isoformat()}
    if "x_decisions" in prev:
        schema["x_decisions"] = prev["x_decisions"]
    if review:
        schema["x_review"] = review
    return schema


def main(argv):
    out_dir, schema_dir = Path(argv[1]), Path(argv[2])
    schema_dir.mkdir(parents=True, exist_ok=True)
    registry = json.loads(REGISTRY.read_text(encoding="utf-8"))["sources"]
    keys = argv[3:] or sorted(p.name for p in out_dir.iterdir() if (p / f"{p.name}.json").exists())
    for key in keys:
        target = schema_dir / f"{key}.json"
        previous = json.loads(target.read_text(encoding="utf-8")) if target.exists() else None
        try:
            s = infer(key, out_dir, registry, previous)
        except Exception as e:  # one bad dataset must not stop the rest
            print(f"FAIL {key}: {e}")
            continue
        with open(target, "w", encoding="utf-8", newline="\n") as fh:  # LF on Windows too (repo files are LF)
            fh.write(json.dumps(s, ensure_ascii=False, indent=1) + "\n")
        types = {}
        for f in s["fields"]:
            types[f["type"]] = types.get(f["type"], 0) + 1
        print(f"ok   {key}: {len(s['fields'])} fields {types} pk={s.get('primaryKey') or 'airmid_row_id'} "
              f"review={len(s.get('x_review', {}))}")


if __name__ == "__main__":
    main(sys.argv)
