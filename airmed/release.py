"""Build a publishable release folder from collected datasets.

    python -m airmed run all --out out
    python -m airmed release --src out --dist dist/v1

The release folder holds, per dataset, the CSV, the JSON, its datapackage.json (Frictionless Data Package v2) and its
schema.json (Table Schema v2, typed, from sources/schemas/<key>.json), plus:
  catalog.json        machine-readable index of every dataset (this is the simple API)
  datapackage.json    Data Package v2 for the whole release: one table resource per dataset CSV
  g2.json             the G2 gate summary: per dataset, rows, exact duplicates dropped, type and key errors, placeholders
  data_dictionary.csv every field of every dataset, one row per field (airmed/docs_out.py, as are the next four)
  DATA_DICTIONARY.md  every field of every dataset, described (kept for existing links)
  README.md           the release card: how to use and cite the release, every licence condition
  llms.txt            a short guide to the folder for language-model agents
  <key>/README.md and <key>/dictionary.csv   the dataset card and its fields
  CHANGELOG.md        record counts compared with the previous release, then the schema changes (gate G7)
  provenance.json     per dataset: source, collection time, collector code, changes made (tools/provenance.py)
  org_groups/         only with the option org_groups (ADS-1 section 6): the organisation crosswalk as a dataset,
                      org_groups.csv (the groups) and aliases.csv, from sources/org_groups/ (airmed/orgs.py)

After the release, the weekly run (tools/weekly.sh, ADS-1 section 7.2) adds, in this order: links/ (tools/
link_medicines.py), croissant.json and <key>/croissant.json (tools/croissant.py), quality.json and quality.md with
gate G8 (tools/quality_audit.py; exit 2 = do not publish; it also writes each dataset's score into catalog.json as
"quality"), the cards again with this release's quality findings
(python -m airmed.docs_out), then dcat.jsonld and dcat.ttl (tools/dcat.py, last: it gives the byte size of each
croissant.json it links and links quality.json).

ADS-1 steps (Airmid Data Standard v1, sections 4.3 and 7.2):
  - exact duplicate rows (every cell equal) are dropped, first copy kept, from the CSV and the JSON copy alike, and
    counted (catalog.json, the dataset's datapackage.json and g2.json); a schema with x_keep_exact_duplicates keeps
    them (identical rows that are distinct records);
  - a dataset without a natural key ("x_primary_key": "airmid_row_id") gets the content-derived airmid_row_id as
    its last column (CSV) and last key (JSON records);
  - G2: every CSV is checked against its schema (airmed.schema.validate_table). Type errors (type, format,
    required, minimum, maximum, ragged rows, list items that contain the delimiter), primary-key repeats/blanks or
    new placeholders (text cells such as "N/A" or "Unknown" that the schema does not declare, ADS-1 section 3) in
    more than G2_MAX_ERROR_RATIO of a dataset's rows refuse the release; fewer are warnings in g2.json. Pattern
    misses are reported, never refused (ADS-1 section 5.1: code-pattern conformance is a validity ratio);
  - datapackage.json and schema.json of every dataset are written again from the current registry and schema, so a
    licence or schema fix reaches the release without collecting again; catalog.json gives the sha256 of each
    schema.json (schema_sha256) next to the hashes of the data files;
  - G7: the schemas are compared with the release being replaced (tools/schema_diff.py): a removed, renamed or
    incompatibly retyped field or a primary-key change refuses the release unless the MAJOR version went up;
    additions are listed in CHANGELOG.md;
  - organisation groups (ADS-1 section 6), only when build() gets org_groups=True (`release --org-groups`; publishing
    the org_groups dataset needs the owner's go): sources/org_groups/ is checked first (orgs.crosswalk_problems; a
    problem refuses the release), then every dataset whose schema marks columns "x_entity": "organisation" gets
    <column>_org_group after them at the end of the CSV and JSON records (after airmid_row_id), filled by an exact
    match of the normalised name with an alias (never fuzzy; withheld and person-looking names never get a group; a
    list column gets the list of groups of its items). The source columns are unchanged. The org_groups dataset is
    released next to the others, and the root datapackage.json declares foreign keys from each string
    <column>_org_group (and from aliases.csv) to org_groups.org_group_id. Without the option nothing changes.

Safety: the release is refused if any approved source is missing, if a dataset fails its privacy re-check, if a
dataset's CSV and JSON copies disagree (row count, or any value of any row: the JSON copy must hold the CSV's rows in
the same order, so that the duplicate drop removes the same rows from both), if G2 fails, or if a dataset shrank by
more than MAX_SHRINK compared with the previous catalog (usually a broken download, not news). Sources on hold
(registry status "pending") are left out, even if an older copy is still in the source folder.

Licences: there is no single licence for the release. Each dataset carries its own source's licence, attribution and
licence notes, refreshed from the current registry at release time (so a licence correction reaches every copy
without waiting for the next collection).
"""

import csv
import datetime as dt
import hashlib
import json
import shutil
from pathlib import Path

from . import __version__
from .collectors import ALL
from .docs_out import write_docs
from .output import (CONTRIBUTOR_TITLE, DATAPACKAGE_PROFILE, HOMEPAGE, data_version, datapackage,
                     licence_entry, licence_metadata, licence_tokens, source_file_date, write_json)
from . import orgs
from .output import _cell
from .privacy import EMAIL_RE, PHONE_RE
from .registry import approved_source, held_sources, licence_refs, load_registry
from .schema import (ROW_ID, copies_disagree, exact_duplicate_rows, json_list_problems, load_schema, public_schema,
                     row_ids, temporal, validate_table)

LICENCE_SUMMARY = ("Multiple licences: each dataset keeps the licence of its source (see its datapackage.json and "
                   "catalog.json); they are not all CC BY 4.0.")
RELEASE_DESCRIPTION = ("Open datasets on medicines, clinical trials, approvals, shortages and the pharma industry, "
                       "collected by Priya Life Science from official public sources.")
RELEASE_TITLE = "Airmid Éireann: Ireland's Open Pharma Data Project"
RELEASE_KEYWORDS = ["open data", "pharmaceuticals", "clinical trials", "Ireland"]  # as in citation.ris
CONCEPT_DOI = "10.5281/zenodo.23336432"  # all versions on Zenodo (README, CITATION.cff): the root package id
STANDARD = "ADS-1"

BASE_URL = "https://priyalifescience.com/opendata/airmid/v1/"
MAX_SHRINK = 0.20
G2_MAX_ERROR_RATIO = 0.001  # ADS-1 section 7.2: above 0.1% of a dataset's rows the release is refused


class ReleaseRefused(Exception):
    pass


def _tool(name: str):
    """A module of the repository's tools/ folder: release steps kept out of the runtime package (the G7 schema diff,
    provenance). The release runs from the repository, so a missing file refuses it rather than skip a gate."""
    import importlib.util
    path = Path(__file__).resolve().parent.parent / "tools" / f"{name}.py"
    if not path.exists():
        raise ReleaseRefused(f"{path} not found (the release runs from the repository: tools/ holds gate G7)")
    spec = importlib.util.spec_from_file_location(f"_airmid_tools_{name}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# Served with the files on the website: static only, no site rewrites, no directory listing, readable by other apps.
HTACCESS = """# Static open-data files (Airmid Éireann release)
RewriteEngine Off
Options -Indexes
DirectoryIndex index.html
AddType text/csv .csv
AddType text/markdown .md
AddType application/x-bibtex .bib
AddType application/x-research-info-systems .ris
AddType application/ld+json .jsonld
AddType text/turtle .ttl
AddType text/plain .txt
AddCharset utf-8 .csv .json .md .html .bib .ris .jsonld .ttl .txt
<IfModule mod_headers.c>
  Header set Access-Control-Allow-Origin "*"
  Header set Cache-Control "public, max-age=3600"
  Header set X-Content-Type-Options "nosniff"
</IfModule>
"""


def _index_html(datasets: list, now: str) -> str:
    """A plain, script-free page listing the release for people who open the folder in a browser."""
    import html
    rows = "".join(
        f'<tr><td><b>{html.escape(d["title"])}</b><br><small>{html.escape(d["attribution"])}</small></td>'
        f'<td>{d["records"]:,}</td>'
        f'<td><a href="{d["key"]}/{d["key"]}.csv">CSV</a> · <a href="{d["key"]}/{d["key"]}.json">JSON</a> · '
        f'<a href="{d["key"]}/datapackage.json">datapackage</a> · <a href="{d["key"]}/schema.json">schema</a></td>'
        f'<td><a href="{html.escape(d["licence_url"])}">{html.escape(d["licence"])}</a></td>'
        f'<td><a href="{html.escape(d.get("browse_url", ""))}">Browse</a></td></tr>'
        for d in datasets)
    return (
        '<!doctype html><html lang="en-IE"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>Airmid Éireann open data, v1</title><link rel="canonical" href="https://priyalifescience.com/airmed">'
        '<style>body{font:15px/1.6 system-ui,sans-serif;max-width:1100px;margin:40px auto;padding:0 16px;color:#0B3D1E;background:#F1F3EE}'
        'table{width:100%;border-collapse:collapse}td,th{padding:10px;border-bottom:1px dashed #9bb3a2;text-align:left;vertical-align:top}'
        'a{color:#1F6B35}small{color:#4a6b55}</style></head><body>'
        f'<h1>Airmid Éireann · open data v1</h1><p>Release {html.escape(now)}. Machine-readable index: '
        '<a href="catalog.json">catalog.json</a> · <a href="datapackage.json">datapackage.json</a> · '
        '<a href="DATA_DICTIONARY.md">data dictionary</a> · '
        '<a href="CHANGELOG.md">changelog</a> · <a href="https://priyalifescience.com/airmed">about the project</a> · '
        'cite: <a href="citation.bib">BibTeX</a> · <a href="citation.ris">RIS</a></p>'
        f'<p>{html.escape(LICENCE_SUMMARY)} Some carry extra conditions or disclaimers (see the README and each '
        'datapackage.json). Credit the source and “Airmid Éireann, Priya Life Science”. Not medical advice.</p>'
        f'<table><tr><th>Dataset</th><th>Records</th><th>Files</th><th>Licence</th><th>On the website</th></tr>{rows}</table></body></html>')


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _recheck(records: list, key: str) -> None:
    """Second, independent privacy pass over what is about to be published."""
    for r in records:
        for k, v in r.items():
            for s in (v if isinstance(v, list) else [v]):
                if isinstance(s, str) and (EMAIL_RE.search(s) or (not s.startswith("http") and PHONE_RE.search(s))):
                    raise ReleaseRefused(f"{key}.{k}: contact-like value found at release time")


def _read_csv(path: Path) -> tuple:
    """(header, rows) of a CSV written by output.write_dataset."""
    limit = csv.field_size_limit()
    csv.field_size_limit(max(limit, 2 ** 31 - 1))  # the writer has no cell limit, so the reader must not have one
    try:
        with open(path, encoding="utf-8", newline="") as f:
            reader = csv.reader(f)
            header = next(reader, [])
            rows = list(reader)
    finally:
        csv.field_size_limit(limit)
    return header, rows


def _write_csv(path: Path, header: list, rows, extra=None) -> None:
    """Write a table with the dialect output.write_dataset uses (csv.writer defaults = CSV_DIALECT). `extra` =
    (name, values) appends one column, a list of such pairs appends several in that order."""
    if extra is not None and isinstance(extra, tuple):
        extra = [extra]
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        if not extra:
            w.writerow(header)
            w.writerows(rows)
        else:
            w.writerow(list(header) + [name for name, _ in extra])
            w.writerows(list(row) + list(cells) for row, cells in zip(rows, zip(*(v for _, v in extra))))


def _rows(n: int) -> str:
    return f"{n:,} {'row' if n == 1 else 'rows'}"


def _placeholder_text(undeclared: dict, limit: int = 5) -> str:
    """Undeclared placeholders as people read them: 'recall_number: "N/A" in 1 row; ...'."""
    return "; ".join(f"{name}: " + ", ".join(f'"{v}" in {_rows(c)}' for v, c in vals.items())
                     for name, vals in list(undeclared.items())[:limit])


def _example_text(fields: dict, limit: int = 5) -> str:
    parts = []
    for name, e in list(fields.items())[:limit]:
        ex = e["examples"][0] if e.get("examples") else {}
        parts.append(f"{name} {e['errors']}" + (f" ({ex.get('reason')}: {ex.get('value')!r}, row {ex.get('row')})" if ex else ""))
    return ", ".join(parts)


def g2_check(key: str, schema: dict, header, rows, records=None, max_ratio: float = G2_MAX_ERROR_RATIO,
             dropped: int = 0) -> dict:
    """Gate G2 (ADS-1 section 7.2) for one dataset: validate_table on its CSV rows (after the exact-duplicate drop)
    and, when `records` (the JSON copy's records, same rows) is given, the list-item check on them.

    Refused (ReleaseRefused): columns that differ from the schema, a ragged row, a primary key that is not declared
    or not in the header, and type errors, primary-key repeats/blanks or new placeholders in more than `max_ratio`
    of the rows (type errors = rows with a type, format, required, minimum or maximum error, plus list cells whose
    items contain the delimiter; new placeholders = rows with a text cell that is a placeholder word such as "N/A",
    "-" or "Unknown" which its field declares neither as missing nor in x_missing_meaning, ADS-1 section 3: "the gate
    refuses new ones"). Below that they are warnings. Pattern misses and natural-key repeats are warnings only.

    Returns the summary written to g2.json: rows, exact_duplicates_dropped, exact_duplicates_kept, type_error_rows,
    pattern_error_rows, undeclared_placeholder_rows, primary_key, natural_key (when declared), fields_with_errors,
    list_delimiter_unsafe, placeholders (declared legacy placeholder values read as missing, per field),
    undeclared_placeholders (per field), result ("pass" or "warn") and warnings."""
    rep = validate_table(schema, header, rows)
    n = rep["rows"]
    refuse = []
    if not rep["header_ok"]:
        refuse.append(f"columns differ from the schema ({rep['header_problems']})")
    if rep["ragged_rows"]["count"]:
        refuse.append(f"{rep['ragged_rows']['count']} rows have the wrong number of cells "
                      f"(e.g. {rep['ragged_rows']['examples'][:3]})")
    lists = json_list_problems(schema, records) if records is not None else rep["list_delimiter_unsafe"]
    list_cells = sum(v["cells"] for v in lists.values())
    type_rows = rep["rows_with_type_errors"] + list_cells
    pk = rep["pk"]
    pk_bad = pk["repeats"] + pk["empty"]
    if pk.get("problem"):
        refuse.append(f"primary key: {pk['problem']}")
    with_errors = {name: {k: e[k] for k in ("type", "errors", "by_reason", "examples") if k in e}
                   for name, e in rep["fields"].items() if e.get("errors")}
    type_fields = {name: e for name, e in with_errors.items() if set(e.get("by_reason", {})) - {"pattern"}}
    limit = max_ratio * n
    share = f"more than {max_ratio:.1%} of {n:,} rows"
    if type_rows > limit:
        detail = _example_text(type_fields) if type_fields else ""
        if list_cells:
            detail += (", " if detail else "") + f"list items containing ';' in {sorted(lists)}"
        refuse.append(f"{_rows(type_rows)} with type errors ({share}): {detail}")
    if pk_bad > limit:
        refuse.append(f"primary key {pk['fields']}: {pk['repeats']:,} repeats and {pk['empty']:,} empty ({share}; "
                      f"e.g. {pk['examples'][:2]})")
    undeclared = {name: e["undeclared_placeholders"] for name, e in rep["fields"].items()
                  if e.get("undeclared_placeholders")}
    ph_rows = rep["rows_with_undeclared_placeholders"]
    ph_text = _placeholder_text(undeclared)
    if ph_rows > limit:
        refuse.append(f"{_rows(ph_rows)} with new placeholders ({share}; declare a legacy placeholder as field "
                      f"missingValues, a real code in x_missing_meaning): {ph_text}")
    if refuse:
        raise ReleaseRefused(f"{key}: G2: " + "; ".join(refuse))
    warnings = []
    if type_rows:
        warnings.append(f"{_rows(type_rows)} with type errors (at most {max_ratio:.1%} of {n:,} rows): "
                        + (_example_text(type_fields) or f"list items containing ';' in {sorted(lists)}"))
    if pk_bad:
        warnings.append(f"primary key {pk['fields']}: {pk['repeats']:,} repeats and {pk['empty']:,} empty "
                        f"(at most {max_ratio:.1%} of {n:,} rows)")
    if ph_rows:
        warnings.append(f"{_rows(ph_rows)} with new placeholders not declared in the schema (at most "
                        f"{max_ratio:.1%} of {n:,} rows): {ph_text}")
    if rep["rows_with_pattern_errors"]:
        pattern_fields = {name: e for name, e in with_errors.items() if "pattern" in e.get("by_reason", {})}
        warnings.append(f"{_rows(rep['rows_with_pattern_errors'])} with a pattern miss (reported, not refused): "
                        + _example_text(pattern_fields))
    nk = rep.get("natural_key")
    if nk and not nk["unique"]:
        warnings.append(f"natural key {nk['fields']} is not unique ({nk.get('repeats', 0):,} repeats"
                        + (f"; {nk['problem']}" if nk.get("problem") else "") + ")")
    kept = rep["exact_duplicates"]["count"] if rep["exact_duplicates"].get("kept") else 0
    summary = {
        "rows": n,
        "exact_duplicates_dropped": dropped,
        "exact_duplicates_kept": kept,
        "type_error_rows": type_rows,
        "pattern_error_rows": rep["rows_with_pattern_errors"],
        "undeclared_placeholder_rows": ph_rows,
        "primary_key": {k: pk[k] for k in ("fields", "content_derived", "unique", "repeats", "empty", "examples")},
    }
    if nk:
        summary["natural_key"] = {k: nk[k] for k in ("fields", "unique", "repeats", "examples") if k in nk}
    summary["fields_with_errors"] = with_errors
    summary["list_delimiter_unsafe"] = lists
    summary["placeholders"] = {name: e["placeholders"] for name, e in rep["fields"].items() if e.get("placeholders")}
    summary["undeclared_placeholders"] = undeclared
    summary["result"] = "warn" if warnings else "pass"
    summary["warnings"] = warnings
    return summary


def _catalog_field(f: dict) -> dict:
    """A field as catalog.json lists it: name and description (as before ADS-1), then type, format, unit, currency
    and vocabulary from the schema."""
    out = {"name": f["name"], "description": f.get("description", ""), "type": f.get("type", "string")}
    for src, dst in (("format", "format"), ("x_unit", "unit"), ("x_currency", "currency"), ("x_vocabulary", "vocabulary")):
        if f.get(src):
            out[dst] = f[src]
    return out


def _root_package(datasets: list, resources: list, version: str, now: str, refs: dict) -> dict:
    """Data Package v2 for the whole release (ADS-1 section 2.1): one table resource per dataset CSV, each with its
    own licences and source; the package lists every licence used."""
    licenses, seen = [], set()
    for d in datasets:
        for token in licence_tokens(d["licence_id"]):
            if token not in seen:
                seen.add(token)
                licenses.append(licence_entry(token, refs))
    return {
        "$schema": DATAPACKAGE_PROFILE,
        "name": "airmid-eireann",
        "id": f"https://doi.org/{CONCEPT_DOI}",
        "title": RELEASE_TITLE,
        "description": f"{RELEASE_DESCRIPTION} {LICENCE_SUMMARY} Credit the source and Airmid Éireann. Not medical advice.",
        "version": version,
        "created": now,
        "homepage": HOMEPAGE,
        "keywords": list(RELEASE_KEYWORDS),
        "licenses": licenses,
        "contributors": [{"title": CONTRIBUTOR_TITLE, "path": HOMEPAGE, "roles": ["publisher", "dataCurator"]}],
        "resources": resources,
    }


def _org_groups_dataset(staged: Path, org_dir, registry: dict, refs: dict, version: str, now: str, base_url: str,
                        schema_dir, max_error_ratio: float) -> tuple:
    """Write staged/org_groups/ (ADS-1 section 6.2): org_groups.csv (groups.csv as curated), org_groups.json, aliases.csv,
    schema.json, aliases.schema.json and datapackage.json. Returns (catalog entry, root resources, G2 summary)."""
    key = orgs.ORG_KEY
    source = registry.get(key)
    if not source or source.get("status") != orgs.DERIVED_STATUS:
        raise ReleaseRefused(f"{key}: no registry entry with status {orgs.DERIVED_STATUS!r}")
    org_dir = Path(org_dir or orgs.ORG_DIR)
    out = staged / key
    out.mkdir()
    built = {}
    if (org_dir / "build.json").exists():
        built = json.loads((org_dir / "build.json").read_text(encoding="utf-8"))
    retrieved = built.get("built") or now[:10]
    schema = load_schema(key, schema_dir, registry)
    header, rows = _read_csv(org_dir / "groups.csv")
    g2 = g2_check(key, schema, header, rows, None, max_error_ratio)
    a_header, a_rows = _read_csv(org_dir / "aliases.csv")
    g2_check(f"{key}/aliases.csv", orgs.ALIAS_SCHEMA, a_header, a_rows, None, max_error_ratio)
    shutil.copyfile(org_dir / "groups.csv", out / f"{key}.csv")
    shutil.copyfile(org_dir / "aliases.csv", out / "aliases.csv")
    records = [dict(zip(header, r)) for r in rows]
    lic = licence_metadata(source, retrieved, refs)
    with open(out / f"{key}.json", "w", encoding="utf-8") as f:
        json.dump({"source": source["name"], "attribution": lic["attribution"], "licence": source["licence"],
                   "retrieved": retrieved, "count": len(records), "records": records}, f, ensure_ascii=False,
                  separators=(",", ":"))
    pub = public_schema(key, schema_dir=schema_dir, sources=registry)
    write_json(out / "schema.json", pub)
    write_json(out / "aliases.schema.json", orgs.ALIAS_SCHEMA)
    pkg = datapackage(key, source, out, lic, version=version, created=retrieved,
                      airmed={"records": len(records), "aliases": len(a_rows), "values_blanked_by_privacy_guard": 0,
                              "blanked_by_field": {}, "exact_duplicates_dropped": 0})
    from .output import table_resource
    alias_res = table_resource("org-groups-aliases-csv", "aliases.csv", out / "aliases.csv", "aliases.schema.json")
    pkg["resources"].append(alias_res)
    with open(out / "datapackage.json", "w", encoding="utf-8") as f:
        json.dump(pkg, f, ensure_ascii=False, indent=1)
    csv_res = pkg["resources"][0]
    common = {"sources": pkg["sources"], "licenses": lic["licenses"]}
    resources = [
        {"name": "org-groups", "type": "table", "path": f"{key}/{key}.csv", "title": source["name"],
         **{k: csv_res[k] for k in ("format", "mediatype", "encoding", "dialect", "bytes", "hash")},
         "schema": f"{key}/schema.json", **common},
        {"name": "org-groups-aliases", "type": "table", "path": f"{key}/aliases.csv",
         "title": "Organisation groups: normalised names (aliases) and the group each belongs to",
         **{k: alias_res[k] for k in ("format", "mediatype", "encoding", "dialect", "bytes", "hash")},
         "schema": dict(orgs.ALIAS_SCHEMA, foreignKeys=[{"fields": ["org_group_id"], "reference": {
             "resource": "org-groups", "fields": ["org_group_id"]}}]), **common},
    ]
    entry = {
        "key": key, "title": source["name"], "publisher": source["publisher"], "licence": source["licence"],
        "licence_url": source["licence_url"], "attribution": lic["attribution"], "licence_notes": lic["licence_notes"],
        "source_endpoint": source["endpoint"], "browse_url": source.get("browse_url", "https://priyalifescience.com/airmed"),
        "records": len(records), "retrieved": retrieved,
        "fields": [_catalog_field(f) for f in pub["fields"]],
        "files": [{"format": fmt, "url": f"{base_url}{key}/{name}", "sha256": _sha(out / name), "bytes": (out / name).stat().st_size}
                  for fmt, name in (("csv", f"{key}.csv"), ("json", f"{key}.json"), ("datapackage", "datapackage.json"),
                                    ("csv", "aliases.csv"))],
        "version": version, "schema_url": f"{base_url}{key}/schema.json", "schema_sha256": _sha(out / "schema.json"),
        "card_url": f"{base_url}{key}/README.md", "dictionary_url": f"{base_url}{key}/dictionary.csv",
        "croissant_url": f"{base_url}{key}/croissant.json", "primary_key": pub.get("primaryKey", []),
        "field_count": len(pub["fields"]), "exact_duplicates_dropped": 0, "licence_id": source.get("licence_id", ""),
        "keywords": list(source.get("keywords") or []), "spatial": list(source.get("spatial") or []),
        "first_released": source.get("first_released") or now[:10],
        "aliases": len(a_rows),
    }
    return entry, resources, g2


def build(src: Path, dist: Path, base_url: str = BASE_URL, schema_dir: Path = None,
          max_error_ratio: float = G2_MAX_ERROR_RATIO, org_groups: bool = False, org_dir: Path = None) -> dict:
    """org_groups=True adds the organisation-group columns and the org_groups dataset (ADS-1 section 6; see the
    module docstring); org_dir = the crosswalk folder (default sources/org_groups/)."""
    src, dist = Path(src), Path(dist)
    matcher = None
    if org_groups:
        problems = orgs.crosswalk_problems(org_dir)
        if problems:
            raise ReleaseRefused(f"{orgs.ORG_KEY}: crosswalk problems: " + "; ".join(problems[:10]))
        matcher = orgs.Matcher(orgs.load_aliases(org_dir))
    org_cells = {}
    previous = {}
    old_cat = dist / "catalog.json"
    if old_cat.exists():
        previous = {d["key"]: d for d in json.loads(old_cat.read_text(encoding="utf-8")).get("datasets", [])}

    staged = dist.with_name(dist.name + ".staging")
    if staged.exists():
        shutil.rmtree(staged)
    staged.mkdir(parents=True)
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()
    version = data_version(now)
    datasets, changes, resources, g2 = [], [], [], {}
    held = held_sources()
    registry = load_registry()
    refs = licence_refs()

    for key, mod in ALL.items():
        if key in held:  # licence awaiting confirmation: never released, even from an older copy in src
            continue
        source = approved_source(key, schema_dir=schema_dir)
        folder = src / key
        files = [folder / f"{key}.csv", folder / f"{key}.json", folder / "datapackage.json"]
        if not all(f.exists() for f in files):
            raise ReleaseRefused(f"{key}: not collected (run `python -m airmed run all` first)")
        payload = json.loads(files[1].read_text(encoding="utf-8"))
        records = payload["records"]
        _recheck(records, key)
        header, rows = _read_csv(files[0])
        if header != list(mod.FIELDS):
            raise ReleaseRefused(f"{key}: CSV columns {header} differ from the collector's fields {list(mod.FIELDS)}")
        if len(rows) != len(records):
            raise ReleaseRefused(f"{key}: the CSV has {len(rows)} rows but the JSON copy {len(records)} records")
        diff = copies_disagree(header, rows, records)  # same rows, same order: the drop below goes by position
        if diff:
            raise ReleaseRefused(f"{key}: the CSV and the JSON copy disagree at row {diff['row']}"
                                 + (f", field {diff['field']}" if diff["field"] else "")
                                 + f" (CSV {diff['csv']!r}, JSON copy {diff['json']!r})")
        schema = load_schema(key, schema_dir, registry)  # with the internal x_ rules (keys, duplicates, row ids)

        # ADS-1 section 4.3: exact duplicate rows are dropped (first copy kept) unless the schema keeps them
        drop = [] if schema.get("x_keep_exact_duplicates") else exact_duplicate_rows(header, rows)
        if drop:
            gone = set(drop)
            rows = [r for i, r in enumerate(rows) if i not in gone]
            records = [r for i, r in enumerate(records) if i not in gone]
        n = len(records)
        if key in previous and previous[key]["records"] and n < previous[key]["records"] * (1 - MAX_SHRINK):
            raise ReleaseRefused(f"{key}: {n} records, down from {previous[key]['records']} (more than {int(MAX_SHRINK*100)}% smaller)")
        g2[key] = g2_check(key, schema, header, rows, records, max_error_ratio, dropped=len(drop))
        # ADS-1 section 5.3 (dct:temporal): the earliest and latest value of the date-like fields, leaving out values
        # after the release day (expiry dates, deadlines and typos are not the period the data covers)
        span = temporal(schema, header, rows, until=now[:10])

        out = staged / key
        out.mkdir()
        derived = schema.get("x_primary_key") == ROW_ID
        extra = []  # release-time columns, in order: airmid_row_id, then <column>_org_group
        if derived:  # no natural key: the content-derived airmid_row_id becomes the last column
            ids = list(row_ids(schema, header, rows))
            extra.append((ROW_ID, ids))
            for r, rid in zip(records, ids):
                r[ROW_ID] = rid
        org_cols = orgs.org_columns(schema) if matcher else {}
        group_fields = [orgs.group_field(c, is_list) for c, is_list in org_cols.items()]
        if org_cols:  # ADS-1 section 6.3: <column>_org_group after the dataset's columns (the source names unchanged)
            values = orgs.apply(records, org_cols, matcher=matcher)
            counts = org_cells.setdefault(key, {})
            for c in org_cols:
                name = c + orgs.SUFFIX
                col = [v[name] for v in values]
                extra.append((name, [_cell(x) for x in col]))
                for r, x in zip(records, col):
                    r[name] = x
                named = sum(1 for r in records if any(str(i).strip() for i in orgs._items(r.get(c))))
                counts[c] = {"named": named, "grouped": sum(1 for x in col if x)}
        if extra:
            _write_csv(out / f"{key}.csv", header, rows, extra)
        elif drop:
            _write_csv(out / f"{key}.csv", header, rows)
        else:
            shutil.copy2(files[0], out / f"{key}.csv")  # unchanged: byte for byte the collected file

        lic = licence_metadata(source, payload.get("retrieved", ""), refs)
        stamp = (source["name"], lic["attribution"], lic["licence"])
        if extra or drop or (payload.get("source"), payload.get("attribution"), payload.get("licence")) != stamp:
            payload.update(source=stamp[0], attribution=stamp[1], licence=stamp[2], count=n, records=records)
            with open(out / f"{key}.json", "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
        else:
            shutil.copy2(files[1], out / f"{key}.json")

        # metadata written again from the current registry and schema (a fix needs no new collection)
        pub = public_schema(key, ([ROW_ID] if derived else []) + group_fields, schema_dir=schema_dir, sources=registry)
        write_json(out / "schema.json", pub)
        old_pkg = json.loads(files[2].read_text(encoding="utf-8"))
        old_airmed = old_pkg.get("airmed") or {}
        airmed = {"records": n,
                  "values_blanked_by_privacy_guard": old_airmed.get("values_blanked_by_privacy_guard", 0),
                  "blanked_by_field": old_airmed.get("blanked_by_field", {}),
                  "exact_duplicates_dropped": len(drop)}
        created = payload.get("retrieved") or old_pkg.get("created") or now
        if drop:  # the modification note (ADS-1 section 4.3): the count travels with the package
            lic = dict(lic, description=lic["description"] + (
                f" Changed by Airmid Éireann at release: {len(drop)} exact duplicate "
                f"{'row' if len(drop) == 1 else 'rows'} (identical in every column) dropped, first copy kept."))
        if group_fields:
            lic = dict(lic, description=lic["description"] + (
                " Added by Airmid Éireann at release: organisation-group column(s) "
                + ", ".join(f["name"] for f in group_fields)
                + " (org_groups dataset; exact match of the normalised name with an identifier-derived alias, "
                  "empty when unknown; the source names are unchanged)."))
        pkg = datapackage(key, source, out, lic, version=version, created=created, airmed=airmed,
                          source_version=source_file_date(pub, records))
        with open(out / "datapackage.json", "w", encoding="utf-8") as f:
            json.dump(pkg, f, ensure_ascii=False, indent=1)
        csv_res = pkg["resources"][0]  # the root package's resource for this dataset: same file facts
        resources.append({"name": key.replace("_", "-"), "type": "table", "path": f"{key}/{key}.csv",
                          "title": source["name"],
                          **{k: csv_res[k] for k in ("format", "mediatype", "encoding", "dialect", "bytes", "hash")},
                          "schema": f"{key}/schema.json", "sources": pkg["sources"], "licenses": lic["licenses"]})
        fks = orgs.foreign_keys(group_fields)
        if fks:  # ADS-1 section 6.3: the schema inline, with the foreign keys to org_groups (the root package only)
            resources[-1]["schema"] = dict(pub, foreignKeys=fks)

        datasets.append({
            "key": key,
            "title": source["name"],
            "publisher": source["publisher"],
            "licence": source["licence"],
            "licence_url": source["licence_url"],
            "attribution": lic["attribution"],
            "licence_notes": lic["licence_notes"],
            "source_endpoint": source["endpoint"],
            "browse_url": source.get("browse_url", "https://priyalifescience.com/airmed"),
            "records": n,
            "retrieved": payload.get("retrieved", ""),
            "fields": [_catalog_field(f) for f in pub["fields"]],
            "files": [{"format": fmt, "url": f"{base_url}{key}/{name}", "sha256": _sha(out / name), "bytes": (out / name).stat().st_size}
                      for fmt, name in (("csv", f"{key}.csv"), ("json", f"{key}.json"), ("datapackage", "datapackage.json"))],
            # ADS-1 additions (new keys only: the keys above are read by the website and the tools)
            "version": version,
            "schema_url": f"{base_url}{key}/schema.json",
            "schema_sha256": _sha(out / "schema.json"),
            # written by docs_out (card, dictionary, below) and tools/croissant.py (weekly run, ADS-1 section 7.2)
            "card_url": f"{base_url}{key}/README.md",
            "dictionary_url": f"{base_url}{key}/dictionary.csv",
            "croissant_url": f"{base_url}{key}/croissant.json",
            "primary_key": pub.get("primaryKey", []),
            "field_count": len(pub["fields"]),
            "exact_duplicates_dropped": len(drop),
            "licence_id": source.get("licence_id", ""),
            "keywords": list(source.get("keywords") or []),
            "spatial": list(source.get("spatial") or []),
            "first_released": source.get("first_released") or ("" if key in previous else now[:10]),
        })
        if span:  # {"start", "end", "fields"}: values as written (a year stays "2008"); no date-like field: no key
            datasets[-1]["temporal"] = span
        before = previous.get(key, {}).get("records")
        changes.append(f"| `{key}` | {before if before is not None else 'new'} | {n} |")

    if matcher:
        entry, org_res, g2[orgs.ORG_KEY] = _org_groups_dataset(staged, org_dir, registry, refs, version, now, base_url,
                                                               schema_dir, max_error_ratio)
        datasets.append(entry)
        resources += org_res
        before = previous.get(orgs.ORG_KEY, {}).get("records")
        changes.append(f"| `{orgs.ORG_KEY}` | {before if before is not None else 'new'} | {entry['records']} |")
    write_json(staged / "datapackage.json", _root_package(datasets, resources, version, now, refs))
    warnings = [f"{k}: {w}" for k, s in g2.items() for w in s["warnings"]]
    g2_doc = {"standard": STANDARD, "gate": "G2", "release": now, "version": version,
              "max_error_ratio": max_error_ratio, "result": "warn" if warnings else "pass",
              "datasets_checked": len(g2), "rows": sum(s["rows"] for s in g2.values()),
              "exact_duplicates_dropped": sum(s["exact_duplicates_dropped"] for s in g2.values()),
              "warnings": warnings, "datasets": g2}
    write_json(staged / "g2.json", g2_doc)

    catalog = {
        "name": RELEASE_TITLE,
        "publisher": "Priya Life Science",
        "homepage": HOMEPAGE,
        "release": now,
        "generator": f"airmed {__version__}",
        "api_version": "v1",
        "note": LICENCE_SUMMARY + " Credit the source and Airmid Éireann. Not medical advice.",
        "licence": "multiple licences, see each dataset",
        "datasets": datasets,
        # ADS-1 additions (section 2.1): the data version (section 4.5), as each dataset entry also gives it
        "standard": STANDARD,
        "version": version,
        "datapackage_url": f"{base_url}datapackage.json",
    }
    (staged / "catalog.json").write_text(json.dumps(catalog, ensure_ascii=False, indent=1), encoding="utf-8")

    # ADS-1 text outputs (sections 2 and 9, airmed/docs_out.py): <key>/dictionary.csv and <key>/README.md (the dataset
    # card), data_dictionary.csv, DATA_DICTIONARY.md (kept for existing links), the release README.md and llms.txt.
    # quality.json does not exist yet here: the weekly run writes it (tools/quality_audit.py) and then runs
    # `python -m airmed.docs_out --dist dist/v1`, so the cards of the published release list its findings.
    write_docs(staged, catalog, base_url=base_url, schema_dir=schema_dir)
    (staged / "CHANGELOG.md").write_text("\n".join([f"# Release {now}", "", "| Dataset | Previous records | Records |", "|---|---|---|", *changes, ""]),
                                         encoding="utf-8")

    # G7 (ADS-1 section 7.2) against the release being replaced, then provenance.json (ADS-1 section 2.1)
    schema_diff = _tool("schema_diff")
    g7 = schema_diff.diff(schema_diff.load_release(dist), schema_diff.load_release(staged), g2=g2, held=held)
    if g7["result"] == "refused":
        raise ReleaseRefused(f"G7: {len(g7['incompatible'])} incompatible schema change(s) without a MAJOR version "
                             f"change: " + "; ".join(g7["incompatible"][:10]))
    with open(staged / "CHANGELOG.md", "a", encoding="utf-8") as f:
        f.write("\n" + "\n".join(schema_diff.changelog_lines(g7)))
    _tool("provenance").write(staged, started=now, registry=registry)

    # Citation files for reference managers (Zotero, Mendeley, EndNote, LaTeX).
    year, day = now[:4], now[:10]
    (staged / "citation.bib").write_text(
        "@misc{airmid_eireann_" + day.replace("-", "") + ",\n"
        "  author       = {{Priya Life Science}},\n"
        "  title        = {Airmid {\\'E}ireann: Ireland's Open Pharma Data Project},\n"
        f"  year         = {{{year}}},\n"
        f"  version      = {{v1, release {day}}},\n"
        "  howpublished = {Dataset},\n"
        f"  url          = {{{base_url}catalog.json}},\n"
        f"  urldate      = {{{day}}},\n"
        "  note         = {Open datasets on medicines, clinical trials, approvals, shortages and the pharma industry; each dataset keeps the licence of its source}\n"
        "}\n", encoding="utf-8")
    (staged / "citation.ris").write_text("\r\n".join([
        "TY  - DATA", "AU  - Priya Life Science", "TI  - Airmid Éireann: Ireland's Open Pharma Data Project",
        f"PY  - {year}", f"DA  - {day.replace('-', '/')}", f"ET  - v1, release {day}", "PB  - Priya Life Science",
        "CY  - Ireland", f"UR  - {base_url}catalog.json", "LA  - en",
        "AB  - Open datasets on medicines, clinical trials, approvals, shortages and the pharma industry, collected from official public sources. Each dataset keeps the licence of its source.",
        "KW  - open data", "KW  - pharmaceuticals", "KW  - clinical trials", "KW  - Ireland", "ER  - ", ""]), encoding="utf-8")

    (staged / "index.html").write_text(_index_html(datasets, now), encoding="utf-8")
    (staged / ".htaccess").write_text(HTACCESS, encoding="utf-8")

    if dist.exists():
        shutil.rmtree(dist)
    staged.rename(dist)
    return {"dist": str(dist), "datasets": len(datasets), "records": sum(d["records"] for d in datasets),
            "held": sorted(k for k in held if k in ALL), "version": version, "g2": g2_doc["result"],
            "g2_warnings": warnings, "exact_duplicates_dropped": g2_doc["exact_duplicates_dropped"],
            "g7": g7["result"], "org_groups": _coverage(org_cells) if matcher else None}


def _coverage(org_cells: dict) -> dict:
    """{"cells_named", "cells_grouped", "coverage", "datasets"}: organisation cells (one per row and column) with a
    name, and with at least one group, over the datasets that have organisation columns."""
    named = sum(c["named"] for d in org_cells.values() for c in d.values())
    grouped = sum(c["grouped"] for d in org_cells.values() for c in d.values())
    return {"cells_named": named, "cells_grouped": grouped, "coverage": round(grouped / named, 4) if named else None,
            "datasets": org_cells}
