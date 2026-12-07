"""ADS-1 table schemas (sources/schemas/<key>.json): load, publish, validate cells, row ids, LEI check, Croissant types.

Standard library only, like the rest of the runtime package (the external validators live in the gate environment).

    load_schema(key)            the schema file with field descriptions merged from the registry field_docs
    public_schema(key, extra)   the schema as published: internal review keys stripped, release-time columns appended
    string_schema(names)        all-string fallback for a dataset without a schema file (held sources, tests)
    validate_table(s, hdr, rows) cell types, formats, constraints, missing values, primary key, list-delimiter safety
    exact_duplicate_rows(h, rows) positions of the rows that repeat an earlier row exactly (dropped by the release)
    copies_disagree(h, rows, recs) the first row where the JSON copy's record differs from the CSV row (or None)
    temporal(s, hdr, rows)      earliest and latest value over the date, datetime, year and yearmonth fields (not
                                published: over every date column it mixes coverage with expiry dates and typos)
    validate_dataset(s, csv, js) validate_table on the CSV plus the list-item check on the JSON copy (the G2 form)
    json_list_problems(s, recs) list items that contain ";" (only the JSON copy shows an item that contains "; ")
    row_id(values_by_field)     the content-derived airmid_row_id (ADS-1 section 4.3)
    row_ids(s, hdr, rows)       airmid_row_id for every row of a table, honouring the schema's row-id keys
    lei_valid(s)                ISO 17442 LEI check digits (ISO 7064 mod 97-10)
    croissant_type(field)       Table Schema type -> Croissant dataType (ADS-1 section 3)
    schema_problems(...)        the schema part of the G1 gate (`python -m airmed check`)
    licence_id_problem(...)     the licence part of the G1 gate

Schema file conventions (fixed for ADS-1): a Table Schema v2 object with "$schema", "fields", root "missingValues" [""]
and either "primaryKey" (a list of fields that are non-empty and unique once exact duplicate rows are dropped) or
"x_primary_key": "airmid_row_id" (no natural key: the release appends the content-derived airmid_row_id column) with an
optional "x_natural_key". Two more root keys go only with "x_primary_key":
  "x_keep_exact_duplicates": "<why>"  identical rows are distinct records (e.g. the privacy guard blanked the only
      columns that told them apart), so the release must NOT drop them; the n-th copy (n >= 2) of a row gets an
      airmid_row_id computed with the occurrence number appended to the canonical row;
  "x_row_id_exclude": [fields]  file-level columns (the same value on every row from one source file, such as that
      file's update date) left out of the canonical row, so airmid_row_id stays the same while the row's own content
      is unchanged.
The types describe the CSV exactly as written today. The JSON copy holds the collector's values: lists are real lists
there, but some numbers and booleans are text and some missing values are "" rather than null. The schema covers the
CSV only (ADS-1 section 3: the CSV is the contract); the JSON copy is published untyped, with the same rows.

Patterns are written without ^ and $: Table Schema patterns follow XML Schema regular expressions, which always match
the whole value (this module uses re.fullmatch, frictionless-py anchors them itself). The published Table Schema 2.0
JSON profile (datapackage.org/profiles/2.0/tableschema.json, read 2026-12-06) has no "list" field type although the
v2 specification defines it, so a plain JSON-Schema check of a schema with a list field against its own "$schema"
fails; validate with frictionless-py (G3), which accepts list fields.

Placeholders (ADS-1 section 3: missing is an empty cell; legacy placeholders are declared as field missingValues with
x_airmid_placeholder_until; the gate refuses new ones): validate_table reports, per string or list field, the whole
cells that look like a placeholder for missing (PLACEHOLDER_WORDS, compared after strip() and lower()) and that the
field declares neither as a missing value nor in x_missing_meaning (a real code such as Namibia "NA"). The release
treats them like type errors: above G2_MAX_ERROR_RATIO of a dataset's rows it refuses, below it warns.
"""

import csv
import hashlib
import json
import re
from pathlib import Path

SCHEMA_DIR = Path(__file__).resolve().parent.parent / "sources" / "schemas"
TABLESCHEMA_PROFILE = "https://datapackage.org/profiles/2.0/tableschema.json"

TYPES = ("string", "integer", "number", "boolean", "date", "datetime", "year", "yearmonth", "list")
ITEM_TYPES = ("string", "integer", "number", "boolean", "date", "datetime")  # Table Schema v2 list itemType (no time)
LIST_DELIMITER = "; "  # output._cell joins JSON lists with this
CONSTRAINT_KEYS = ("required", "pattern", "minimum", "maximum")  # never "enum": sources add new values every week
MIN_MAX_TYPES = ("integer", "number", "year", "date", "yearmonth")
FORMATS = ("uri",)

# Review bookkeeping in the schema files; never published.
INTERNAL_KEYS = frozenset({"x_review", "x_inference", "x_reviewed", "x_decisions", "x_reviewed_primary_key"})

ROW_ID = "airmid_row_id"
ROW_ID_FIELD = {
    "name": ROW_ID,
    "type": "string",
    "description": ("Content-derived key added by Airmid Éireann: the first 16 hex characters of the SHA-256 of the "
                    "canonical row (the dataset's own fields sorted by name, values as written in the CSV, joined by "
                    "U+001F). Stable while the row is unchanged; not a running row number."),
    "constraints": {"required": True, "pattern": "[0-9a-f]{16}"},
}
_US = "\x1f"  # unit separator between values in the canonical row

# Root keys a schema file may carry (besides INTERNAL_KEYS); field keys likewise. Anything else is a typo to G1.
ROOT_KEYS = frozenset({"$schema", "fields", "missingValues", "primaryKey", "x_primary_key", "x_natural_key",
                       "x_keep_exact_duplicates", "x_row_id_exclude"})
FIELD_KEYS = frozenset({"name", "type", "format", "constraints", "description", "delimiter", "itemType", "trueValues",
                        "falseValues", "missingValues", "x_unit", "x_currency", "x_vocabulary", "x_entity",
                        "x_missing_meaning", "x_airmid_placeholder_until"})
ENTITY_VALUES = ("organisation",)
_NAME_RE = re.compile(r"[a-z][a-z0-9_]{0,62}")  # ADS-1 section 4.2
_CURRENCY_RE = re.compile(r"[A-Z]{3}")  # ISO 4217 alphabetic code
_SEMVER_RE = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")

# Croissant dataType per Table Schema type (ADS-1 section 3). Lists stay sc:Text (items joined with "; ").
CROISSANT_TYPES = {
    "string": "sc:Text", "integer": "sc:Integer", "number": "sc:Float", "boolean": "sc:Boolean", "date": "sc:Date",
    "datetime": "sc:DateTime", "year": "sc:Date", "yearmonth": "sc:Date", "list": "sc:Text",
}

# Lexical forms (CSV as written). [0-9] rather than \d: \d would accept other Unicode digits.
_INT_RE = re.compile(r"-?(?:0|[1-9][0-9]*)")  # no "+", no grouping, no ".0", no leading zeros (those are codes)
_NUM_RE = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][-+]?[0-9]+)?")
_NUM_SPECIAL = frozenset({"NaN", "INF", "-INF"})  # Table Schema number keywords
_DATE_RE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})")
# RFC 3339 date-time: seconds and an offset are required; "Z" or +hh:mm / -hh:mm; second 60 allowed (leap second).
_DATETIME_RE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})T(?:[01][0-9]|2[0-3]):[0-5][0-9]:(?:[0-5][0-9]|60)"
                          r"(?:\.[0-9]+)?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])")
_YEAR_RE = re.compile(r"[0-9]{4}")
_YEARMONTH_RE = re.compile(r"[0-9]{4}-(?:0[1-9]|1[0-2])")
_URI_RE = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:\S+")  # a scheme and no whitespace (absolute URI)
_TRUE = ("true", "True", "TRUE", "1")     # Table Schema defaults when a boolean field gives none
_FALSE = ("false", "False", "FALSE", "0")
_DAYS = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)

SPDX_ALLOWED = frozenset({  # SPDX ids for open data licences that Airmid sources use or may use (ADS-1 section 5.2)
    "CC-BY-4.0", "CC-BY-3.0", "CC-BY-SA-4.0", "CC0-1.0", "ODbL-1.0", "ODC-By-1.0", "PDDL-1.0",
    "OGL-UK-2.0", "OGL-UK-3.0", "OGL-Canada-2.0", "etalab-2.0", "NLOD-1.0", "NLOD-2.0",
})
# The full name of each allowed id, as the SPDX License List gives it (licenses.json, version 3.29.0 of 2026-09-16):
# the licence title in the Data Packages (ADS-1 section 2.1: each licence with name, path and title).
SPDX_TITLES = {
    "CC-BY-4.0": "Creative Commons Attribution 4.0 International",
    "CC-BY-3.0": "Creative Commons Attribution 3.0 Unported",
    "CC-BY-SA-4.0": "Creative Commons Attribution Share Alike 4.0 International",
    "CC0-1.0": "Creative Commons Zero v1.0 Universal",
    "ODbL-1.0": "Open Data Commons Open Database License v1.0",
    "ODC-By-1.0": "Open Data Commons Attribution License v1.0",
    "PDDL-1.0": "Open Data Commons Public Domain Dedication & License 1.0",
    "OGL-UK-2.0": "Open Government Licence v2.0",
    "OGL-UK-3.0": "Open Government Licence v3.0",
    "OGL-Canada-2.0": "Open Government Licence - Canada",
    "etalab-2.0": "Etalab Open License 2.0",
    "NLOD-1.0": "Norwegian Licence for Open Government Data (NLOD) 1.0",
    "NLOD-2.0": "Norwegian Licence for Open Government Data (NLOD) 2.0",
}

# Text that stands for a missing value (the null words of the 2026-11-09 Airmid quality audit), compared with a cell
# after strip() and lower(). A field declares the ones it keeps: as legacy missingValues or, for a real code that
# looks like one (ClinicalTrials.gov phase "NA", Eurostat partner "NA" = Namibia), in x_missing_meaning.
PLACEHOLDER_WORDS = frozenset({"nan", "none", "null", "n/a", "na", "-", "--", "?", "unknown", "not available", "nil",
                               "#n/a"})
_PLACEHOLDER_MAX_LEN = 24  # longer cells are not looked at (the longest word plus a few surrounding spaces fits)
LICENSE_REF_RE = re.compile(r"LicenseRef-airmid-[A-Za-z0-9][A-Za-z0-9.-]*")
_LEI_RE = re.compile(r"[A-Z0-9]{18}[0-9]{2}")


# ---------------------------------------------------------------------------------------------- loading, publishing

def _schema_path(key: str, schema_dir=None) -> Path:
    return Path(schema_dir if schema_dir is not None else SCHEMA_DIR) / f"{key}.json"


def read_schema_file(key: str, schema_dir=None) -> dict:
    """The schema file exactly as stored (FileNotFoundError when there is none)."""
    with open(_schema_path(key, schema_dir), encoding="utf-8") as f:
        return json.load(f)


def load_schema(key: str, schema_dir=None, sources: dict = None) -> dict:
    """sources/schemas/<key>.json with descriptions merged from the registry field_docs.

    field_docs wins; the schema's own "description" is the fallback for fields the registry does not describe.
    `sources` is the registry's sources mapping (read from sources/registry.json when not given)."""
    schema = read_schema_file(key, schema_dir)
    if sources is None:
        from .registry import load_registry
        sources = load_registry()
    docs = (sources.get(key) or {}).get("field_docs") or {}
    fields = []
    for field in schema.get("fields", []):
        text = docs.get(field.get("name"))
        if text:
            merged = {}
            for k, v in field.items():
                if k == "description":
                    continue
                merged[k] = v
                if k == "name":
                    merged["description"] = text
            field = merged
        fields.append(field)
    schema["fields"] = fields
    return schema


def _strip(obj: dict) -> dict:
    return {k: v for k, v in obj.items() if k not in INTERNAL_KEYS}


def public_schema(key: str, extra_fields=(), schema_dir=None, sources: dict = None, with_row_id: bool = True) -> dict:
    """The schema as published in schema.json and the data packages.

    Internal review keys are stripped; `extra_fields` (release-time columns such as <column>_org_group, as field
    dicts or bare names for string columns) are appended in order. When the dataset has no natural key
    ("x_primary_key": "airmid_row_id"), the primary key becomes ["airmid_row_id"] and that column is appended last
    unless `extra_fields` already places it.

    with_row_id=False describes a collected CSV (out/<key>/, written by output.write_dataset), which does not have
    the release-time airmid_row_id column yet: the column is not appended and a dataset without a natural key gets
    no primaryKey (its x_natural_key and the other x_ rules stay)."""
    s = load_schema(key, schema_dir, sources)
    fields = [_strip(f) for f in s.get("fields", [])]
    names = {f["name"] for f in fields}
    for extra in extra_fields:
        if isinstance(extra, dict):
            f = _strip(extra)
        else:
            f = row_id_field(s) if extra == ROW_ID else {"name": str(extra), "type": "string"}
        if f["name"] in names:
            raise ValueError(f"{key}: extra field {f['name']!r} is already in the schema")
        names.add(f["name"])
        fields.append(f)
    derived = s.get("x_primary_key") == ROW_ID
    if derived and with_row_id and ROW_ID not in names:
        fields.append(row_id_field(s))
    out = {}
    for k, v in s.items():
        if k in INTERNAL_KEYS:
            continue
        if k == "x_primary_key":
            if derived and with_row_id:
                out["primaryKey"] = [ROW_ID]
            continue
        out[k] = fields if k == "fields" else v
    return out


def string_schema(field_names) -> dict:
    """A Table Schema that types every column as string: the fallback for a dataset without a schema file (only a
    held source or a test can get here; approved_source refuses an approved source without one)."""
    return {"$schema": TABLESCHEMA_PROFILE, "fields": [{"name": n, "type": "string"} for n in field_names],
            "missingValues": [""]}


TEMPORAL_TYPES = ("date", "datetime", "year", "yearmonth")


def _span(ftype: str, v: str):
    """(first day, last day) as YYYY-MM-DD that a valid value of a date-like type covers."""
    if ftype == "year":
        return v + "-01-01", v + "-12-31"
    if ftype == "yearmonth":
        y, m = int(v[:4]), int(v[5:7])
        last = 29 if m == 2 and y % 4 == 0 and (y % 100 != 0 or y % 400 == 0) else _DAYS[m - 1]
        return v + "-01", f"{v}-{last:02d}"
    return v[:10], v[:10]  # date, datetime (the calendar date as written; the offset is not applied)


def temporal(schema: dict, header, rows, until: str = None) -> "dict | None":
    """The time span of a table: the earliest and latest value over its date, datetime, year and yearmonth fields
    (values that are missing or do not fit their type are left out). {"start", "end", "fields"}: start and end are
    the winning values as written (a year stays "2008"); fields lists the fields looked at. None when the table has
    no such field or no value in them. Values are compared by the days they cover (the year 2024 ends on 31 Dec).
    until (YYYY-MM-DD): values that begin after that day are left out too (expiry dates, deadlines, planned dates
    and typos such as 2924 lie in the future of a collection; they are not the period the data covers)."""
    header = list(header)
    pos = {h: i for i, h in reversed(list(enumerate(header)))}
    root_missing = tuple(schema.get("missingValues", [""]))
    cols = []
    for f in schema.get("fields", []):
        ftype = f.get("type", "string")
        if ftype in TEMPORAL_TYPES and f.get("name") in pos:
            missing, _, check = compile_field(f, root_missing)
            cols.append((pos[f["name"]], ftype, missing, check))
    if not cols:
        return None
    lo = hi = None  # (YYYY-MM-DD, value)
    for row in rows:
        for i, ftype, missing, check in cols:
            v = row[i] if i < len(row) else ""
            if v in missing or (check is not None and check(v) is not None):
                continue
            first, last = _span(ftype, v)
            if until is not None and first > until:
                continue
            if lo is None or first < lo[0]:
                lo = (first, v)
            if hi is None or last > hi[0]:
                hi = (last, v)
    if lo is None:
        return None
    return {"start": lo[1], "end": hi[1], "fields": [header[i] for i, _, _, _ in cols]}


def row_id_field(schema: dict = None) -> dict:
    """The airmid_row_id field as published for a dataset: ROW_ID_FIELD, its description extended when the schema
    leaves file-level columns out of the canonical row or keeps exact duplicate rows."""
    f = json.loads(json.dumps(ROW_ID_FIELD))
    schema = schema or {}
    exclude = schema.get("x_row_id_exclude") or []
    if exclude:
        f["description"] += (" Left out of the canonical row: " + ", ".join(exclude)
                             + " (file-level: the same value on every row from one source file, so the id does not "
                               "change when only that value does).")
    if schema.get("x_keep_exact_duplicates"):
        f["description"] += (" Identical rows are kept here as separate records: the n-th copy (n = 2, 3, ...) "
                             "has U+001F and n appended to its canonical row before hashing.")
    return f


def croissant_type(field) -> str:
    """Croissant dataType for a Table Schema field (or type name): sc:Text, sc:Integer, sc:Float, sc:Boolean,
    sc:Date, sc:DateTime or sc:URL (a string field with format uri)."""
    if isinstance(field, str):
        field = {"type": field}
    ftype = field.get("type", "string")
    if ftype not in CROISSANT_TYPES:
        raise ValueError(f"unknown Table Schema type {ftype!r}")
    if ftype == "string" and field.get("format") == "uri":
        return "sc:URL"
    return CROISSANT_TYPES[ftype]


# ---------------------------------------------------------------------------------------------- identifiers

def csv_value(v) -> str:
    """A JSON value as the CSV writes it (output._cell, then str): None -> "", lists joined with "; "."""
    if v is None:
        return ""
    if isinstance(v, list):
        return LIST_DELIMITER.join(str(x) for x in v)
    return v if isinstance(v, str) else str(v)


def _digest(values_in_name_order) -> bytes:
    return hashlib.sha256(_US.join(values_in_name_order).encode("utf-8")).digest()


def exact_duplicate_rows(header, rows) -> list:
    """0-based positions of the rows that repeat an earlier row exactly (every cell equal), in order: the rows the
    release drops (ADS-1 section 4.3; the first copy is kept). Rows are compared as validate_table compares them."""
    header = list(header)
    order = sorted(range(len(header)), key=lambda i: (header[i], i))
    seen, dups = set(), []
    for n, row in enumerate(rows):
        h = int.from_bytes(_digest([row[i] if i < len(row) else "" for i in order])[:16], "big")
        if h in seen:
            dups.append(n)
        else:
            seen.add(h)
    return dups


def copies_disagree(header, rows, records) -> "dict | None":
    """None when every JSON record, written as the CSV writes it (csv_value), equals the CSV row at the same position
    in every column of `header`; else the first difference: {row (1-based), field, csv, json} (field None when the
    record is not an object). Give the CSV rows and the JSON copy's records as collected, before any row is dropped:
    the release removes duplicate rows from both copies by position, so they must hold the same rows in the same
    order. Keys of a record that are not in the header are not compared, nor are surplus cells of a ragged row (G2
    refuses ragged rows); a missing cell compares as ""."""
    header = list(header)
    for n, (row, rec) in enumerate(zip(rows, records), 1):
        if not isinstance(rec, dict):
            return {"row": n, "field": None, "csv": None, "json": _short(str(rec))}
        for i, name in enumerate(header):
            v = rec.get(name)
            text = v if v.__class__ is str else csv_value(v)
            cell = row[i] if i < len(row) else ""
            if text != cell:
                return {"row": n, "field": name, "csv": _short(cell), "json": _short(text)}
    return None


def row_id(row_values_by_field: dict, exclude=(), occurrence: int = 1) -> str:
    """airmid_row_id (ADS-1 section 4.3): the first 16 hex characters of the SHA-256 (UTF-8) of the canonical row,
    which is the values, as written in the CSV, of the fields sorted by name, joined with U+001F.

    Pass the dataset's own fields only (not airmid_row_id or release-time _org_group columns), so the id stays
    stable while the row is unchanged. `exclude` = the schema's x_row_id_exclude (file-level columns left out);
    `occurrence` = n for the n-th identical copy of a row in a dataset with x_keep_exact_duplicates (n >= 2 appends
    U+001F and n to the canonical row). row_ids() applies both from a schema."""
    skip = set(exclude)
    values = [csv_value(row_values_by_field[k]) for k in sorted(row_values_by_field) if k not in skip]
    if occurrence > 1:
        values.append(str(occurrence))
    return _digest(values)[:8].hex()


def row_ids(schema: dict, header, rows):
    """Yield airmid_row_id for each row of a table (header + rows of CSV strings), in order, as the release appends
    it: the schema's x_row_id_exclude columns are left out, and with x_keep_exact_duplicates the n-th identical copy
    of a row gets occurrence n. Give the rows after the release's exact-duplicate drop (none is dropped when the
    schema keeps them); airmid_row_id and release-time columns must not be in the header."""
    header = list(header)
    skip = set(schema.get("x_row_id_exclude") or ())
    order = [i for i in sorted(range(len(header)), key=lambda i: (header[i], i)) if header[i] not in skip]
    keep = bool(schema.get("x_keep_exact_duplicates"))
    seen = {}
    for row in rows:
        values = [row[i] for i in order]
        if keep:
            d = _digest(values)
            n = seen[d] = seen.get(d, 0) + 1
            yield (d if n == 1 else _digest(values + [str(n)]))[:8].hex()
        else:
            yield _digest(values)[:8].hex()


def lei_valid(s) -> bool:
    """True for a well-formed ISO 17442 LEI: 18 upper-case alphanumerics, 2 check digits, ISO 7064 mod 97-10 == 1."""
    if not isinstance(s, str) or not _LEI_RE.fullmatch(s):
        return False
    return int("".join(str(int(c, 36)) for c in s)) % 97 == 1


def unsafe_list_items(items, delimiter: str = LIST_DELIMITER) -> list:
    """The items of a JSON list that make its delimiter-joined CSV cell impossible to split back safely."""
    mark = delimiter.strip() or delimiter
    return [i for i in items if mark in str(i)]


def json_list_problems(schema: dict, records, max_examples: int = 5) -> dict:
    """List-delimiter safety on the JSON copy, for every list field of the schema: {name: {cells, examples}} for the
    fields with problems ({} when none). A record counts when an item of its list contains ";" (an item such as
    "Mixed Flora; Infection" gives a CSV cell that looks exactly like two items, so only the JSON copy shows it) or
    when its value is neither a list nor missing (the CSV would split one value into items). Examples:
    {row (1-based record), items (the unsafe items) or value (the non-list value)}."""
    out = {}
    lists = [(f["name"], f.get("delimiter", LIST_DELIMITER))
             for f in schema.get("fields", []) if f.get("type") == "list"]
    if not lists:
        return out
    stats = {name: {"cells": 0, "examples": []} for name, _ in lists}
    for n, rec in enumerate(records, 1):
        for name, delimiter in lists:
            v = rec.get(name)
            if v is None or v == "" or v == []:
                continue
            if isinstance(v, list):
                bad = unsafe_list_items(v, delimiter)
                example = {"row": n, "items": [_short(str(i)) for i in bad[:3]]}
            else:
                bad = [v]
                example = {"row": n, "value": _short(str(v)), "problem": "not a list"}
            if bad:
                s = stats[name]
                s["cells"] += 1
                if len(s["examples"]) < max_examples:
                    s["examples"].append(example)
    for name, s in stats.items():
        if s["cells"]:
            out[name] = s
    return out


# ---------------------------------------------------------------------------------------------- cell validators

def _valid_ymd(y: int, m: int, d: int) -> bool:
    if y < 1 or not 1 <= m <= 12 or d < 1:
        return False
    if m == 2 and y % 4 == 0 and (y % 100 != 0 or y % 400 == 0):
        return d <= 29
    return d <= _DAYS[m - 1]


def _calendar_test(rx):
    """A cached test for regexes whose first three groups are year, month, day."""
    cache = {}

    def ok(v):
        r = cache.get(v)
        if r is None:
            m = rx.fullmatch(v)
            r = bool(m) and _valid_ymd(int(m[1]), int(m[2]), int(m[3]))
            if len(cache) < 200_000:
                cache[v] = r
        return r
    return ok


def _type_test(ftype: str, field: dict):
    """A function str -> truthy for values of this type, or None when every string is valid."""
    if ftype == "string":
        return None
    if ftype == "integer":
        return _INT_RE.fullmatch
    if ftype == "number":
        return lambda v: v in _NUM_SPECIAL or _NUM_RE.fullmatch(v)
    if ftype == "boolean":
        return frozenset(list(field.get("trueValues") or _TRUE) + list(field.get("falseValues") or _FALSE)).__contains__
    if ftype == "date":
        return _calendar_test(_DATE_RE)
    if ftype == "datetime":
        return _calendar_test(_DATETIME_RE)
    if ftype == "year":
        return _YEAR_RE.fullmatch
    if ftype == "yearmonth":
        return _YEARMONTH_RE.fullmatch
    raise ValueError(f"{field.get('name')}: unknown type {ftype!r}")


def _bound_test(ftype: str, bound, is_min: bool):
    if ftype in ("integer", "year"):
        return (lambda v: int(v) >= bound) if is_min else (lambda v: int(v) <= bound)
    if ftype == "number":
        return (lambda v: float(v) >= bound) if is_min else (lambda v: float(v) <= bound)
    bound = str(bound)  # date / yearmonth: ISO strings of one shape compare as text
    return (lambda v: v >= bound) if is_min else (lambda v: v <= bound)


def compile_field(field: dict, root_missing=("",)):
    """(missing values, required, checker) for one field. checker(str) returns None for a valid non-missing value,
    else the reason: "type", "format", "pattern", "minimum" or "maximum"; checker is None when anything goes."""
    ftype = field.get("type", "string")
    cons = field.get("constraints") or {}
    missing = frozenset(field["missingValues"] if "missingValues" in field else root_missing)
    tests = []
    if ftype == "list":
        item_test = _type_test(field.get("itemType", "string"), field)
        delimiter = field.get("delimiter", LIST_DELIMITER)
        if item_test is not None:
            tests.append((lambda v: all(item_test(i) for i in v.split(delimiter)), "type"))
    else:
        t = _type_test(ftype, field)
        if t is not None:
            tests.append((t, "type"))
    if field.get("format") == "uri" and ftype == "string":
        tests.append((_URI_RE.fullmatch, "format"))
    if cons.get("pattern") is not None:
        tests.append((re.compile(cons["pattern"]).fullmatch, "pattern"))  # Table Schema patterns match the whole value
    if ftype in MIN_MAX_TYPES:
        if cons.get("minimum") is not None:
            tests.append((_bound_test(ftype, cons["minimum"], True), "minimum"))
        if cons.get("maximum") is not None:
            tests.append((_bound_test(ftype, cons["maximum"], False), "maximum"))
    if not tests:
        checker = None
    elif len(tests) == 1:
        (fn, reason), = tests
        checker = lambda v: None if fn(v) else reason  # noqa: E731
    else:
        def checker(v):
            for fn, reason in tests:
                if not fn(v):
                    return reason
            return None
    return missing, bool(cons.get("required")), checker


def validate_cell(field: dict, value: str, root_missing=("",)):
    """None when `value` (a CSV string) is valid for `field`, else the reason (also "required"). Slow path for one
    value; validate_table compiles each field once."""
    missing, required, checker = compile_field(field, root_missing)
    if value in missing:
        return "required" if required else None
    return checker(value) if checker else None


class _Stats:
    __slots__ = ("name", "idx", "missing", "required", "check", "type", "errors", "n_missing", "placeholders",
                 "examples", "seen", "unsafe", "unsafe_mark", "delimiter", "unsafe_examples", "by_reason", "scan",
                 "meaning", "undeclared")

    def __init__(self, field, idx, root_missing):
        self.name, self.idx, self.type = field["name"], idx, field.get("type", "string")
        self.missing, self.required, self.check = compile_field(field, root_missing)
        self.errors = self.n_missing = self.unsafe = 0
        self.placeholders, self.examples, self.seen, self.unsafe_examples, self.by_reason = {}, [], set(), [], {}
        self.delimiter = field.get("delimiter", LIST_DELIMITER) if self.type == "list" else None
        self.unsafe_mark = (self.delimiter.strip() or self.delimiter) if self.delimiter else None
        # undeclared placeholders: only text columns (in a typed column a placeholder is already a type error)
        self.scan = self.type in ("string", "list")
        meaning = field.get("x_missing_meaning")
        self.meaning = frozenset(meaning) if isinstance(meaning, dict) else frozenset()
        self.undeclared = {}


def _short(v: str, limit: int = 200) -> str:
    return v if len(v) <= limit else v[:limit] + "…"


def validate_table(schema: dict, header, rows, max_examples: int = 5) -> dict:
    """Check a CSV table (header + rows of strings) against a schema (load_schema or public_schema).

    Exact duplicate rows are counted, then skipped: the release drops them (ADS-1 section 4.3), so they are neither
    re-validated nor counted as primary-key repeats. A schema with x_keep_exact_duplicates keeps them: they are
    counted (exact_duplicates.kept = true) and validated like any row, and each copy gets its own airmid_row_id
    (see row_ids). Report:
      rows, exact_duplicates {count, examples, kept}, ragged_rows {count, examples}, header_ok (+ header_problems),
      fields {name: {type, errors, by_reason?, examples [{row, value, reason}], missing, placeholders?}} (row =
          1-based data row; by_reason counts the errors per reason when there are any),
      errors (cells), rows_with_errors, rows_with_type_errors (rows with an error other than "pattern": type,
          format, required, minimum or maximum), rows_with_pattern_errors (rows with a pattern miss; ADS-1 section
          5.1 treats code-pattern conformance as a validity ratio, so the release does not refuse on it),
      rows_with_undeclared_placeholders (rows with a string or list cell that is a PLACEHOLDER_WORDS word the field
          declares neither as missing nor in x_missing_meaning; per field: fields[name].undeclared_placeholders
          {value: count}, and placeholders {value: count} counts the declared legacy ones),
      pk {fields, content_derived, unique, repeats, empty, examples}: unique means every row has a non-empty key
          that no earlier row has; content_derived when the key is airmid_row_id computed here (column not present),
      natural_key {fields, unique, repeats, examples} when the schema declares x_natural_key,
      list_delimiter_unsafe {name: {cells, examples}}: list cells where ";" appears other than in the "; "
          delimiter (an item such as "a;b"). The CSV alone cannot show an item that contains "; " itself: G2 runs
          validate_dataset, which checks the items of the JSON copy instead (json_list_problems)."""
    header = list(header)
    width = len(header)
    fields = schema.get("fields", [])
    names = [f["name"] for f in fields]
    root_missing = tuple(schema.get("missingValues", [""]))
    pos = {}
    for i, h in enumerate(header):
        pos.setdefault(h, i)
    report = {"rows": 0, "header_ok": header == names}
    if not report["header_ok"]:
        known = set(names)
        report["header_problems"] = {"missing": [n for n in names if n not in pos],
                                     "unexpected": [h for h in header if h not in known],
                                     "same_order": [h for h in header if h in known] == [n for n in names if n in pos]}
    stats = [_Stats(f, pos[f["name"]], root_missing) for f in fields if f["name"] in pos]
    by_name = {s.name: s for s in stats}
    lists = [s for s in stats if s.delimiter]

    pk = schema.get("primaryKey")
    if isinstance(pk, str):
        pk = [pk]
    derived = not pk and schema.get("x_primary_key") == ROW_ID
    if derived and ROW_ID in pos:
        pk, derived = [ROW_ID], False
    pk = list(pk or [])
    pk_idx = [pos[n] for n in pk] if pk and all(n in pos for n in pk) else None
    pk_missing = [by_name[n].missing if n in by_name else frozenset({""}) for n in pk] if pk_idx else []
    nat = schema.get("x_natural_key") or []
    nat_idx = [pos[n] for n in nat] if nat and all(n in pos for n in nat) else None
    keep_dups = bool(schema.get("x_keep_exact_duplicates"))

    order = sorted(range(width), key=lambda i: (header[i], i))  # canonical row: fields sorted by name
    skip = set(schema.get("x_row_id_exclude") or ())
    id_order = [i for i in order if header[i] not in skip] if skip else order  # what airmid_row_id hashes
    seen_rows, keys, nat_keys, ids, copies = set(), {}, {}, {}, {}
    dup = {"count": 0, "examples": [], "kept": keep_dups}
    ragged = {"count": 0, "examples": []}
    pk_rep = {"repeats": 0, "empty": 0, "examples": []}
    nat_rep = {"repeats": 0, "examples": []}
    total_errors = rows_with_errors = rows_with_type_errors = rows_with_pattern_errors = rows_with_undeclared = 0
    words, max_len = PLACEHOLDER_WORDS, _PLACEHOLDER_MAX_LEN

    n = 0
    for n, row in enumerate(rows, 1):
        if len(row) != width:
            ragged["count"] += 1
            if len(ragged["examples"]) < max_examples:
                ragged["examples"].append({"row": n, "cells": len(row)})
            row = (list(row) + [""] * width)[:width]
        d = _digest([row[i] for i in order])
        h = int.from_bytes(d[:16], "big")
        if h in seen_rows:
            dup["count"] += 1
            if len(dup["examples"]) < max_examples:
                dup["examples"].append(n)
            if not keep_dups:
                continue
        else:
            seen_rows.add(h)

        bad = bad_type = bad_pattern = undeclared = False
        for s in stats:
            v = row[s.idx]
            if v in s.missing:
                s.n_missing += 1
                if v:
                    s.placeholders[v] = s.placeholders.get(v, 0) + 1
                if s.required:
                    reason = "required"
                else:
                    continue
            else:
                if s.scan and len(v) <= max_len and v.strip().lower() in words and v not in s.meaning:
                    s.undeclared[v] = s.undeclared.get(v, 0) + 1
                    undeclared = True
                if s.check is None:
                    continue
                reason = s.check(v)
                if reason is None:
                    continue
            s.errors += 1
            s.by_reason[reason] = s.by_reason.get(reason, 0) + 1
            bad = True
            if reason == "pattern":
                bad_pattern = True
            else:
                bad_type = True
            if len(s.examples) < max_examples and (v, reason) not in s.seen:
                s.seen.add((v, reason))
                s.examples.append({"row": n, "value": _short(v), "reason": reason})
        if bad:
            rows_with_errors += 1
            if bad_type:
                rows_with_type_errors += 1
            if bad_pattern:
                rows_with_pattern_errors += 1
        if undeclared:
            rows_with_undeclared += 1
        for s in lists:
            v = row[s.idx]
            if s.unsafe_mark in v and s.unsafe_mark in v.replace(s.delimiter, ""):
                s.unsafe += 1
                if len(s.unsafe_examples) < max_examples:
                    s.unsafe_examples.append({"row": n, "value": _short(v)})

        if pk_idx is not None:
            key = tuple(row[i] for i in pk_idx)
            if any(k in m for k, m in zip(key, pk_missing)):
                pk_rep["empty"] += 1
                if len(pk_rep["examples"]) < max_examples:
                    pk_rep["examples"].append({"row": n, "key": list(key), "problem": "empty"})
            else:
                first = keys.setdefault(key, n)
                if first != n:
                    pk_rep["repeats"] += 1
                    if len(pk_rep["examples"]) < max_examples:
                        pk_rep["examples"].append({"row": n, "key": list(key), "first_row": first})
        elif derived:
            values = [row[i] for i in id_order]
            rd = d if id_order is order else _digest(values)
            if keep_dups:  # the n-th identical copy hashes with n appended (row_ids does the same)
                c = copies[rd] = copies.get(rd, 0) + 1
                if c > 1:
                    rd = _digest(values + [str(c)])
            rid = rd[:8]
            first = ids.setdefault(rid, n)
            if first != n:  # same id for two rows: an x_row_id_exclude column that is not one value per file, or
                # (practically impossible) a 64-bit hash collision
                pk_rep["repeats"] += 1
                if len(pk_rep["examples"]) < max_examples:
                    pk_rep["examples"].append({"row": n, "key": [rid.hex()], "first_row": first})
        if nat_idx is not None:
            key = tuple(row[i] for i in nat_idx)
            first = nat_keys.setdefault(key, n)
            if first != n:
                nat_rep["repeats"] += 1
                if len(nat_rep["examples"]) < max_examples:
                    nat_rep["examples"].append({"row": n, "key": list(key), "first_row": first})

    report["rows"] = n
    report["exact_duplicates"] = dup
    report["ragged_rows"] = ragged
    out_fields = {}
    for f in fields:
        s = by_name.get(f["name"])
        if s is None:
            out_fields[f["name"]] = {"type": f.get("type", "string"), "absent": True, "errors": 0, "examples": []}
            continue
        entry = {"type": s.type, "errors": s.errors, "examples": s.examples, "missing": s.n_missing}
        if s.by_reason:
            entry["by_reason"] = dict(sorted(s.by_reason.items()))
        if s.placeholders:
            entry["placeholders"] = dict(sorted(s.placeholders.items(), key=lambda kv: -kv[1]))
        if s.undeclared:
            entry["undeclared_placeholders"] = dict(sorted(s.undeclared.items(), key=lambda kv: -kv[1]))
        out_fields[s.name] = entry
        total_errors += s.errors
    report["fields"] = out_fields
    report["errors"] = total_errors
    report["rows_with_errors"] = rows_with_errors
    report["rows_with_type_errors"] = rows_with_type_errors
    report["rows_with_pattern_errors"] = rows_with_pattern_errors
    report["rows_with_undeclared_placeholders"] = rows_with_undeclared
    if pk_idx is not None or derived:
        report["pk"] = {"fields": [ROW_ID] if derived else pk, "content_derived": derived,
                        "unique": pk_rep["repeats"] == 0 and pk_rep["empty"] == 0, **pk_rep}
    else:
        report["pk"] = {"fields": pk, "content_derived": False, "unique": False, "repeats": 0, "empty": 0,
                        "examples": [], "problem": "no primary key declared" if not pk else "key field not in header"}
    if nat:
        report["natural_key"] = ({"fields": nat, "unique": nat_rep["repeats"] == 0, **nat_rep} if nat_idx is not None
                                 else {"fields": nat, "unique": False, "repeats": 0, "examples": [],
                                       "problem": "key field not in header"})
    report["list_delimiter_unsafe"] = {s.name: {"cells": s.unsafe, "examples": s.unsafe_examples}
                                       for s in lists if s.unsafe}
    return report


def validate_csv(schema: dict, path, max_examples: int = 5) -> dict:
    """validate_table on a CSV file as written by output.write_dataset (UTF-8, comma, minimal quoting)."""
    with open(path, encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        header = next(reader, [])
        return validate_table(schema, header, reader, max_examples)


def validate_dataset(schema: dict, csv_path, json_path=None, max_examples: int = 5) -> dict:
    """G2 for one dataset folder: validate_csv on the CSV, then, when the JSON copy exists ({"records": [...]}, as
    output.write_dataset writes it), list_delimiter_unsafe is taken from json_list_problems on its records (it sees
    items that contain "; ", which the CSV cannot show) and json_records gives the record count.

    Every list field must come back with no problem: an unsafe list field has to become type string (the JSON copy
    is then the authoritative form, ADS-1 section 3)."""
    report = validate_csv(schema, csv_path, max_examples)
    if json_path is not None and Path(json_path).exists():
        with open(json_path, encoding="utf-8") as f:
            doc = json.load(f)
        records = doc.get("records", []) if isinstance(doc, dict) else doc
        report["json_records"] = len(records)
        report["list_delimiter_unsafe"] = json_list_problems(schema, records, max_examples)
        report["list_check"] = "json"
    else:
        report["list_check"] = "csv"
    return report


# ---------------------------------------------------------------------------------------------- G1 (static checks)

def _is_number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _nonempty_str(x) -> bool:
    return isinstance(x, str) and bool(x.strip())


def _pattern_problem(pattern) -> "str | None":
    """XML Schema regex portability (Table Schema): no ^/$ anchors and no Python-only (?...) groups."""
    if not isinstance(pattern, str):
        return None  # reported as "does not compile"
    if pattern.startswith("^") or (pattern.endswith("$") and not pattern.endswith("\\$")):
        return (f"pattern {pattern!r} must not use ^ or $ anchors (Table Schema patterns follow XML Schema regular "
                f"expressions, which always match the whole value)")
    if "(?" in pattern:
        return f"pattern {pattern!r} uses a (?...) group, which XML Schema regular expressions do not have"
    return None


def _check_field_extensions(f: dict, ftype: str, where: str, p: list) -> None:
    """Unknown keys, type-bound keys and the x_ extension values of one field."""
    for k in f:
        if k in INTERNAL_KEYS:
            if k == "x_review":
                p.append(f"{where}: x_review flags are left; decide them and remove the key")
            elif k == "x_reviewed" and f[k] is not True:
                p.append(f"{where}: x_reviewed must be true when present")
        elif k in ("enum", "categories"):
            p.append(f"{where}: {k} is not allowed (sources add new values every week; meaningful codes that look "
                     f"missing go in x_missing_meaning)")
        elif k not in FIELD_KEYS:
            p.append(f"{where}: unknown key {k!r} (a typo would silently drop a rule)")
    name = f.get("name")
    if isinstance(name, str) and not _NAME_RE.fullmatch(name):
        p.append(f"{where}: field names are ASCII snake_case, at most 63 characters (ADS-1 section 4.2)")
    if ftype != "list" and ("delimiter" in f or "itemType" in f):
        p.append(f"{where}: delimiter and itemType are only for list fields")
    if ftype != "boolean" and ("trueValues" in f or "falseValues" in f):
        p.append(f"{where}: trueValues and falseValues are only for boolean fields")
    if "description" in f and not _nonempty_str(f["description"]):
        p.append(f"{where}: description must be a non-empty string")
    if "x_entity" in f:
        if f["x_entity"] not in ENTITY_VALUES:
            p.append(f"{where}: x_entity must be one of {list(ENTITY_VALUES)} (got {f['x_entity']!r})")
        elif ftype not in ("string", "list"):
            p.append(f"{where}: x_entity is for string or list columns that hold names")
    if "x_currency" in f:
        if not (isinstance(f["x_currency"], str) and _CURRENCY_RE.fullmatch(f["x_currency"])):
            p.append(f"{where}: x_currency must be a 3-letter ISO 4217 code (got {f['x_currency']!r})")
        elif ftype not in ("integer", "number"):
            p.append(f"{where}: x_currency is for integer or number fields")
    if "x_unit" in f:
        if not _nonempty_str(f["x_unit"]) or f["x_unit"] != f["x_unit"].strip():
            p.append(f"{where}: x_unit must be a UCUM code (got {f['x_unit']!r})")
        elif ftype not in ("integer", "number"):
            p.append(f"{where}: x_unit is for integer or number fields")
    if "x_vocabulary" in f and not _nonempty_str(f["x_vocabulary"]):
        p.append(f"{where}: x_vocabulary must be a non-empty string")
    if "x_missing_meaning" in f:
        mm = f["x_missing_meaning"]
        if not (isinstance(mm, dict) and mm and all(isinstance(k, str) and _nonempty_str(v) for k, v in mm.items())):
            p.append(f"{where}: x_missing_meaning must be an object of value -> meaning (non-empty strings)")
    mv, until = f.get("missingValues"), f.get("x_airmid_placeholder_until")
    if mv is not None and until is None:
        p.append(f"{where}: field missingValues (a legacy placeholder) needs x_airmid_placeholder_until")
    if until is not None:
        if mv is None:
            p.append(f"{where}: x_airmid_placeholder_until without field missingValues")
        if not (isinstance(until, str) and _SEMVER_RE.fullmatch(until)):
            p.append(f"{where}: x_airmid_placeholder_until must be a version such as 2.0.0")
    if isinstance(mv, list) and isinstance(f.get("x_missing_meaning"), dict):
        both = sorted(set(mv) & set(f["x_missing_meaning"]))
        if both:
            p.append(f"{where}: {both} cannot be both missing (missingValues) and meaningful (x_missing_meaning)")


def check_schema(schema: dict, field_names) -> list:
    """Problems with a schema file against the collector's FIELDS (empty list = fine). Part of G1."""
    p = []
    if not isinstance(schema, dict):
        return ["schema is not a JSON object"]
    for k in schema:
        if k == "x_review":
            p.append("x_review flags are left; decide them and remove the key")
        elif k in ("uniqueKeys", "foreignKeys", "fieldsMatch"):
            p.append(f"root key {k!r} is not used in ADS-1 schema files")
        elif k not in ROOT_KEYS and k not in INTERNAL_KEYS:
            p.append(f"unknown root key {k!r} (a typo would silently drop a rule)")
    if schema.get("$schema") != TABLESCHEMA_PROFILE:
        p.append(f"$schema must be {TABLESCHEMA_PROFILE}")
    if schema.get("missingValues") != [""]:
        p.append('root missingValues must be [""] (missing = empty cell)')
    fields = schema.get("fields")
    if not isinstance(fields, list) or not all(isinstance(f, dict) for f in fields):
        return p + ["fields must be a list of objects"]
    names = [f.get("name") for f in fields]
    expected = list(field_names)
    if names != expected:
        missing = [n for n in expected if n not in names]
        extra = [n for n in names if n not in expected]
        if missing or extra:
            p.append(f"field names differ from the collector's FIELDS: missing {missing}, not in FIELDS {extra}")
        else:
            p.append(f"fields are not in the collector's FIELDS order: {names} (expected {expected})")
    dups = sorted({n for n in names if names.count(n) > 1})
    if dups:
        p.append(f"duplicate field names {dups}")
    for f in fields:
        name, ftype = f.get("name"), f.get("type")
        where = f"field {name!r}"
        if ftype not in TYPES:
            p.append(f"{where}: type {ftype!r} is not allowed (allowed: {', '.join(TYPES)})")
            continue
        _check_field_extensions(f, ftype, where, p)
        if ftype == "list":
            if f.get("delimiter") != LIST_DELIMITER:
                p.append(f"{where}: list delimiter must be {LIST_DELIMITER!r}")
            if f.get("itemType") not in ITEM_TYPES:
                p.append(f"{where}: list itemType {f.get('itemType')!r} is not allowed (allowed: {', '.join(ITEM_TYPES)})")
        if ftype == "boolean":
            tv, fv = f.get("trueValues"), f.get("falseValues")
            if not (isinstance(tv, list) and tv and all(isinstance(x, str) for x in tv)
                    and isinstance(fv, list) and fv and all(isinstance(x, str) for x in fv)):
                p.append(f"{where}: boolean needs trueValues and falseValues (lists of the strings the CSV holds)")
            elif set(tv) & set(fv):
                p.append(f"{where}: trueValues and falseValues overlap")
        if "format" in f and (f["format"] not in FORMATS or ftype != "string"):
            p.append(f"{where}: format {f['format']!r} is not allowed (only 'uri', on string fields)")
        mv = f.get("missingValues")
        if mv is not None and not (isinstance(mv, list) and all(isinstance(x, str) for x in mv) and "" in mv):
            p.append(f'{where}: field missingValues must be a list of strings that includes "" (it replaces the root list)')
        cons = f.get("constraints")
        if cons is None:
            continue
        if not isinstance(cons, dict):
            p.append(f"{where}: constraints must be an object")
            continue
        for k in cons:
            if k == "enum":
                p.append(f"{where}: enum is not allowed (sources add new values every week)")
            elif k not in CONSTRAINT_KEYS:
                p.append(f"{where}: constraint {k!r} is not allowed (allowed: {', '.join(CONSTRAINT_KEYS)})")
        if "required" in cons and not isinstance(cons["required"], bool):
            p.append(f"{where}: required must be true or false")
        if "pattern" in cons:
            if ftype != "string":
                p.append(f"{where}: pattern is only allowed on string fields (type is {ftype})")
            try:
                re.compile(cons["pattern"])
            except (re.error, TypeError) as e:
                p.append(f"{where}: pattern {cons['pattern']!r} does not compile ({e})")
            else:
                problem = _pattern_problem(cons["pattern"])
                if problem:
                    p.append(f"{where}: {problem}")
        for k in ("minimum", "maximum"):
            if k not in cons:
                continue
            b = cons[k]
            if ftype not in MIN_MAX_TYPES:
                p.append(f"{where}: {k} is not allowed on {ftype} fields")
            elif ftype in ("integer", "year") and not (isinstance(b, int) and not isinstance(b, bool)):
                p.append(f"{where}: {k} must be an integer")
            elif ftype == "number" and not _is_number(b):
                p.append(f"{where}: {k} must be a number")
            elif ftype == "date" and not (isinstance(b, str) and _calendar_test(_DATE_RE)(b)):
                p.append(f"{where}: {k} must be a YYYY-MM-DD date")
            elif ftype == "yearmonth" and not (isinstance(b, str) and _YEARMONTH_RE.fullmatch(b)):
                p.append(f"{where}: {k} must be YYYY-MM")
    known = set(n for n in names if isinstance(n, str))
    has_pk, has_x = "primaryKey" in schema, "x_primary_key" in schema
    if has_pk == has_x:
        p.append('give exactly one of "primaryKey" and "x_primary_key"')
    if has_pk:
        pk = schema["primaryKey"]
        if not (isinstance(pk, list) and pk and all(isinstance(x, str) for x in pk)):
            p.append("primaryKey must be a non-empty list of field names")
        else:
            gone = [x for x in pk if x not in known]
            if gone:
                p.append(f"primaryKey fields not in the schema: {gone}")
            if len(set(pk)) != len(pk):
                p.append("primaryKey repeats a field")
    if has_x and schema["x_primary_key"] != ROW_ID:
        p.append(f'x_primary_key may only be "{ROW_ID}" (got {schema["x_primary_key"]!r})')
    if "x_natural_key" in schema:
        nk = schema["x_natural_key"]
        if not has_x:
            p.append("x_natural_key is only used with x_primary_key")
        if not (isinstance(nk, list) and nk and all(isinstance(x, str) for x in nk)):
            p.append("x_natural_key must be a non-empty list of field names")
        else:
            gone = [x for x in nk if x not in known]
            if gone:
                p.append(f"x_natural_key fields not in the schema: {gone}")
    if "x_keep_exact_duplicates" in schema:
        if not has_x:
            p.append("x_keep_exact_duplicates is only used with x_primary_key (identical rows would repeat a "
                     "primaryKey)")
        if not _nonempty_str(schema["x_keep_exact_duplicates"]):
            p.append("x_keep_exact_duplicates must say why identical rows are distinct records (a non-empty string)")
        if "x_natural_key" in schema:
            p.append("x_natural_key cannot be unique when identical rows are kept (x_keep_exact_duplicates)")
    if "x_row_id_exclude" in schema:
        ex = schema["x_row_id_exclude"]
        if not has_x:
            p.append("x_row_id_exclude is only used with x_primary_key")
        if not (isinstance(ex, list) and ex and all(isinstance(x, str) for x in ex)):
            p.append("x_row_id_exclude must be a non-empty list of field names")
        else:
            gone = [x for x in ex if x not in known]
            if gone:
                p.append(f"x_row_id_exclude fields not in the schema: {gone}")
            if len(set(ex)) != len(ex):
                p.append("x_row_id_exclude repeats a field")
            if known and set(ex) >= known:
                p.append("x_row_id_exclude leaves no field in the canonical row")
    if ROW_ID in known:
        p.append(f"{ROW_ID} is added by the release; it must not be in the schema file")
    return p


def schema_keys(schema_dir=None) -> list:
    """The dataset keys that have a schema file (sorted)."""
    folder = Path(schema_dir if schema_dir is not None else SCHEMA_DIR)
    return sorted(p.stem for p in folder.glob("*.json")) if folder.is_dir() else []


def schema_exists(key: str, schema_dir=None) -> bool:
    return _schema_path(key, schema_dir).exists()


def schema_problems(key: str, field_names, schema_dir=None) -> list:
    """G1 for one dataset: the schema file exists, parses and agrees with the collector's FIELDS."""
    path = _schema_path(key, schema_dir)
    if not path.exists():
        return [f"no schema file sources/schemas/{key}.json"]
    try:
        schema = read_schema_file(key, schema_dir)
    except (OSError, ValueError) as e:
        return [f"schema file sources/schemas/{key}.json does not parse ({e})"]
    return [f"schema: {x}" for x in check_schema(schema, field_names)]


def _spdx_ok(token: str, refs) -> bool:
    if token in SPDX_ALLOWED:
        return True
    return bool(LICENSE_REF_RE.fullmatch(token)) and token in refs


def licence_id_problem(licence_id, licence_refs) -> "str | None":
    """None when `licence_id` is an allowed SPDX id or a LicenseRef-airmid-* listed in the registry "licence_refs"
    block (simple "A AND B" / "A OR B" expressions of those are accepted); else what is wrong."""
    if not licence_id:
        return "registry entry has no licence_id"
    if not isinstance(licence_id, str):
        return f"licence_id must be a string (got {licence_id!r})"
    refs = set(licence_refs or ())
    tokens = re.split(r" (?:AND|OR) ", licence_id)
    bad = [t for t in tokens if not _spdx_ok(t, refs)]
    if not bad:
        return None
    t = bad[0]
    if t.startswith("LicenseRef-"):
        if not LICENSE_REF_RE.fullmatch(t):
            return f"licence_id {t!r}: custom ids must look like LicenseRef-airmid-<slug>"
        return f"licence_id {t!r} has no entry in the registry licence_refs block"
    return (f"licence_id {t!r} is not an allowed SPDX id ({', '.join(sorted(SPDX_ALLOWED, key=str.lower))}) "
            f"nor a LicenseRef-airmid-* id")
