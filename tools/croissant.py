"""Write Croissant 1.1 metadata, with the Responsible AI (RAI) 1.0 extension, for a release (ADS-1 sections 2, 4.5, 7.3).

    python tools/croissant.py --dist dist/v1            the website copy (live)
    python tools/croissant.py --dist <copy> --frozen    a frozen copy (Zenodo, Kaggle)

Everything comes from the release itself (catalog.json, the root datapackage.json and citation.bib, and each dataset's
schema.json and datapackage.json) and from the source registry (sources/registry.json: licences, cards, RAI notes):

  <key>/croissant.json  one dataset: its CSV as a cr:FileObject and one cr:RecordSet with a cr:Field per column. It
                        carries that source's own licence, so it is the descriptor to point ML users at (ADS-1 7.3).
  croissant.json        the whole release: one FileObject and one RecordSet per dataset. Croissant "license" is dataset
                        level and a FileObject has no licence, so "license" lists every licence used, and the
                        description, usageInfo and each RecordSet's description say that each RecordSet keeps its
                        source's licence and name the dataset's own croissant.json.

Live and frozen (Croissant 1.1 "Live Datasets"; ADS-1 section 4.5): the website copy changes every week, so it is
isLiveDataset true with no checksums. --frozen writes isLiveDataset false, the sha256 of every CSV (catalog.json) and
contentUrl relative to the Croissant file (<key>.csv next to <key>/croissant.json, <key>/<key>.csv from the root
file): the website files are replaced every week, so a checksum pinned to their URL would fail after the next refresh.
A frozen copy is a folder or archive with the release's layout (tools/data_archive.py builds its Croissant files with
frozen_docs(); it never rewrites the live ones).

Columns (ADS-1 section 3): dataType comes from airmed.schema.croissant_type, with two exceptions found by loading the
files with mlcroissant 1.1.1 (the G4 gate tool):
  - a list column (items joined with "; ") is isArray true with a "separator" transform ("; "), dataType the item type:
    mlcroissant splits the cell and yields a list;
  - mlcroissant reads a CSV with pandas and casts with Python's bool() and pandas.Timestamp(), so a boolean column
    whose CSV values are not "True"/"False" ("yes"/"no", "Y"/"N", "Oui"/"Non", "SI"/"NO") loads as True on every row
    (bool("no") is True), and a year column typed sc:Date loads 2015 as 1970-01-01 00:00:00.000002015 (tested on the
    1.8.1 data, 2026-12-07). Such a boolean is sc:Text here, and a year sc:Integer; the field description says what
    the values mean (from the schema's trueValues/falseValues or type).
The schema (schema.json, the data packages) keeps the exact types; this file only adapts what the loader cannot read.
Two more loader limits cannot be fixed in the metadata (mlcroissant gives pandas no column types): a text column whose
values look like numbers loads as numbers (leading zeros lost, "4949729" as 4949729.0), and text cells that pandas
reads as missing by default ("NA", "N/A", "null", ...) load as None. The published files say so where it happens
(loader_notes() reads each CSV): the field's description names the effect with an example, and the RecordSet's
description advises reading the CSV as text (pandas dtype=str, keep_default_na=False) with schema.json.
Each field's description is the schema description plus its unit, currency, vocabulary, list delimiter and the
meaning of codes that look like missing values, as the schema declares them. A field whose vocabulary has a Wikidata
property (ADS-1 section 5.1: ATC P267, NCT ID P3098, ...) names it in equivalentProperty. Field @ids are the ADS-1
section 4.4 field URIs, <base>/<key>/#<field>. The dataset's time span (catalog.json "temporal") is temporalCoverage.

Standard library only: the validators (mlcroissant) run in the gate environment, never here.
"""

import argparse
import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from airmed.output import HOMEPAGE, licence_entry, licence_tokens  # noqa: E402
from airmed.registry import licence_refs as registry_licence_refs, load_registry  # noqa: E402
from airmed.release import BASE_URL, CONCEPT_DOI, RELEASE_DESCRIPTION, RELEASE_KEYWORDS, RELEASE_TITLE  # noqa: E402
from airmed.schema import LIST_DELIMITER, croissant_type  # noqa: E402

CROISSANT_1_1 = "http://mlcommons.org/croissant/1.1"
RAI_1_0 = "http://mlcommons.org/croissant/RAI/1.0"
ADS_VERSION = "1.0"  # sdVersion: the metadata standard's version (ADS-1, section 4.5)
FILE_NAME = "croissant.json"
PUBLISHER_NAME = "Priya Life Science"
PUBLISHER_URL = "https://priyalifescience.com"
CATALOG_NOTE = "Not medical advice."  # catalog.json "note"

# The JSON-LD context of the Croissant 1.1 specification, Appendix 1 (docs.mlcommons.org/croissant/docs/
# croissant-spec-1.1.html, read 2026-12-07), key for key, with two changes made so that the reference validator
# accepts the files (gate G4):
#   - schema.org as https://schema.org/ (the Appendix writes http://schema.org/): mlcroissant 1.1.1 finds the dataset
#     only as https://schema.org/Dataset ("The current JSON-LD doesn't extend https://schema.org/Dataset"), and the
#     Croissant 1.1 example datasets (github.com/mlcommons/croissant, datasets/1.1) use https://schema.org/;
#   - four more cr: terms that those example datasets and mlcroissant's standard context carry: path, repeated,
#     replace, samplingRate (without them mlcroissant warns that the context "is not standard"). They are not used here.
CONTEXT = {
    "@language": "en",
    "@vocab": "https://schema.org/",
    "sc": "https://schema.org/",
    "cr": "http://mlcommons.org/croissant/",
    "rai": "http://mlcommons.org/croissant/RAI/",
    "dct": "http://purl.org/dc/terms/",
    "annotation": "cr:annotation",
    "arrayShape": "cr:arrayShape",
    "citeAs": "cr:citeAs",
    "column": "cr:column",
    "conformsTo": "dct:conformsTo",
    "containedIn": "cr:containedIn",
    "data": {"@id": "cr:data", "@type": "@json"},
    "dataType": {"@id": "cr:dataType", "@type": "@vocab"},
    "equivalentProperty": "cr:equivalentProperty",
    "examples": {"@id": "cr:examples", "@type": "@json"},
    "excludes": "cr:excludes",
    "extract": "cr:extract",
    "field": "cr:field",
    "fileProperty": "cr:fileProperty",
    "fileObject": "cr:fileObject",
    "fileSet": "cr:fileSet",
    "format": "cr:format",
    "includes": "cr:includes",
    "isArray": "cr:isArray",
    "isLiveDataset": "cr:isLiveDataset",
    "jsonPath": "cr:jsonPath",
    "key": "cr:key",
    "md5": "cr:md5",
    "parentField": "cr:parentField",
    "recordSet": "cr:recordSet",
    "references": "cr:references",
    "regex": "cr:regex",
    "readLines": "cr:readLines",
    "sdVersion": "cr:sdVersion",
    "separator": "cr:separator",
    "source": "cr:source",
    "subField": "cr:subField",
    "transform": "cr:transform",
    "unArchive": "cr:unArchive",
    "value": "cr:value",
    # not in Appendix 1; in mlcroissant's standard context and the 1.1 example datasets (see above)
    "path": "cr:path",
    "repeated": "cr:repeated",
    "replace": "cr:replace",
    "samplingRate": "cr:samplingRate",
}

# Boolean CSV values that mlcroissant (pandas.read_csv) reads as booleans; any other pair is published as sc:Text.
NATIVE_BOOLEANS = ({"True"}, {"False"})

# ADS-1 section 5.1: the Wikidata property of each vocabulary (x_vocabulary as the schemas write it) that has one.
WIKIDATA_PROPERTY = "http://www.wikidata.org/prop/direct/"
VOCAB_WIKIDATA = {"ATC": "P267", "NCT ID": "P3098", "GLEIF LEI": "P1278", "ROR": "P6782",
                  "ISO 3166-1 alpha-2": "P297", "UNII": "P652", "MeSH": "P486", "RxNorm RXCUI": "P3345",
                  "CRO company number": "P9679"}

# Text that pandas.read_csv reads as missing by default (pandas 3.1.2 STR_NA_VALUES, the version mlcroissant 1.1.1
# runs with in the gate environment), and a cell pandas would read as a number.
PANDAS_NA = frozenset({"#N/A", "#N/A N/A", "#NA", "-1.#IND", "-1.#QNAN", "-NaN", "-nan", "1.#IND", "1.#QNAN", "<NA>",
                       "N/A", "NA", "NULL", "NaN", "None", "n/a", "nan", "null"})
_NUMBER_RE = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
NUMERIC_SHARE = 0.5  # a text column at least this much made of number-like values: pandas may read it as numbers
READ_AS_TEXT = ("Loaders that guess column types (mlcroissant, pandas) change some values of this table (see the "
                "field descriptions): to keep every value as written, read the CSV as text (pandas dtype=str, "
                "keep_default_na=False) and apply schema.json.")


def _org() -> dict:
    return {"@type": "sc:Organization", "name": PUBLISHER_NAME, "url": PUBLISHER_URL}


def page_url(d: dict) -> str:
    """The web page of a dataset: its own page on the website when the registry names one (browse_url), else its
    card on the /airmed page (every released dataset has one, anchored #ds-<key>)."""
    browse = (d.get("browse_url") or "").rstrip("/")
    if browse and browse != HOMEPAGE.rstrip("/"):
        return d["browse_url"]
    return f"{HOMEPAGE}#ds-{d['key']}"


def first_url(text: str, fallback: str) -> str:
    """The first URL in a registry endpoint (some list several URLs or add a note in brackets)."""
    for tok in (text or "").replace(";", " ").split():
        if tok.startswith(("https://", "http://")):
            return tok.rstrip(",.)")
    return fallback


def licence_urls(licence_id, refs: dict) -> list:
    """The licence URL of each id in a registry licence_id: its path as the data packages give it (licence_entry)."""
    out = []
    for token in licence_tokens(licence_id):
        path = licence_entry(token, refs).get("path")
        if path and path not in out:
            out.append(path)
    return out


def licence_titles(licence_id, refs: dict) -> list:
    return [licence_entry(t, refs).get("title") or t for t in licence_tokens(licence_id)]


def _bib(s: str) -> str:
    """BibTeX-safe text (the characters BibTeX treats as special)."""
    for a, b in (("\\", ""), ("{", ""), ("}", ""), ("&", "\\&"), ("%", "\\%"), ("$", "\\$"), ("#", "\\#"),
                 ("_", "\\_")):
        s = s.replace(a, b)
    return " ".join(s.split())


def cite_dataset(d: dict, version: str) -> str:
    """A BibTeX entry for one dataset of the release (the release's own citation.bib cites the whole collection)."""
    day = (d.get("retrieved") or "")[:10] or version.rsplit(".", 1)[-1]
    return ("@misc{airmid_" + d["key"] + "_" + day.replace("-", "") + ",\n"
            "  author       = {{Priya Life Science}},\n"
            f"  title        = {{{_bib(d['title'])} (Airmid {{\\'E}}ireann)}},\n"
            f"  year         = {{{day[:4]}}},\n"
            f"  version      = {{{version}}},\n"
            "  howpublished = {Dataset},\n"
            f"  url          = {{{BASE_URL}{d['key']}/}},\n"
            f"  urldate      = {{{day}}},\n"
            f"  note         = {{{_bib(d.get('attribution', ''))}}}\n"
            "}\n")


def _boolean_note(field: dict) -> str:
    t, f = field.get("trueValues") or ["true"], field.get("falseValues") or ["false"]
    return (f"Boolean: {' or '.join(repr(v) for v in t)} = true, {' or '.join(repr(v) for v in f)} = false "
            "(text here; the schema types it boolean).")


def field_type(field: dict) -> tuple:
    """(dataType, is_array, note) for a published Table Schema field: see the module docstring."""
    ftype = field.get("type", "string")
    if ftype == "list":
        item = {"type": field.get("itemType", "string")}
        dtype, _, note = field_type(item)
        return dtype, True, note
    if ftype == "boolean":
        if (set(field.get("trueValues") or ["true"]), set(field.get("falseValues") or ["false"])) != NATIVE_BOOLEANS:
            return "sc:Text", False, _boolean_note(field)
    if ftype == "year":
        return "sc:Integer", False, "A calendar year, YYYY (an integer here; the schema types it year)."
    return croissant_type(field), False, ""


def loader_notes(csv_path, schema: dict) -> dict:
    """{field: [note]} for the columns that a type-guessing loader (pandas, which mlcroissant uses) changes: a text
    column whose values mostly look like numbers (it may load as numbers: leading zeros lost, "7" as 7.0), and text
    cells that pandas reads as missing by default ("NA", "N/A", "null", ...) where the schema does not declare them
    missing. Reads the CSV once; {} when it is not there."""
    path = Path(csv_path)
    if not path.exists():
        return {}
    root_missing = schema.get("missingValues", [""])
    watch = {}
    for f in schema.get("fields", []):
        if f.get("type", "string") in ("string", "list") and not (f.get("type") == "list"
                                                                  and f.get("itemType", "string") != "string"):
            watch[f["name"]] = {"missing": set(f["missingValues"] if "missingValues" in f else root_missing),
                                "values": 0, "numeric": 0, "example": "", "na": {}}
    limit = csv.field_size_limit()
    csv.field_size_limit(max(limit, 2 ** 31 - 1))
    try:
        with open(path, encoding="utf-8", newline="") as fh:
            reader = csv.reader(fh)
            header = next(reader, [])
            cols = [(i, watch[h]) for i, h in enumerate(header) if h in watch]
            for row in reader:
                for i, w in cols:
                    v = row[i] if i < len(row) else ""
                    if v == "":
                        continue
                    if v in PANDAS_NA:
                        if v not in w["missing"]:
                            w["na"][v] = w["na"].get(v, 0) + 1
                        continue
                    if v in w["missing"]:
                        continue
                    w["values"] += 1
                    if _NUMBER_RE.fullmatch(v):
                        w["numeric"] += 1
                        lead = len(v) > 1 and v[0] == "0" and v[1:2].isdigit()
                        if not w["example"] or (lead and not w["example"].startswith("0")):
                            w["example"] = v
    finally:
        csv.field_size_limit(limit)
    out = {}
    for name, w in watch.items():
        notes = []
        if w["values"] and w["numeric"] / w["values"] >= NUMERIC_SHARE:
            notes.append(f"Text, though most values look like numbers (e.g. {w['example']!r}): a loader that guesses "
                         "types (mlcroissant, pandas) may read them as numbers, dropping leading zeros or adding "
                         "'.0'; read the column as text.")
        if w["na"]:
            vals = ", ".join(f"{v!r} ({n:,} {'row' if n == 1 else 'rows'})" for v, n in sorted(w["na"].items()))
            notes.append(f"These values are text here but load as missing with pandas defaults (mlcroissant): "
                         f"{vals}; read with keep_default_na=False to keep them.")
        if notes:
            out[name] = notes
    return out


def field_uri(key: str, name: str) -> str:
    """ADS-1 section 4.4: the field URI, <base>/<key>/#<field>."""
    return f"{BASE_URL}{key}/#{name}"


def field_description(field: dict, notes=()) -> str:
    """The schema description plus what the schema declares about the values, then `notes` (loader_notes)."""
    parts = [(field.get("description") or "").strip()]
    _, _, note = field_type(field)
    if field.get("type") == "list":
        parts.append(f"A list: items joined with {field.get('delimiter', LIST_DELIMITER)!r} in the CSV.")
    if note:
        parts.append(note)
    if field.get("x_unit"):
        parts.append(f"Unit (UCUM): {field['x_unit']}.")
    if field.get("x_currency"):
        parts.append(f"Currency (ISO 4217): {field['x_currency']}.")
    if field.get("x_vocabulary"):
        parts.append(f"Vocabulary: {field['x_vocabulary']}.")
    extra_missing = [v for v in field.get("missingValues") or [] if v != ""]
    if extra_missing:
        parts.append("Also read as missing: " + ", ".join(repr(v) for v in extra_missing) + ".")
    for code, meaning in (field.get("x_missing_meaning") or {}).items():
        parts.append(f"{code!r} is a value, not a missing one: {meaning}.")
    parts += list(notes)
    return " ".join(p if p.endswith((".", "?", "!", ".)")) else p + "." for p in parts if p)


def record_set(key: str, schema: dict, file_id: str, rs_id: str, description: str, notes: dict = None) -> dict:
    """One cr:RecordSet: a cr:Field per CSV column (in CSV order), its key from the schema's primaryKey. `notes` =
    loader_notes() of the CSV: added to the fields they concern, and READ_AS_TEXT to the RecordSet's description."""
    notes = notes or {}
    fields = []
    for f in schema.get("fields", []):
        dtype, is_array, _ = field_type(f)
        source = {"fileObject": {"@id": file_id}, "extract": {"column": f["name"]}}
        if is_array:
            source["transform"] = {"separator": f.get("delimiter", LIST_DELIMITER)}
        field = {"@type": "cr:Field", "@id": field_uri(key, f["name"]), "name": f["name"],
                 "description": field_description(f, notes.get(f["name"], ())), "dataType": dtype}
        prop = VOCAB_WIKIDATA.get(f.get("x_vocabulary") or "")
        if prop:
            field["equivalentProperty"] = WIKIDATA_PROPERTY + prop
        if is_array:
            field["isArray"] = True
        field["source"] = source
        fields.append(field)
    if notes:
        description = f"{description.rstrip()} {READ_AS_TEXT}"
    rs = {"@type": "cr:RecordSet", "@id": rs_id, "name": key, "description": description}
    pk = schema.get("primaryKey") or []
    if pk:
        keys = [{"@id": field_uri(key, name)} for name in pk]
        rs["key"] = keys[0] if len(keys) == 1 else keys
    rs["field"] = fields
    return rs


def file_object(d: dict, file_id: str, frozen: bool, local_path: str = None) -> dict:
    """The CSV as a cr:FileObject. Frozen: its sha256 and, as contentUrl, `local_path` (the CSV relative to the
    Croissant file in the frozen copy) instead of the website URL."""
    csv_file = next(f for f in d["files"] if f["format"] == "csv")
    url = local_path if frozen and local_path else csv_file["url"]
    fo = {"@type": "cr:FileObject", "@id": file_id, "name": f"{d['key']}.csv",
          "description": f"{d['title']}: the records as CSV (UTF-8, comma-separated, header row).",
          "contentUrl": url, "encodingFormat": "text/csv"}
    if csv_file.get("bytes") is not None:
        fo["contentSize"] = f"{csv_file['bytes']} B"
    if frozen and csv_file.get("sha256"):
        fo["sha256"] = csv_file["sha256"]
    return fo


def temporal_coverage(span) -> str:
    """catalog.json "temporal" {"start", "end"} as a schema.org temporalCoverage (ISO 8601 interval)."""
    if not isinstance(span, dict) or not (span.get("start") or span.get("end")):
        return ""
    return f"{span.get('start') or '..'}/{span.get('end') or '..'}"


def _changes(attribution: str) -> str:
    """The modification note of an attribution line: the sentence that starts "Changed by Airmid Éireann"."""
    i = attribution.find("Changed by Airmid")
    if i < 0:
        return ""
    rest = attribution[i:]
    end = rest.find(". ", rest.find(":") + 1)
    return rest if end < 0 else rest[:end + 1]


def rai_dataset(d: dict, src: dict, pkg: dict) -> dict:
    """RAI 1.0 properties of one dataset, from the registry (rai, card, endpoint, cadence, fields_never) and the
    dataset's datapackage.json (privacy-guard and duplicate counts). Nothing is said that these do not say."""
    rai = src.get("rai") or {}
    card = src.get("card") or {}
    airmed = pkg.get("airmed") or {}
    out = {}
    collection = f"Collected by Airmid Éireann from {d['publisher']} ({d.get('source_endpoint', '')})."
    if rai.get("timeframe"):
        collection += f" Timeframe: {rai['timeframe']}."
    if src.get("cadence"):
        collection += f" Collection cadence: {src['cadence']} (ISO 8601 duration)."
    if d.get("retrieved"):
        collection += f" This copy was collected {d['retrieved']}."
    out["rai:dataCollection"] = collection
    if rai.get("collection_type"):
        out["rai:dataCollectionType"] = rai["collection_type"]
    raw = f"{d['publisher']}: {d.get('source_endpoint', '')}"
    if src.get("fields_never"):
        raw += ". Source fields never published by Airmid Éireann: " + "; ".join(src["fields_never"])
    out["rai:dataCollectionRawData"] = raw + "."
    manipulation = []
    changes = _changes(d.get("attribution", ""))
    if changes:
        manipulation.append(changes)
    dropped = airmed.get("exact_duplicates_dropped") or d.get("exact_duplicates_dropped") or 0
    if dropped:
        manipulation.append(f"At release, {dropped} exact duplicate {'row' if dropped == 1 else 'rows'} "
                            "(identical in every column) dropped, first copy kept.")
    if manipulation:
        out["rai:dataManipulationProtocol"] = " ".join(manipulation)
    privacy = []
    if card.get("personal_data"):
        privacy.append(card["personal_data"])
    blanked = airmed.get("values_blanked_by_privacy_guard", 0) or 0
    privacy.append("Airmid Éireann's privacy guard refuses source fields whose names suggest people or contacts, and "
                   "blanks values that contain an email address or a phone number"
                   + (f" ({blanked} {'value' if blanked == 1 else 'values'} blanked in this collection)."
                      if blanked else " (none in this collection)."))
    out["rai:personalSensitiveInformation"] = privacy
    limitations = [card[k] for k in ("limitations", "uses_to_avoid") if card.get(k)]
    if CATALOG_NOTE.rstrip(".").lower() not in " ".join(limitations).lower():
        limitations.append(CATALOG_NOTE)
    out["rai:dataLimitations"] = limitations
    out["rai:dataReleaseMaintenancePlan"] = MAINTENANCE
    return out


MAINTENANCE = ("Live dataset: every source is collected again each week and the release on the website is replaced "
               "(data version = software version + data date, e.g. 1.9.0+data.2026-12-07). Each release is archived "
               f"on Zenodo (all versions: https://doi.org/{CONCEPT_DOI}). Errors: info@priyalifescience.com; "
               "corrections are logged at https://priyalifescience.com/corrections.")


def dataset_doc(d: dict, schema: dict, src: dict, pkg: dict, refs: dict, version: str, frozen: bool = False,
                notes: dict = None) -> dict:
    """The croissant.json of one dataset folder (notes = loader_notes() of its CSV)."""
    key = d["key"]
    file_id = f"{key}.csv"
    titles = licence_titles(d.get("licence_id"), refs)
    doc = {
        "@context": CONTEXT,
        "@type": "sc:Dataset",
        "@id": f"{BASE_URL}{key}/",
        "conformsTo": [CROISSANT_1_1, RAI_1_0],
        "name": d["title"],
        "description": pkg.get("description") or d["title"],
        "url": page_url(d),
        "license": licence_urls(d.get("licence_id"), refs) or [d["licence_url"]],
        "creator": _org(),
        "publisher": _org(),
        "citeAs": cite_dataset(d, version),
        "datePublished": d.get("first_released") or (d.get("retrieved") or "")[:10],
        "dateModified": d.get("retrieved") or "",
        "version": version,
        "sdVersion": ADS_VERSION,
        "isLiveDataset": not frozen,
        "keywords": list(d.get("keywords") or src.get("keywords") or []),
        "isBasedOn": {"@type": "sc:CreativeWork", "name": f"{d['publisher']}: source data",
                      "url": first_url(d.get("source_endpoint"), d["licence_url"]),
                      "publisher": {"@type": "sc:Organization", "name": d["publisher"]}},
        "usageInfo": {"@type": "sc:CreativeWork", "name": "Licence and conditions of the source",
                      "text": " ".join([f"Licence: {'; '.join(titles)}." if titles else "", d["licence"],
                                        d.get("attribution", "")] + list(d.get("licence_notes") or [])).strip(),
                      "url": d["licence_url"]},
        "distribution": [file_object(d, file_id, frozen, f"{key}.csv")],
        "recordSet": [record_set(key, schema, file_id, key,
                                 f"The rows of {key}.csv: {d.get('records', 0):,} records in this release.", notes)],
    }
    for k in ("datePublished", "dateModified"):
        if not doc[k]:
            del doc[k]
    coverage = temporal_coverage(d.get("temporal"))
    if coverage:
        doc["temporalCoverage"] = coverage
    doc.update(rai_dataset(d, src, pkg))
    return doc


def root_doc(catalog: dict, entries: list, root_pkg: dict, refs: dict, citation: str = "",
             frozen: bool = False, notes: dict = None) -> dict:
    """The release's croissant.json: one FileObject and one RecordSet per dataset. `entries` = [(catalog dataset,
    schema, registry entry, datapackage)]; notes = {key: loader_notes()}."""
    notes = notes or {}
    version = catalog.get("version", "")
    urls, collection_types = [], []
    for d, _, src, _ in entries:
        for u in licence_urls(d.get("licence_id"), refs) or [d["licence_url"]]:
            if u not in urls:
                urls.append(u)
        ct = (src.get("rai") or {}).get("collection_type")
        if ct and ct not in collection_types:
            collection_types.append(ct)
    licence_rule = ("There is no single licence: each RecordSet keeps the licence of its source dataset, and the "
                    "license property lists every licence used. For one dataset with its own single licence, use "
                    "that dataset's own Croissant file, <key>/croissant.json (e.g. "
                    f"{BASE_URL}hpra_medicines/croissant.json), and its datapackage.json.")
    distribution, record_sets = [], []
    for d, schema, src, pkg in entries:
        key = d["key"]
        file_id = f"{key}/{key}.csv"
        distribution.append(file_object(d, file_id, frozen, file_id))
        titles = licence_titles(d.get("licence_id"), refs)
        desc = (f"{d['title']}. {d.get('records', 0):,} records from {d['publisher']}. Licence: "
                f"{'; '.join(titles) if titles else d['licence']} "
                f"({', '.join(licence_urls(d.get('licence_id'), refs) or [d['licence_url']])}). Attribution: "
                f"{d.get('attribution', '')} Own Croissant file with this licence alone: "
                f"{BASE_URL}{key}/{FILE_NAME}")
        record_sets.append(record_set(key, schema, file_id, key, desc, notes.get(key)))
    if any(d["key"] == "org_groups" for d, _, _, _ in entries):  # ADS-1 section 6.3: references to the crosswalk
        target = {"field": {"@id": field_uri("org_groups", "org_group_id")}}
        for rs in record_sets:
            names = {f["name"] for f in rs["field"]}
            for f in rs["field"]:
                if rs["name"] != "org_groups" and f["name"].endswith("_org_group") and f["name"][:-10] in names:
                    f["references"] = target
    published = sorted(d.get("first_released") for d, _, _, _ in entries if d.get("first_released"))
    blanked = sum((pkg.get("airmed") or {}).get("values_blanked_by_privacy_guard", 0) or 0 for _, _, _, pkg in entries)
    doc = {
        "@context": CONTEXT,
        "@type": "sc:Dataset",
        "conformsTo": [CROISSANT_1_1, RAI_1_0],
        "name": root_pkg.get("title") or RELEASE_TITLE,
        "description": f"{RELEASE_DESCRIPTION} {licence_rule} Credit the source and Airmid Éireann. {CATALOG_NOTE}",
        "url": catalog.get("homepage") or HOMEPAGE,
        "identifier": root_pkg.get("id") or f"https://doi.org/{CONCEPT_DOI}",
        "license": urls,
        "creator": _org(),
        "publisher": _org(),
        "citeAs": citation or f"Priya Life Science. {RELEASE_TITLE}. {BASE_URL}catalog.json",
        "datePublished": published[0] if published else catalog.get("release", "")[:10],
        "dateModified": catalog.get("release", ""),
        "version": version,
        "sdVersion": ADS_VERSION,
        "isLiveDataset": not frozen,
        "keywords": list(root_pkg.get("keywords") or RELEASE_KEYWORDS),
        "usageInfo": {"@type": "sc:CreativeWork", "name": "Licences: one per dataset", "text": licence_rule,
                      "url": f"{BASE_URL}catalog.json"},
        "distribution": distribution,
        "recordSet": record_sets,
        "rai:dataCollection": ("Each dataset is collected by Airmid Éireann from its publisher's endpoint, named in "
                               "its RecordSet, its own croissant.json and catalog.json, and checked at release "
                               "(licence, privacy, row counts and the ADS-1 schema checks)."),
        "rai:dataCollectionType": collection_types,
        "rai:personalSensitiveInformation": [
            "Airmid Éireann's privacy guard refuses source fields whose names suggest people or contacts, and blanks "
            f"values that contain an email address or a phone number ({blanked} values blanked in this "
            "collection). Each dataset's own croissant.json says what was left out of it."],
        "rai:dataLimitations": [CATALOG_NOTE, "Each dataset's own croissant.json lists its known limitations."],
        "rai:dataReleaseMaintenancePlan": MAINTENANCE,
    }
    return doc


def write(path: Path, obj) -> None:
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def frozen_docs(dist: Path, registry: dict = None, refs: dict = None) -> dict:
    """The Croissant files of a frozen copy of the release in `dist` (isLiveDataset false, checksums, contentUrl
    relative to each file), as {path in the release: document}, without writing anything."""
    return docs(dist, frozen=True, registry=registry, refs=refs)


def docs(dist: Path, frozen: bool = False, registry: dict = None, refs: dict = None) -> dict:
    """{"<key>/croissant.json": document, ..., "croissant.json": root document} for the release in `dist`."""
    dist = Path(dist)
    catalog = json.loads((dist / "catalog.json").read_text(encoding="utf-8"))
    registry = load_registry() if registry is None else registry
    refs = registry_licence_refs() if refs is None else refs
    version = catalog.get("version", "")
    root_pkg_path = dist / "datapackage.json"
    root_pkg = json.loads(root_pkg_path.read_text(encoding="utf-8")) if root_pkg_path.exists() else {}
    bib = dist / "citation.bib"
    citation = bib.read_text(encoding="utf-8") if bib.exists() else ""
    entries, out, all_notes = [], {}, {}
    for d in catalog["datasets"]:
        key = d["key"]
        schema = json.loads((dist / key / "schema.json").read_text(encoding="utf-8"))
        pkg_path = dist / key / "datapackage.json"
        pkg = json.loads(pkg_path.read_text(encoding="utf-8")) if pkg_path.exists() else {}
        src = registry.get(key) or {}
        notes = all_notes[key] = loader_notes(dist / key / f"{key}.csv", schema)
        out[f"{key}/{FILE_NAME}"] = dataset_doc(d, schema, src, pkg, refs, d.get("version") or version, frozen, notes)
        entries.append((d, schema, src, pkg))
    out[FILE_NAME] = root_doc(catalog, entries, root_pkg, refs, citation, frozen, all_notes)
    return out


def build(dist: Path, frozen: bool = False, registry: dict = None, refs: dict = None) -> dict:
    """Write <key>/croissant.json for every dataset in catalog.json and the root croissant.json."""
    dist = Path(dist)
    out = docs(dist, frozen, registry, refs)
    for rel, doc in out.items():
        write(dist / rel, doc)
    root = out[FILE_NAME]
    return {"datasets": len(out) - 1, "fields": sum(len(rs.get("field", [])) for rs in root["recordSet"]),
            "root": str(dist / FILE_NAME), "live": not frozen}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dist", default="dist/v1", help="release folder (with catalog.json)")
    ap.add_argument("--frozen", action="store_true",
                    help="describe a frozen copy (Zenodo, Kaggle) of the folder: isLiveDataset false, sha256 of "
                         "every CSV, contentUrl relative to each Croissant file (never on the website folder)")
    a = ap.parse_args(argv)
    res = build(Path(a.dist), frozen=a.frozen)
    print(f"croissant: {res['datasets']} datasets, {res['fields']} fields -> {res['root']} and <key>/{FILE_NAME} "
          f"({'live' if res['live'] else 'frozen'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
