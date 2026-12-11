"""ADS-1 data-quality report and gate G8 for a release folder (Airmid Data Standard v1, sections 7.2 and 8).

    python tools/quality_audit.py --dist dist/v1 [--previous <previous quality.json, or a release folder>] [--out DIR]

Reads the published files only (catalog.json, g2.json, the G7 result in CHANGELOG.md and, per dataset,
<key>/<key>.csv, schema.json and datapackage.json), the registry (cadence, stale_reason) and
sources/known_issues.json. Writes quality.json (the shape
of ADS-1 section 8) and quality.md (a human summary with the thresholds) into the release folder, or into --out.
Written into the release folder, it also gives catalog.json each dataset's overall score ("quality") and
"quality_url" (ADS-1 section 2.1).
Standard library only, like the runtime package, so it can also run inside release.py later. Port of the 2026-11-09
box audit (airmid_quality_audit.py), rebuilt on the ADS-1 schemas instead of guessing from column names.

Per dataset (the keys of ADS-1 section 8 first, in its order): records, fields, primary key and whether it holds, exact
duplicate rows the release dropped, freshness, completeness per field, type conformance per typed field, code validity
per field that declares x_vocabulary, legacy placeholders read as missing, always-empty columns, organisation-group
coverage (once <column>_org_group columns exist), the four scores and the known issues; then the extra findings the
2026-11-09 audit also looked for: exact duplicate rows left in the CSV, cells holding U+FFFD (a character the source
lost), text-hygiene problems per field (mojibake such as "Ã©" or "Â¿", HTML entities, control characters: ADS-1
section 3 text rules), ragged rows, fields without a description, placeholder words a field does not declare.

Code validity is pattern-based only, never a lookup in a code list (the WHO ATC index may not be copied): the field's
own schema pattern when it has one, else the ADS-1 section 5.1 pattern of its x_vocabulary (VOCAB_PATTERNS), plus the
ISO 7064 check digits for LEIs. The ATC pattern accepts ATCvet codes (a "Q" prefix), the EU product number pack ranges and
lists ("EU/1/96/011/001-004", "EU/1/96/005/002, 004"), and a single-value field whose source joins several codes with ";" is valid when each code
is. Only fields that declare x_vocabulary are checked: a column is never taken for a code
column because of its name (the 2026-11-09 audit checked ATC codes in name columns and raised false alarms).

Scores (each 0..1; overall = the mean of the four, as in ADS-1 section 8):
  completeness  mean over the dataset's own fields of the share of rows with a value (legacy placeholders such as
                "Unknown" count as missing); release-time columns (airmid_row_id, <column>_org_group) are left out
  validity      share of the checked values that conform: the non-missing cells of typed fields (type, format,
                minimum, maximum) and the values of code fields (pattern); 1.0 when nothing is checked
  uniqueness    1 - (primary-key repeats + empty keys + exact duplicate rows left) / records
  timeliness    1.0 when the data is no older than its cadence at release time, else cadence / age

Gate G8 (exit code 2 = do not publish):
  blocking  exact duplicate rows left in a published CSV after the release's drop (more than 0); a column that is
            always empty now but was not in the previous report (or did not exist there), unless known_issues.json
            lists it as a column the publisher leaves blank; a dataset in catalog.json without its CSV;
  warnings  (exit 0, listed) a code-validity drop of more than 5 points; a stale dataset; an organisation-group
            coverage drop of more than 10 points; a record count that differs from catalog.json; a dataset with no
            rows; a dataset that left the release; a field with text-hygiene problems it did not have in the previous
            report.
The comparisons need --previous: a quality.json, or a release folder (its quality.json; when it has none, as with a
release from before ADS-1, that folder is audited on the spot with the repository schemas, read-only).
"""

import argparse
import csv
import datetime as dt
import json
import re
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from airmed import __version__  # noqa: E402
from airmed.freshness import CADENCE_DAYS, MARGIN_DAYS  # noqa: E402
from airmed.registry import load_registry  # noqa: E402
from airmed.schema import ROW_ID, LIST_DELIMITER, lei_valid, public_schema, string_schema, validate_table  # noqa: E402

STANDARD = "ADS-1"
KNOWN_ISSUES = ROOT / "sources" / "known_issues.json"
ORG_SUFFIX = "_org_group"
REPLACEMENT = "�"

# Text hygiene (the 2026-11-09 audit's checks; ADS-1 section 3: NFC text, HTML entities decoded, no control characters
# other than line breaks and tabs). Reported per field; not part of the scores.
TEXT_CHECKS = {
    # UTF-8 read as Latin-1/cp1252 ("Ã©" for é, "â€™" for ’, "Â¿" as openFDA prints a lost character, "ï¿½")
    "mojibake": re.compile("Ã[\u0080-¿]|â€|Â[ -¿ ]|ï¿½"),
    "html_entities": re.compile(r"&(?:amp|lt|gt|quot|apos|nbsp|#[0-9]+|#x[0-9a-fA-F]+);"),
    "control_characters": re.compile("[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f]"),
}
_TEXT_ANY = re.compile("|".join([p.pattern for p in TEXT_CHECKS.values()] + [REPLACEMENT]))

# G8 thresholds (ADS-1 section 7.2). Ratios are compared as fractions: 0.05 = 5 points.
MAX_DUPLICATES_AFTER_DROP = 0
CODE_VALIDITY_DROP = 0.05
ORG_COVERAGE_DROP = 0.10

# ADS-1 section 5.1 patterns per vocabulary (x_vocabulary as the schemas write it), for code fields without a pattern of
# their own. Whole-value matches; [0-9] rather than \d (\d also accepts other scripts' digits).
# ATC allows the "Q" prefix of ATCvet codes (ADS-1 5.1: "Q… ATCvet codes are allowed in hpra and documented"); the
# EU product number allows pack ranges and lists as Fimea writes them ("EU/1/96/011/001-004", "EU/1/95/001/9,12,28",
# "EU/1/96/005/002, 004"); a trailing "/" with no pack stays invalid.
_ATC = r"Q?[A-Z]([0-9]{2}([A-Z]([A-Z]([0-9]{2})?)?)?)?"
VOCAB_PATTERNS = {
    "ATC": _ATC,
    "NCT ID": r"NCT[0-9]{8}",
    "EU product number": r"EU/[1-2]/[0-9]{2}/[0-9]{3,4}(/[0-9]{1,4}(-[0-9]{1,4})?(, ?[0-9]{1,4}(-[0-9]{1,4})?)*)?",
    "UNII": r"[A-Z0-9]{10}",
    "EudraCT number": r"[0-9]{4}-[0-9]{6}-[0-9]{2}",
    "EU CT number": r"[0-9]{4}-[0-9]{6}-[0-9]{2}-[0-9]{2}",
    "Wikidata QID": r"Q[1-9][0-9]*",
    "GLEIF LEI": r"[A-Z0-9]{18}[0-9]{2}",  # plus the ISO 7064 mod 97-10 check digits (lei_valid)
    "ROR": r"0[a-z0-9]{6}[0-9]{2}",
    "CRO company number": r"[0-9]{1,6}",
    "ISO 3166-1 alpha-2": r"[A-Z]{2}",
    "NUTS": r"[A-Z]{2}[0-9A-Z]{0,3}",
    "SITC": r"[0-9]{1,5}",
    "ICD-10": r"[A-Z][0-9]{2}(\.[0-9]{1,2})?",
    "MeSH": r"D[0-9]{6}",
    "RxNorm RXCUI": r"[0-9]+",
    "FDA FEI": r"[0-9]{7,10}",
}
# A single-value code field whose source writes several codes in one cell joined with ";" (EMA: "A10AB04;A10AD04")
# is valid when every code in it is; the source value is not changed.
CODE_JOINER = re.compile(r"\s*;\s*")
LEI_VOCABULARY = "GLEIF LEI"
TYPE_REASONS = ("type", "format", "minimum", "maximum")
MAX_EXAMPLES = 5


# ---------------------------------------------------------------------------------------------- inputs

def _read_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def load_known_issues(path: Path = KNOWN_ISSUES) -> dict:
    """{dataset key: [issue, ...]} from sources/known_issues.json ({} when the file is missing)."""
    doc = _read_json(path, {}) or {}
    out = {}
    for issue in doc.get("issues", []):
        if isinstance(issue, dict) and issue.get("dataset") and issue.get("text"):
            out.setdefault(issue["dataset"], []).append(issue)
    return out


def _parse_time(value: str):
    try:
        t = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


_DURATION_RE = re.compile(r"P(?:(\d+)Y)?(?:(\d+)M)?(?:(\d+)W)?(?:(\d+)D)?")


def cadence_days(source: dict) -> float:
    """The registry cadence (an ISO 8601 duration such as P7D) in days; CADENCE_DAYS (weekly) when not given."""
    m = _DURATION_RE.fullmatch(str((source or {}).get("cadence") or ""))
    if not m or not any(m.groups()):
        return float(CADENCE_DAYS)
    y, mo, w, d = (int(x or 0) for x in m.groups())
    return float(y * 365 + mo * 30 + w * 7 + d)


def dataset_schema(dist: Path, key: str, header: list, source: dict = None) -> tuple:
    """(schema, source) for a published CSV: its schema.json; for a release from before ADS-1, the repository schema
    (without airmid_row_id when the CSV has none), else the datapackage.json schema, else every column a string.
    `source` = the dataset's registry entry (field_docs for the repository schema)."""
    folder = Path(dist) / key
    s = _read_json(folder / "schema.json")
    if isinstance(s, dict) and s.get("fields"):
        return s, "schema.json"
    try:
        return (public_schema(key, with_row_id=ROW_ID in header, sources={key: source or {}}),
                "repository schema (the release has no schema.json)")
    except (FileNotFoundError, ValueError):
        pass
    pkg = _read_json(folder / "datapackage.json") or {}
    for res in pkg.get("resources", []):
        inline = res.get("schema")
        if isinstance(inline, dict) and inline.get("fields"):
            return inline, "datapackage.json"
    return string_schema(header), "none (every column read as text)"


def _release_columns(names) -> set:
    """Columns the release adds after collection: airmid_row_id and <column>_org_group (for a column in the table)."""
    names = list(names)
    present = set(names)
    return {n for n in names if n == ROW_ID or (n.endswith(ORG_SUFFIX) and n[:-len(ORG_SUFFIX)] in present)}


# ---------------------------------------------------------------------------------------------- one dataset

class _Extra:
    """Checks made while validate_table reads the rows: vocabulary patterns of code fields without a schema pattern
    (and every LEI field), organisation-group coverage, cells holding U+FFFD and text hygiene (TEXT_CHECKS)."""

    def __init__(self, schema: dict, header: list):
        pos = {h: i for i, h in reversed(list(enumerate(header)))}
        root_missing = schema.get("missingValues", [""])
        self.codes, self.orgs, self.fffd, self.header = {}, {}, {}, header
        self.text = {name: {} for name in TEXT_CHECKS}  # check -> field -> {"cells", "examples"}
        for f in schema.get("fields", []):
            name, vocab = f.get("name"), f.get("x_vocabulary")
            if name not in pos:
                continue
            missing = frozenset(f["missingValues"] if "missingValues" in f else root_missing)
            pattern = (f.get("constraints") or {}).get("pattern")
            is_list = f.get("type") == "list"
            if vocab and (vocab == LEI_VOCABULARY or ((not pattern or is_list) and vocab in VOCAB_PATTERNS)):
                if vocab == LEI_VOCABULARY:  # lei_valid checks the pattern and the check digits
                    test, source = lei_valid, "ADS-1 5.1 pattern and ISO 7064 mod 97-10 check digits"
                else:
                    rx = re.compile(VOCAB_PATTERNS[vocab])
                    if is_list:
                        test = rx.fullmatch
                    else:
                        def test(v, rx=rx):
                            return all(rx.fullmatch(x) for x in CODE_JOINER.split(v))
                    source = "ADS-1 5.1 pattern"
                meaning = f.get("x_missing_meaning")
                self.codes[name] = {"idx": pos[name], "missing": missing, "test": test, "source": source,
                                    "meaning": frozenset(meaning) if isinstance(meaning, dict) else frozenset(),
                                    "delimiter": f.get("delimiter", LIST_DELIMITER) if is_list else None,
                                    "checked": 0, "invalid": 0, "examples": []}
            group = f"{name}{ORG_SUFFIX}"
            if f.get("x_entity") == "organisation" and group in pos:
                self.orgs[name] = {"idx": pos[name], "group": pos[group], "missing": missing, "named": 0, "grouped": 0}

    def _text(self, row):
        """Count the cells of a row with U+FFFD or a TEXT_CHECKS finding (called only for rows that have one)."""
        header, width = self.header, len(self.header)
        for i, v in enumerate(row):
            if i >= width or not _TEXT_ANY.search(v):
                continue
            name = header[i]
            if REPLACEMENT in v:
                self.fffd[name] = self.fffd.get(name, 0) + 1
            for check, rx in TEXT_CHECKS.items():
                m = rx.search(v)
                if m:
                    e = self.text[check].setdefault(name, {"cells": 0, "examples": []})
                    e["cells"] += 1
                    if len(e["examples"]) < 3:
                        start = max(0, m.start() - 20)
                        e["examples"].append(v[start:m.end() + 20].encode("unicode_escape").decode("ascii")
                                             if check == "control_characters" else v[start:m.end() + 20])

    def rows(self, reader):
        codes, orgs = list(self.codes.values()), list(self.orgs.values())
        for row in reader:
            for c in codes:
                v = row[c["idx"]] if c["idx"] < len(row) else ""
                if v in c["missing"] or v in c["meaning"]:
                    continue
                for item in (v.split(c["delimiter"]) if c["delimiter"] else (v,)):
                    c["checked"] += 1
                    if not c["test"](item):
                        c["invalid"] += 1
                        if len(c["examples"]) < MAX_EXAMPLES and item not in c["examples"]:
                            c["examples"].append(item[:80])
            for o in orgs:
                v = row[o["idx"]] if o["idx"] < len(row) else ""
                if v not in o["missing"]:
                    o["named"] += 1
                    if o["group"] < len(row) and row[o["group"]] != "":
                        o["grouped"] += 1
            if _TEXT_ANY.search("\n".join(row)):  # one search per row; the cells only when it matched
                self._text(row)
            yield row

    def text_issues(self) -> dict:
        """{check: {field: {"cells", "examples"}}} for the checks that found something."""
        return {check: dict(sorted(found.items())) for check, found in self.text.items() if found}


def _ratio(part: int, whole: int) -> float:
    return round(part / whole, 4) if whole else 1.0


def _typed(f: dict) -> bool:
    t = f.get("type", "string")
    if t == "string":
        return f.get("format") == "uri"
    if t == "list":
        return f.get("itemType", "string") != "string"
    return True


def audit_dataset(dist: Path, meta: dict, release_time, source: dict, issues: list, g2: dict = None) -> dict:
    """The quality.json entry of one dataset (ADS-1 section 8), plus "exact_duplicates_after_drop" for G8."""
    key = meta["key"]
    path = Path(dist) / key / f"{key}.csv"
    limit = csv.field_size_limit()
    csv.field_size_limit(max(limit, 2 ** 31 - 1))
    try:
        with open(path, encoding="utf-8", newline="") as f:
            reader = csv.reader(f)
            header = next(reader, [])
            schema, schema_source = dataset_schema(dist, key, header, source)
            extra = _Extra(schema, header)
            rep = validate_table(schema, header, extra.rows(reader), MAX_EXAMPLES)
    finally:
        csv.field_size_limit(limit)

    fields = schema.get("fields", [])
    added = _release_columns(f["name"] for f in fields)
    dups = rep["exact_duplicates"]
    left = 0 if dups.get("kept") else dups["count"]
    checked_rows = rep["rows"] - left  # validate_table skips the duplicate copies it does not keep
    completeness, type_conf, code_validity, placeholders, undeclared = {}, {}, {}, {}, {}
    valid_checked = valid_bad = 0
    for f in fields:
        name = f["name"]
        e = rep["fields"].get(name) or {}
        if e.get("absent"):
            continue
        present = checked_rows - e.get("missing", 0)
        reasons = e.get("by_reason", {})
        if name not in added:
            completeness[name] = _ratio(present, checked_rows)
        if _typed(f):
            bad = sum(reasons.get(r, 0) for r in TYPE_REASONS)
            entry = {"declared": f.get("type", "string")}
            if f.get("type") == "list":
                entry["itemType"] = f.get("itemType", "string")
            if f.get("format"):
                entry["format"] = f["format"]
            entry.update(checked=present, errors=bad)
            if bad:
                entry["examples"] = [x["value"] for x in e.get("examples", []) if x.get("reason") in TYPE_REASONS]
            type_conf[name] = entry
            valid_checked += present
            valid_bad += bad
        vocab = f.get("x_vocabulary")
        if vocab:
            c = extra.codes.get(name)
            pattern = (f.get("constraints") or {}).get("pattern")
            if c is not None:
                cv = {"vocabulary": vocab, "pattern_source": c["source"], "checked": c["checked"],
                      "valid_ratio": _ratio(c["checked"] - c["invalid"], c["checked"]),
                      "examples_invalid": c["examples"]}
                valid_checked += c["checked"]
                valid_bad += c["invalid"]
            elif pattern and f.get("type", "string") == "string":
                bad = reasons.get("pattern", 0)
                cv = {"vocabulary": vocab, "pattern_source": "schema pattern", "checked": present,
                      "valid_ratio": _ratio(present - bad, present),
                      "examples_invalid": [x["value"] for x in e.get("examples", []) if x.get("reason") == "pattern"]}
                valid_checked += present
                valid_bad += bad
            else:
                cv = {"vocabulary": vocab, "pattern_source": None, "checked": 0, "valid_ratio": None,
                      "examples_invalid": []}
            code_validity[name] = cv
        if e.get("placeholders"):
            placeholders[name] = dict(e["placeholders"])
            if f.get("x_airmid_placeholder_until"):
                placeholders[name]["until"] = f["x_airmid_placeholder_until"]
        if e.get("undeclared_placeholders"):
            undeclared[name] = dict(e["undeclared_placeholders"])
    always_empty = [n for n, r in completeness.items() if r == 0.0] if checked_rows else []

    # freshness (at release time, so the report does not change with the day it is read)
    retrieved = meta.get("retrieved") or ""
    pkg = _read_json(Path(dist) / key / "datapackage.json") or {}
    # null when the source gives no date of its own (as in provenance.json)
    source_updated = next((s.get("version") for s in pkg.get("sources", []) if s.get("version")), None)
    cadence = cadence_days(source)
    got = _parse_time(retrieved)
    age = round((release_time - got).total_seconds() / 86400, 1) if got and release_time else None
    # the published known issue wins over the registry's stale_reason (an operator note on the outage)
    stale_issue = next((i for i in issues if i.get("kind") == "stale"), None)
    reason = (stale_issue or {}).get("text") or (source or {}).get("stale_reason") or ""
    by_age = age is None or age > cadence - MARGIN_DAYS
    stale = bool(by_age or reason)
    if stale and not reason:
        reason = (f"collected {retrieved[:10]}, {age} days before the release (expected every {cadence:g} days)"
                  if age is not None else "no collection time in catalog.json")
    if age is None:
        timeliness = 0.0
    else:
        timeliness = 1.0 if age <= cadence else round(cadence / age, 3)

    pk = rep["pk"]
    n = checked_rows
    uniqueness = round(max(0.0, 1 - (pk["repeats"] + pk["empty"] + left) / n), 3) if n else 1.0
    score = {
        "completeness": round(sum(completeness.values()) / len(completeness), 3) if completeness else 1.0,
        "validity": round(1 - valid_bad / valid_checked, 3) if valid_checked else 1.0,
        "uniqueness": uniqueness,
        "timeliness": timeliness,
    }
    score["overall"] = round(sum(score.values()) / 4, 3)
    org = {name: _ratio(o["grouped"], o["named"]) for name, o in extra.orgs.items()}

    entry = {
        "records": rep["rows"],
        "fields": len(fields),
        "primary_key": list(schema.get("primaryKey") or []),
        "pk_unique": bool(pk.get("unique")),
        "exact_duplicates_dropped": int(meta.get("exact_duplicates_dropped")
                                        or (g2 or {}).get("exact_duplicates_dropped") or 0),
        "freshness": {"retrieved": retrieved, "source_updated": source_updated, "age_days": age,
                      "cadence_days": cadence, "stale": stale, "stale_reason": reason},
        "completeness": completeness,
        "type_conformance": type_conf,
        "code_validity": code_validity,
        "placeholders": placeholders,
        "always_empty": always_empty,
        "org_group_coverage": org,
        "score": score,
        "known_issues": [i["text"] for i in issues],
        # beyond ADS-1 section 8: what G8 and the 2026-11-09 audit also look at
        "exact_duplicates_after_drop": left,
    }
    if extra.orgs:  # the counts behind org_group_coverage (summed in the summary)
        entry["org_group_cells"] = {name: {"named": o["named"], "grouped": o["grouped"]} for name, o in extra.orgs.items()}
    if not pk.get("unique"):
        entry["pk_problem"] = pk.get("problem") or f"{pk['repeats']} repeats, {pk['empty']} empty"
    if dups.get("kept") and dups["count"]:
        entry["exact_duplicates_kept"] = dups["count"]
    if rep["ragged_rows"]["count"]:
        entry["ragged_rows"] = rep["ragged_rows"]["count"]
    if undeclared:
        entry["undeclared_placeholders"] = undeclared
    if extra.fffd:
        entry["replacement_characters"] = dict(sorted(extra.fffd.items()))
    text = extra.text_issues()
    if text:
        entry["text_issues"] = text
    undescribed = [f["name"] for f in fields if not str(f.get("description") or "").strip()]
    if undescribed:
        entry["fields_without_description"] = undescribed
    if schema_source != "schema.json":
        entry["schema_source"] = schema_source
    return entry


# ---------------------------------------------------------------------------------------------- the release

_G7_RE = re.compile(r"Gate G7: (pass|allowed|refused)\.")


def g7_result(dist: Path) -> "str | None":
    """The G7 result the release recorded in the "Schema changes" section of its CHANGELOG.md (written by
    tools/schema_diff.py changelog_lines): pass, allowed, or "no previous release"; None for a release without it."""
    try:
        text = (Path(dist) / "CHANGELOG.md").read_text(encoding="utf-8")
    except OSError:
        return None
    if "## Schema changes" not in text:
        return None
    m = _G7_RE.search(text)
    return m[1] if m else "no previous release"


def _org_summary(cells: list) -> dict:
    """ADS-1 section 6: the release-wide share of organisation cells (rows x organisation columns, with a name) whose
    <column>_org_group is filled."""
    named = sum(c["named"] for c in cells)
    grouped = sum(c["grouped"] for c in cells)
    return {"columns": len(cells), "cells_named": named, "cells_grouped": grouped,
            "coverage": _ratio(grouped, named) if named else None}


def audit(dist: Path, registry: dict = None, known: dict = None, progress=None) -> dict:
    """quality.json for a release folder (ADS-1 section 8), without the G8 block (see gate())."""
    dist = Path(dist)
    catalog = _read_json(dist / "catalog.json")
    if not isinstance(catalog, dict):
        raise FileNotFoundError(f"{dist / 'catalog.json'} is missing or unreadable")
    registry = load_registry() if registry is None else registry
    known = load_known_issues() if known is None else known
    g2doc = _read_json(dist / "g2.json") or {}
    release = catalog.get("release", "")
    release_time = _parse_time(release)
    datasets, missing = {}, []
    for meta in catalog.get("datasets", []):
        key = meta["key"]
        if not (dist / key / f"{key}.csv").exists():
            missing.append(key)
            continue
        if progress:
            progress(key)
        datasets[key] = audit_dataset(dist, meta, release_time, registry.get(key) or {}, known.get(key, []),
                                      (g2doc.get("datasets") or {}).get(key))
        cat_n = meta.get("records")
        if cat_n is not None and int(cat_n) != datasets[key]["records"]:
            datasets[key]["catalog_records"] = int(cat_n)
    gates = {}
    if g2doc.get("result"):
        gates["G2"] = g2doc["result"]
    g7 = g7_result(dist)
    if g7:
        gates["G7"] = g7
    overall = [d["score"]["overall"] for d in datasets.values()]
    cells = [c for d in datasets.values() for c in (d.get("org_group_cells") or {}).values()]
    version = catalog.get("version") or ""
    if not version:  # a catalog from before ADS-1: the generator names the software version
        m = re.search(r"(\d+\.\d+\.\d+)", str(catalog.get("generator", "")))
        version = f"{m[1]}+data.{release[:10]}" if m and release else ""
    return {
        "standard": STANDARD,
        "release": release,
        "version": version,
        "summary": {
            "datasets": len(datasets),
            "records": sum(d["records"] for d in datasets.values()),
            "gates": gates,
            "stale": sorted(k for k, d in datasets.items() if d["freshness"]["stale"]),
            "score_median": round(statistics.median(overall), 3) if overall else None,
            **({"org_group_coverage": _org_summary(cells)} if cells else {}),
        },
        "generated": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
        "generator": f"tools/quality_audit.py (airmed {__version__})",
        "datasets": datasets,
        "missing_csv": missing,
    }


def load_previous(path) -> dict:
    """A previous quality report: a quality.json file, or a release folder (its quality.json; when it has none, an
    audit of that folder made now, read-only). None when no path is given."""
    if not path:
        return None
    p = Path(path).expanduser()
    if p.is_dir():
        if (p / "quality.json").exists():
            p = p / "quality.json"
        else:
            return audit(p)
    doc = _read_json(p)
    if not isinstance(doc, dict) or "datasets" not in doc:
        raise ValueError(f"{p}: not a quality.json")
    return doc


def gate(report: dict, previous: dict = None, known: dict = None) -> dict:
    """G8 (ADS-1 section 7.2): {"result": pass|warn|fail, "previous", "blocking": [...], "warnings": [...],
    "accepted": [...]} (accepted = always-empty columns known_issues.json lists as left blank by the publisher)."""
    known = load_known_issues() if known is None else known
    blocking, warnings, accepted = [], [], []
    for key in report.get("missing_csv", []):
        blocking.append(f"{key}: listed in catalog.json but {key}/{key}.csv is missing")
    prev_sets = (previous or {}).get("datasets") or {}
    for key, d in report["datasets"].items():
        if d.get("exact_duplicates_after_drop", 0) > MAX_DUPLICATES_AFTER_DROP:
            blocking.append(f"{key}: {d['exact_duplicates_after_drop']:,} exact duplicate rows left after the "
                            f"release's drop (allowed: {MAX_DUPLICATES_AFTER_DROP})")
        blank_ok = {f for i in known.get(key, []) if i.get("kind") == "always_empty" for f in i.get("fields", [])}
        p = prev_sets.get(key)
        if previous is not None:
            for name in d["always_empty"]:
                if p is not None and name in (p.get("always_empty") or []):
                    continue
                before = (p or {}).get("completeness") or {}
                if p is None:
                    was = "is a new dataset"
                elif name not in before:
                    was = "is a new column"
                else:
                    was = f"had a value in {before[name]:.1%} of rows in the previous report"
                text = f"{key}.{name}: always empty in this release; it {was}"
                (accepted if name in blank_ok else blocking).append(text)
        if d["freshness"]["stale"]:
            warnings.append(f"{key}: stale ({d['freshness']['stale_reason']})")
        if "catalog_records" in d:
            warnings.append(f"{key}: the CSV has {d['records']:,} rows, catalog.json says {d['catalog_records']:,}")
        if not d.get("records"):
            warnings.append(f"{key}: the CSV has no rows")
        if p is None:
            continue
        before_text = p.get("text_issues") or {}
        for check, found in (d.get("text_issues") or {}).items():
            for name, e in found.items():
                if name not in (before_text.get(check) or {}):
                    warnings.append(f"{key}.{name}: {e['cells']:,} cells with {check.replace('_', ' ')}, none in the "
                                    f"previous report; e.g. {e['examples'][:2]}")
        for name, cv in d.get("code_validity", {}).items():
            before = ((p.get("code_validity") or {}).get(name) or {}).get("valid_ratio")
            now = cv.get("valid_ratio")
            if now is not None and before is not None and before - now > CODE_VALIDITY_DROP:
                warnings.append(f"{key}.{name}: code validity ({cv['vocabulary']}) fell from {before:.1%} to "
                                f"{cv['valid_ratio']:.1%} (more than {CODE_VALIDITY_DROP:.0%} points); e.g. "
                                f"{cv.get('examples_invalid', [])[:3]}")
        for name, cov in (d.get("org_group_coverage") or {}).items():
            before = (p.get("org_group_coverage") or {}).get(name)
            if before is not None and before - cov > ORG_COVERAGE_DROP:
                warnings.append(f"{key}.{name}: organisation-group coverage fell from {before:.1%} to {cov:.1%} "
                                f"(more than {ORG_COVERAGE_DROP:.0%} points)")
    if previous is None:
        warnings.append("no previous quality report given (--previous): the checks against the previous release "
                        "(new always-empty columns, code-validity and organisation-coverage drops) were not run")
    else:
        for key in sorted(set(prev_sets) - set(report["datasets"])):
            warnings.append(f"{key}: in the previous report but not in this release")
    return {"result": "fail" if blocking else ("warn" if warnings else "pass"),
            "previous": {"release": previous.get("release"), "version": previous.get("version")} if previous else None,
            "blocking": blocking, "warnings": warnings, "accepted": accepted}


THRESHOLDS = {
    "exact_duplicates_after_drop": {"max": MAX_DUPLICATES_AFTER_DROP, "effect": "blocking"},
    "new_always_empty_column": {"max": 0, "effect": "blocking",
                                "except": "columns listed in sources/known_issues.json as left blank by the publisher"},
    "code_validity_drop_points": {"max": round(CODE_VALIDITY_DROP * 100), "effect": "warning"},
    "org_group_coverage_drop_points": {"max": round(ORG_COVERAGE_DROP * 100), "effect": "warning"},
    "stale": {"rule": f"age at release > cadence - {MARGIN_DAYS} day, or a documented outage", "effect": "warning"},
    "new_text_issue": {"rule": "a field with mojibake, HTML entities or control characters that had none in the "
                               "previous report", "effect": "warning"},
}


def finish(report: dict, g8: dict) -> dict:
    """The report as written: the keys of ADS-1 section 8 first (standard, release, version, summary with G8 in
    summary.gates, datasets), then the G8 details, the thresholds and how the report was made."""
    report["summary"]["gates"]["G8"] = g8["result"]
    out = {k: report[k] for k in ("standard", "release", "version", "summary", "datasets")}
    out["g8"] = g8
    out["thresholds"] = THRESHOLDS
    out.update({k: v for k, v in report.items() if k not in out and k != "missing_csv"})
    return out


# ---------------------------------------------------------------------------------------------- quality.md

def _pct(x) -> str:
    return "n/a" if x is None else f"{x:.1%}"


def markdown(q: dict) -> str:
    s, g8 = q["summary"], q["g8"]
    lines = [
        "# Airmid Éireann: data quality report", "",
        f"Release {q['release']} · data version {q['version']} · standard {q['standard']}", "",
        "Generated by `tools/quality_audit.py` from the published files. The machine-readable report is "
        "`quality.json`; known source issues are listed in the repository's `sources/known_issues.json`.", "",
        "## Summary", "",
        f"- Datasets: {s['datasets']}; records: {s['records']:,}",
        "- Gates: " + (", ".join(f"{k} {v}" for k, v in s["gates"].items()) or "none recorded"),
        f"- Median overall score: {s['score_median']}",
        "- Stale datasets: " + (", ".join(f"`{k}`" for k in s["stale"]) or "none"),
        *([f"- Organisation groups: {s['org_group_coverage']['cells_grouped']:,} of "
           f"{s['org_group_coverage']['cells_named']:,} organisation cells have a group "
           f"({_pct(s['org_group_coverage']['coverage'])}) in {s['org_group_coverage']['columns']} columns"]
          if s.get("org_group_coverage") else []), "",
        f"## Gate G8: {g8['result']}", "",
    ]
    if g8.get("previous"):
        lines += [f"Compared with the previous report: release {g8['previous']['release']}, "
                  f"version {g8['previous']['version']}.", ""]
    for title, items in (("Blocking (the release must not be published)", g8["blocking"]),
                         ("Warnings", g8["warnings"]),
                         ("Accepted (known always-empty columns)", g8.get("accepted", []))):
        if items:
            lines += [f"**{title}**", ""] + [f"- {x}" for x in items] + [""]
    if not g8["blocking"] and not g8["warnings"]:
        lines += ["No blocking problems and no warnings.", ""]
    lines += [
        "## Thresholds", "",
        "| Check | Threshold | Effect |", "|---|---|---|",
        "| Exact duplicate rows left in a published CSV after the release's drop | more than "
        f"{MAX_DUPLICATES_AFTER_DROP} | blocks publishing (exit code 2) |",
        "| A column always empty that was not always empty in the previous report, or is new (except columns "
        "`sources/known_issues.json` lists as left blank by the publisher) | any | blocks publishing (exit code 2) |",
        f"| Code validity: share of a code field's values that match its pattern | drop of more than "
        f"{CODE_VALIDITY_DROP * 100:g} points | warning |",
        f"| Organisation-group coverage of a company column | drop of more than {ORG_COVERAGE_DROP * 100:g} points "
        "| warning |",
        f"| Stale: the data is older than its cadence minus {MARGIN_DAYS:g} day at release time, or a documented "
        "outage | any | warning |",
        "| A field with mojibake, HTML entities or control characters that had none in the previous report | any "
        "| warning |", "",
        "## Scores", "",
        "- **completeness**: mean over the dataset's own fields of the share of rows with a value (legacy "
        "placeholders such as \"Unknown\" count as missing).",
        "- **validity**: share of checked values that conform: non-missing cells of typed fields (type, format, "
        "minimum, maximum) and values of code fields (the field's schema pattern, or the ADS-1 pattern of its "
        "vocabulary; never a lookup in a code list).",
        "- **uniqueness**: 1 minus (primary-key repeats, empty keys and exact duplicate rows left) per record.",
        "- **timeliness**: 1 when the data is no older than its cadence at release time, else cadence / age.",
        "- **overall**: the mean of the four.", "",
        "## Datasets", "",
        "| Dataset | Records | Key unique | Duplicates dropped | Completeness | Validity | Uniqueness | Timeliness "
        "| Overall |", "|---|---|---|---|---|---|---|---|---|",
    ]
    for key, d in q["datasets"].items():
        sc = d["score"]
        lines.append(f"| `{key}` | {d['records']:,} | {'yes' if d['pk_unique'] else 'no'} | "
                     f"{d['exact_duplicates_dropped']} | {sc['completeness']} | {sc['validity']} | {sc['uniqueness']} "
                     f"| {sc['timeliness']} | {sc['overall']} |")
    lines += ["", "## Details", ""]
    for key, d in q["datasets"].items():
        notes = []
        if d["always_empty"]:
            notes.append("Always empty: " + ", ".join(f"`{n}`" for n in d["always_empty"]))
        for name, ph in d["placeholders"].items():
            vals = ", ".join(f"\"{v}\" ({c:,})" for v, c in ph.items() if v != "until")
            notes.append(f"Legacy placeholders read as missing in `{name}`: {vals}"
                         + (f" (to be removed by {ph['until']})" if ph.get("until") else ""))
        for name, ph in d.get("undeclared_placeholders", {}).items():
            notes.append(f"Placeholder words not declared in the schema in `{name}`: "
                         + ", ".join(f"\"{v}\" ({c:,})" for v, c in ph.items()))
        for name, cv in d["code_validity"].items():
            if cv["valid_ratio"] is not None and cv["valid_ratio"] < 1:
                notes.append(f"Codes not matching their pattern in `{name}` ({cv['vocabulary']}): "
                             f"{_pct(cv['valid_ratio'])} valid of {cv['checked']:,}; e.g. {cv['examples_invalid'][:3]}")
        for name, tc in d["type_conformance"].items():
            if tc["errors"]:
                notes.append(f"Values not of the declared type in `{name}` ({tc['declared']}): {tc['errors']:,}; "
                             f"e.g. {tc.get('examples', [])[:3]}")
        if not d["pk_unique"]:
            notes.append(f"Primary key {d['primary_key']} does not hold: {d.get('pk_problem', '')}")
        for name, n in d.get("replacement_characters", {}).items():
            notes.append(f"Cells with U+FFFD (a character lost at the source) in `{name}`: {n:,}")
        for check, found in d.get("text_issues", {}).items():
            for name, e in found.items():
                notes.append(f"Cells with {check.replace('_', ' ')} in `{name}`: {e['cells']:,}; e.g. "
                             f"{e['examples'][:2]}")
        if d.get("ragged_rows"):
            notes.append(f"Rows with the wrong number of cells: {d['ragged_rows']:,}")
        if d.get("fields_without_description"):
            notes.append("Fields without a description: " + ", ".join(f"`{n}`" for n in d["fields_without_description"]))
        if d["freshness"]["stale"]:
            notes.append(f"Stale: {d['freshness']['stale_reason']}")
        notes += [f"Known issue: {t}" for t in d["known_issues"]]
        if notes:
            lines += [f"### `{key}`", ""] + [f"- {x}" for x in notes] + [""]
    return "\n".join(lines)


# ---------------------------------------------------------------------------------------------- command line

def write(q: dict, out: Path) -> None:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "quality.json").write_text(json.dumps(q, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    (out / "quality.md").write_text(markdown(q), encoding="utf-8")


QUALITY_FILE = "quality.json"


def stamp_catalog(dist: Path, q: dict) -> int:
    """ADS-1 section 2.1: catalog.json gets each dataset's summary score ("quality": the overall score of
    quality.json, 0..1) and, at the top, "quality_url" (the report next to it). Written in the format release.py
    uses (indent 1, no trailing newline). Returns the number of datasets stamped."""
    path = Path(dist) / "catalog.json"
    catalog = json.loads(path.read_text(encoding="utf-8"))
    n = 0
    for d in catalog.get("datasets", []):
        entry = q["datasets"].get(d.get("key"))
        if entry is not None:
            d["quality"] = entry["score"]["overall"]
            n += 1
    root_package = catalog.get("datapackage_url") or ""  # <base>datapackage.json (release.py)
    if "/" in root_package:
        catalog["quality_url"] = root_package.rsplit("/", 1)[0] + "/" + QUALITY_FILE
    path.write_text(json.dumps(catalog, ensure_ascii=False, indent=1), encoding="utf-8")
    return n


def run(dist, previous=None, out=None, progress=None) -> tuple:
    """Audit `dist`, apply G8 against `previous` (a path or None), write quality.json and quality.md into `out` (the
    release folder when not given). Written into the release folder, the scores also go into its catalog.json
    (stamp_catalog). Returns (report, exit code: 0 pass or warnings, 2 blocking)."""
    known = load_known_issues()
    report = audit(Path(dist), known=known, progress=progress)
    prev = load_previous(previous)
    g8 = gate(report, prev, known)
    q = finish(report, g8)
    write(q, Path(out) if out else Path(dist))
    if not out or Path(out).resolve() == Path(dist).resolve():
        stamp_catalog(Path(dist), q)
    return q, (2 if g8["blocking"] else 0)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dist", required=True, help="release folder (e.g. dist/v1)")
    ap.add_argument("--previous", help="previous quality.json, or the previous release folder")
    ap.add_argument("--out", help="write quality.json and quality.md here instead of into --dist")
    ap.add_argument("--quiet", action="store_true", help="no progress lines")
    a = ap.parse_args(argv)
    if not (Path(a.dist) / "catalog.json").exists():
        print(f"error: {a.dist}/catalog.json not found", file=sys.stderr)
        return 1
    def progress(key):
        print(f"..    {key}", flush=True)
    try:
        q, code = run(a.dist, a.previous, a.out, progress=None if a.quiet else progress)
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    s, g8 = q["summary"], q["g8"]
    print(f"{'ok  ' if code == 0 else 'FAIL'}  quality: {s['datasets']} datasets, {s['records']:,} records, "
          f"median score {s['score_median']}, G8 {g8['result']} -> {Path(a.out or a.dist) / 'quality.json'}")
    for x in g8["blocking"]:
        print(f"block {x}")
    for x in g8["warnings"]:
        print(f"warn  {x}")
    return code


if __name__ == "__main__":
    sys.exit(main())
