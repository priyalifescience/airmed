"""Write a dataset as CSV and JSON, plus its Frictionless Data Package v2 (datapackage.json) and typed Table Schema
(schema.json), both built from sources/registry.json and sources/schemas/<key>.json (ADS-1 sections 2.2 and 10).

The release (airmed/release.py) writes both files again from the current registry and schema, so a metadata fix
reaches the published copy without collecting again; the builders here are shared by both steps."""

import csv
import datetime as dt
import hashlib
import json
import re
from pathlib import Path

from . import __version__
from .registry import licence_refs as _registry_licence_refs, render
from .schema import SPDX_TITLES, csv_value, exact_duplicate_rows, public_schema, string_schema

DATAPACKAGE_PROFILE = "https://datapackage.org/profiles/2.0/datapackage.json"
HOMEPAGE = "https://priyalifescience.com/airmed"
CONTRIBUTOR_TITLE = "Priya Life Science (Airmid Éireann)"
SPDX_URL = "https://spdx.org/licenses/{}.html"

# The CSV as csv.DictWriter / csv.writer write it with Python's default "excel" dialect (here and in the release):
# a header row, comma, double quote (doubled inside a quoted cell, quoting only where needed) and CRLF after every
# row. Declared, not changed (ADS-1 section 2.2).
CSV_DIALECT = {"header": True, "delimiter": ",", "lineTerminator": "\r\n", "quoteChar": '"', "doubleQuote": True}

JSON_COPY_DESCRIPTION = ("The same records as the CSV, as one JSON object: source, attribution, licence, retrieved, "
                         "count and records. Lists are JSON arrays here (joined with \"; \" in the CSV). The typed "
                         "schema (schema.json) describes the CSV; this copy keeps the collector's values untyped.")


def data_version(day: str) -> str:
    """The data version (ADS-1 section 4.5): the software version with the data date as SemVer build metadata,
    e.g. "1.9.0+data.2026-12-07". `day` is a date or a timestamp; its first 10 characters are used."""
    return f"{__version__}+data.{(day or '')[:10]}"


def licence_tokens(licence_id) -> list:
    """The ids in a registry licence_id ("CC-BY-4.0", or a simple "A AND B" / "A OR B" expression)."""
    if not isinstance(licence_id, str) or not licence_id.strip():
        return []
    return re.split(r" (?:AND|OR) ", licence_id.strip())


def licence_entry(token: str, refs: dict) -> dict:
    """A Data Package licence for one SPDX or LicenseRef-airmid-* id: name, path (the registry licence_refs entry,
    else the SPDX licence page, which holds the licence text) and title (the licence_refs title, else the SPDX
    License List name). The root package lists these; a dataset whose licence_id is one id names it the same way."""
    ref = (refs or {}).get(token)
    if ref:
        entry = {"name": token, "path": ref.get("path") or SPDX_URL.format(token)}
        title = ref.get("title") or SPDX_TITLES.get(token)
    elif token.startswith("LicenseRef-"):  # no licence_refs entry (G1 refuses that for an approved source): no path
        entry, title = {"name": token}, None
    else:
        entry = {"name": token, "path": SPDX_URL.format(token)}
        title = SPDX_TITLES.get(token)
    if title:
        entry["title"] = title
    return entry


def licence_metadata(source: dict, retrieved: str, refs: dict = None) -> dict:
    """The licence part of a dataset's metadata, always taken from the current registry entry.

    Each dataset carries its own source's licence (there is no single licence for the release). "licenses" holds:
      - when the licence_id is a single id (SPDX or LicenseRef-airmid-*): first that licence exactly as the root
        package lists it (licence_entry: name, path to the licence text, title), so both packages give one path per
        id; then the source's licence statement (registry licence text as title, licence_url as path: for many
        sources a page that states the licence, such as a data.gov.ie record or the openFDA terms, not the licence
        text itself);
      - when it combines ids ("A AND B"): the source's licence statement first, then one named entry per id;
      - extra licence links (licence_urls) after the statement.
    licence_notes (conditions and disclaimers the publisher requires to be passed on) are appended to the
    description, so they travel with every copy of the file. `refs` = the registry licence_refs block (read from the
    registry when not given)."""
    if refs is None:
        refs = _registry_licence_refs()
    attribution = render(source["attribution"], retrieved)
    raw_notes = source.get("licence_notes") or []
    if isinstance(raw_notes, str):  # 1.6.1: a single note given as a string was published one character per note
        raw_notes = [raw_notes]
    notes = [render(n, retrieved) for n in raw_notes]
    tokens = licence_tokens(source.get("licence_id"))
    stated = {"title": source["licence"], "path": source["licence_url"]}
    extra = [{"title": f"Licence terms: {name.replace('_', ' ')}", "path": url}
             for name, url in (source.get("licence_urls") or {}).items() if url != source["licence_url"]]
    if len(tokens) == 1:
        licenses = [licence_entry(tokens[0], refs), stated] + extra
    else:
        licenses = [stated] + extra + [licence_entry(t, refs) for t in tokens]
    description = f"Collected by Airmid Éireann from {source['publisher']}. {attribution}"
    if notes:
        description += " Licence notes: " + " ".join(notes)
    return {"attribution": attribution, "licence": source["licence"], "licence_id": source.get("licence_id", ""),
            "licenses": licenses, "description": description, "licence_notes": notes}


def _cell(v):
    return "; ".join(str(x) for x in v) if isinstance(v, list) else ("" if v is None else v)


def file_facts(path: Path) -> tuple:
    """(bytes, "sha256:<hex>") of a file, read in chunks."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return Path(path).stat().st_size, "sha256:" + h.hexdigest()


def source_file_date(schema: dict, records) -> "str | None":
    """The source file's own date when the data carries it: the single non-empty value of the schema's file-level
    date columns (x_row_id_exclude, typed date or datetime) over every record. None when there is no such column,
    or when the columns hold more than one value (e.g. two source files with different dates)."""
    types = {f.get("name"): f.get("type") for f in schema.get("fields", [])}
    cols = [c for c in schema.get("x_row_id_exclude") or () if types.get(c) in ("date", "datetime")]
    if not cols:
        return None
    values = set()
    for r in records:
        for c in cols:
            v = r.get(c)
            if v not in (None, ""):
                values.add(str(v))
                if len(values) > 1:
                    return None
    return values.pop() if values else None


def table_resource(name: str, path: str, file_path: Path, schema_ref: str, **extra) -> dict:
    """A Data Package v2 tabular resource for a CSV written by this package (dialect, bytes, hash, schema)."""
    size, digest = file_facts(file_path)
    res = {"name": name, "type": "table", "path": path, "format": "csv", "mediatype": "text/csv", "encoding": "utf-8",
           "dialect": dict(CSV_DIALECT), "bytes": size, "hash": digest, "schema": schema_ref}
    res.update(extra)
    return res


def datapackage(key: str, source: dict, folder: Path, lic: dict, *, version: str, created: str, airmed: dict,
                source_version: str = None, schema_ref: str = "schema.json") -> dict:
    """Data Package v2 for one dataset folder holding <key>.csv, <key>.json and schema.json (ADS-1 section 2.2).

    Name, title, homepage, sources, keywords and licences come from the registry entry `source` and `lic`
    (licence_metadata); bytes and hashes from the files as they are now. `airmed` is the project's own block
    (record count, privacy-guard counts and, in a release, exact duplicate rows dropped)."""
    folder = Path(folder)
    name = key.replace("_", "-")
    src = {"title": source["publisher"], "path": source["endpoint"]}
    if source_version:
        src["version"] = source_version
    json_path = folder / f"{key}.json"
    size, digest = file_facts(json_path)
    pkg = {"$schema": DATAPACKAGE_PROFILE, "name": name, "title": source["name"], "description": lic["description"],
           "version": version}
    if source.get("keywords"):
        pkg["keywords"] = list(source["keywords"])
    pkg.update({
        "homepage": source.get("browse_url", HOMEPAGE),
        "created": created,
        "sources": [src],
        "licenses": lic["licenses"],
        "licence_notes": lic["licence_notes"],
        "contributors": [{"title": CONTRIBUTOR_TITLE, "path": HOMEPAGE, "roles": ["publisher"]}],
        "resources": [
            table_resource(name + "-csv", f"{key}.csv", folder / f"{key}.csv", schema_ref),
            {"name": name + "-json", "path": json_path.name, "format": "json", "mediatype": "application/json",
             "encoding": "utf-8", "bytes": size, "hash": digest, "description": JSON_COPY_DESCRIPTION},
        ],
        "airmed": airmed,
    })
    return pkg


def write_json(path: Path, obj) -> None:
    """Metadata JSON as the repo writes its schema files: UTF-8, no ASCII escaping, indent 1, trailing newline."""
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def collected_schema(key: str, fields, records=None) -> dict:
    """The schema of a collected CSV (no airmid_row_id yet): public_schema(with_row_id=False), or every column a
    string when the dataset has no schema file (a held source or a test).

    The release drops exact duplicate rows before its primary key holds (ADS-1 section 4.3), so when `records` (the
    collected records) repeat a row exactly, the collected schema leaves primaryKey out: the collected CSV would
    break it. The release always takes its schema from sources/schemas/, not from this file."""
    try:
        schema = public_schema(key, with_row_id=False)
    except FileNotFoundError:
        return string_schema(fields)
    if records is not None and schema.get("primaryKey"):
        rows = ([csv_value(r.get(k)) for k in fields] for r in records)
        if exact_duplicate_rows(fields, rows):
            del schema["primaryKey"]
    return schema


def write_dataset(key: str, source: dict, fields: list, records: list, out_dir: Path, stats: dict) -> dict:
    out = Path(out_dir) / key
    out.mkdir(parents=True, exist_ok=True)
    retrieved = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()
    lic = licence_metadata(source, retrieved)

    csv_path = out / f"{key}.csv"
    with open(csv_path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="raise")
        w.writeheader()
        for r in records:
            w.writerow({k: _cell(r.get(k)) for k in fields})

    json_path = out / f"{key}.json"
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump({"source": source["name"], "attribution": lic["attribution"], "licence": source["licence"],
                   "retrieved": retrieved, "count": len(records), "records": records}, f, ensure_ascii=False, separators=(",", ":"))  # compact: large datasets

    schema = collected_schema(key, fields, records)
    write_json(out / "schema.json", schema)
    airmed = {"records": len(records), "values_blanked_by_privacy_guard": stats.get("blanked", 0),
              "blanked_by_field": stats.get("by_field", {})}
    package = datapackage(key, source, out, lic, version=data_version(retrieved), created=retrieved, airmed=airmed,
                          source_version=source_file_date(schema, records))
    with open(out / "datapackage.json", "w", encoding="utf-8") as f:
        json.dump(package, f, ensure_ascii=False, indent=1)
    return {"dir": str(out), "records": len(records), "blanked": stats.get("blanked", 0), "by_field": stats.get("by_field", {})}
