"""Write paste-ready Kaggle texts (file descriptions, column descriptions, provenance), a starter notebook and a
Kaggle dataset-metadata.json.

    python tools/kaggle_kit.py --out <folder> [--dist dist/v1] [--kaggle-id owner/slug]

With --dist the release folder is read (catalog.json, each dataset's schema.json and the release card README.md);
without it the live catalog and schemas are fetched. Column descriptions and types come from the published schemas
(ADS-1); the dataset description is the release card. This tool only writes files: upload with the Kaggle CLI
(`kaggle datasets version -p <folder>`) is the account owner's step.
"""
import argparse
import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from airmed.docs_out import split_front_matter  # noqa: E402

BASE = "https://priyalifescience.com/opendata/airmid/v1/"
# The Kaggle copy linked from the repository README.
KAGGLE_ID = "sreepriyaprasannan/airmid-eireann-irelands-open-pharma-data"
KAGGLE_TITLE = "Airmid Eireann: Ireland's Open Pharma Data"  # 6-50 characters
KAGGLE_SUBTITLE = "Medicines, trials, shortages, approvals and trade data for Ireland and Europe"  # 20-80 characters
KAGGLE_KEYWORDS = ["health", "medicine", "pharmaceuticals", "clinical trials", "europe", "ireland"]
# Table Schema type -> Kaggle column type (kaggle-api docs/datasets_metadata.md: string, boolean, numeric, datetime,
# id, uuid, latitude, longitude, coordinates, country, province, postalcode, address, email, url, integer, decimal,
# city). Lists, year-months and anything unknown stay string.
KAGGLE_TYPES = {"string": "string", "integer": "integer", "number": "decimal", "boolean": "boolean",
                "date": "datetime", "datetime": "datetime", "year": "integer"}
DOC_FILES = [
    ("catalog.json", "Index of every dataset: title, publisher, licence, record count, collection date and file links."),
    ("data_dictionary.csv", "Every column of every dataset: type, unit, vocabulary, missing values and description."),
    ("DATA_DICTIONARY.md", "Plain-English description of every column in every dataset."),
    ("README.md", "The release card: files, licences and the conditions publishers require, how to cite."),
    ("datapackage.json", "Frictionless Data Package (v2) for the whole release, one table per dataset."),
    ("links/medicine_links.csv", "The same active substance across datasets, matched by normalised name, with WHO ATC "
                                 "codes where known. A starting point for joins, not an official mapping."),
]

NOTEBOOK_CELLS = [
    ("markdown", "# Airmid Éireann: getting started\n\nOpen data on medicines, clinical trials, shortages, approvals, safety and spending "
                 "for Ireland and Europe. Live weekly copy: https://priyalifescience.com/opendata/airmid/v1/ · "
                 "Project: https://priyalifescience.com/airmed"),
    ("code", "import glob, json, os\nimport pandas as pd\n\n"
             "ROOT = next(p for p in glob.glob('/kaggle/input/*') if os.path.exists(os.path.join(p, 'catalog.json')))\n"
             "def load(key, **kw):\n    return pd.read_csv(os.path.join(ROOT, key, key + '.csv'), **kw)\n\n"
             "catalog = json.load(open(os.path.join(ROOT, 'catalog.json')))\n"
             "pd.DataFrame(catalog['datasets'])[['key', 'title', 'records']].sort_values('records', ascending=False)"),
    ("markdown", "## Irish trials recruiting now, by phase"),
    ("code", "trials = load('ctgov_ireland')\nrec = trials[trials['overall_status'] == 'RECRUITING']\n"
             "print(len(rec), 'recruiting trials with an Irish site')\nrec['phases'].fillna('not stated').value_counts()"),
    ("markdown", "## Ireland's share of Europe's clinical trials\n`start_date` can be a planned future date, so keep completed years."),
    ("code", "eu = load('ctgov_europe', usecols=['nct_id', 'start_date', 'countries'])\n"
             "eu['year'] = pd.to_numeric(eu['start_date'].astype(str).str[:4], errors='coerce')\n"
             "eu = eu[eu['year'].between(2015, 2025)].copy()\n"
             "eu['ireland'] = eu['countries'].astype(str).str.contains('Ireland')\n"
             "by = eu.groupby('year').agg(trials=('nct_id', 'count'), with_ireland=('ireland', 'sum'))\n"
             "by['share_%'] = (100 * by['with_ireland'] / by['trials']).round(1)\nby"),
    ("markdown", "## Open EU medicine shortages"),
    ("code", "short = load('ema_shortages')\nshort[~short['status'].str.contains('resolved', case=False, na=False)][['medicine', 'inn', 'status']]"),
    ("markdown", "## One medicine across all datasets\nThe cross-reference matches active substances by normalised name, with WHO ATC codes."),
    ("code", "links = pd.read_csv(os.path.join(ROOT, 'links', 'medicine_links.csv'))\nlinks.sort_values('dataset_count', ascending=False).head(15)"),
    ("markdown", "Multiple licences: each dataset keeps the licence of its source (see `catalog.json` and each "
                 "`datapackage.json`); they are not all CC BY 4.0, and some carry conditions listed in `README.md`. "
                 "Please credit the original publisher and \"Airmid Éireann, Priya Life Science\". Not medical advice."),
]


def kaggle_type(field: dict) -> str:
    if field.get("type", "string") == "string" and field.get("format") == "uri":
        return "url"
    return KAGGLE_TYPES.get(field.get("type", "string"), "string")


def column_description(field: dict) -> str:
    """The field description (registry field_docs, merged into the schema) with what the schema adds: unit,
    currency, code list, list delimiter and the values that mean missing."""
    notes = []
    if field.get("x_unit"):
        notes.append(f"unit {field['x_unit']}")
    if field.get("x_currency"):
        notes.append(f"currency {field['x_currency']}")
    if field.get("x_vocabulary"):
        notes.append(f"codes: {field['x_vocabulary']}")
    if field.get("type") == "list":
        notes.append(f"list, items joined with \"{field.get('delimiter', '; ')}\"")
    extra = [v for v in field.get("missingValues") or [] if v != ""]
    if extra:
        notes.append("also missing: " + ", ".join(repr(v) for v in extra))
    text = field.get("description", "")
    return text + (f" ({'; '.join(notes)})" if notes else "")


def _get_json(url: str):
    with urllib.request.urlopen(url, timeout=60) as r:
        return json.load(r)


def load_release(dist: Path = None, catalog_url: str = BASE + "catalog.json") -> tuple:
    """(catalog, {key: schema}, release card text or "") from a release folder, or from the live site."""
    if dist is not None:
        dist = Path(dist)
        cat = json.loads((dist / "catalog.json").read_text(encoding="utf-8"))
        schemas = {}
        for d in cat["datasets"]:
            p = dist / d["key"] / "schema.json"
            schemas[d["key"]] = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"fields": d.get("fields", [])}
        readme = dist / "README.md"
        return cat, schemas, readme.read_text(encoding="utf-8") if readme.exists() else ""
    cat = _get_json(catalog_url)
    schemas = {}
    for d in cat["datasets"]:
        try:
            schemas[d["key"]] = _get_json(d["schema_url"]) if d.get("schema_url") else {"fields": d.get("fields", [])}
        except OSError:
            schemas[d["key"]] = {"fields": d.get("fields", [])}
    try:
        with urllib.request.urlopen(catalog_url.rsplit("/", 1)[0] + "/README.md", timeout=60) as r:
            card = r.read().decode("utf-8")
    except OSError:
        card = ""
    return cat, schemas, card


def file_description(d: dict) -> str:
    attribution = str(d.get("attribution", "")).strip()
    return (f"{str(d['title']).rstrip('.')}. {int(d['records']):,} records, collected "
            f"{str(d.get('retrieved', ''))[:10]} from {str(d['publisher']).rstrip('.')}. "
            f"Licence: {str(d['licence']).strip().rstrip('.')}. " + (f"{attribution} " if attribution else "")
            + f"Dataset card: {d['key']}/README.md")


def dataset_metadata(cat: dict, schemas: dict, card: str, kaggle_id: str = KAGGLE_ID) -> dict:
    """Kaggle dataset-metadata.json: title, id, subtitle, description (the release card, without its YAML header),
    licence "other", keywords and one resource per CSV with its column names, types and descriptions."""
    _, body = split_front_matter(card or "")
    resources = []
    for d in sorted(cat["datasets"], key=lambda d: d["key"]):
        fields = (schemas.get(d["key"]) or {}).get("fields") or d.get("fields") or []
        resources.append({"path": f"{d['key']}/{d['key']}.csv", "description": file_description(d),
                          "schema": {"fields": [{"name": f["name"], "description": column_description(f),
                                                 "type": kaggle_type(f)} for f in fields]}})
    resources += [{"path": p, "description": t} for p, t in DOC_FILES]
    return {"title": KAGGLE_TITLE, "id": kaggle_id, "subtitle": KAGGLE_SUBTITLE,
            "description": body.strip() or cat.get("note", ""), "licenses": [{"name": "other"}],
            "keywords": list(KAGGLE_KEYWORDS), "resources": resources}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--dist", help="a local release folder (default: the live release)")
    ap.add_argument("--catalog", default=BASE + "catalog.json")
    ap.add_argument("--kaggle-id", default=KAGGLE_ID)
    a = ap.parse_args(argv)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    cat, schemas, card = load_release(Path(a.dist) if a.dist else None, a.catalog)
    ds = sorted(cat["datasets"], key=lambda d: d["key"])

    files = ["KAGGLE FILE DESCRIPTIONS: on the Data tab, click each file, then the pencil next to 'About this file', "
             "and paste its line.\n"]
    for d in ds:
        files.append(f"{d['key']}/{d['key']}.csv\n{file_description(d)}\n")
    files += [f"{p}\n{t}\n" for p, t in DOC_FILES]
    (out / "kaggle_1_file_descriptions.txt").write_text("\n".join(files), encoding="utf-8")

    cols = ["KAGGLE COLUMN DESCRIPTIONS: on the Data tab, open a CSV, click 'Column' view, then the pencil next to each "
            "column name. The score rises with each file done: start with the big files. (kaggle_5_dataset-metadata.json "
            "holds the same descriptions and types for `kaggle datasets metadata --update`.)\n"]
    for d in sorted(ds, key=lambda d: -int(d["records"])):
        cols.append(f"=== {d['key']}.csv ===")
        for f in (schemas.get(d["key"]) or {}).get("fields") or d.get("fields", []):
            cols.append(f"{f['name']} [{kaggle_type(f)}]: {column_description(f)}")
        cols.append("")
    (out / "kaggle_2_column_descriptions.txt").write_text("\n".join(cols), encoding="utf-8")

    pubs = sorted({d["publisher"] for d in ds})
    prov = ("KAGGLE PROVENANCE: Metadata tab -> Provenance.\n\n"
            "SOURCES (paste into 'Sources'):\n" + "\n".join(f"- {p}" for p in pubs) +
            f"\n\nFull list with licence links: {BASE}catalog.json\n\n"
            "COLLECTION METHODOLOGY (paste into 'Collection methodology'):\n"
            "Each dataset is collected by an open-source collector (https://github.com/priyalifescience/airmed) directly from "
            "the publisher's official API, bulk file or open-data portal. A source is only collected if it is on an approved "
            "list with its licence recorded. Collectors keep only listed fields, check record counts against the publisher's "
            "own totals where one is given, and refuse partial downloads. Every value passes a privacy filter: personal names "
            "and contact details are never published (e.g. trial sponsors that are individuals are blanked). A release is "
            "refused if a dataset shrinks unexpectedly. Each CSV is checked against its typed schema (Airmid Data Standard "
            "ADS-1: https://github.com/priyalifescience/airmed/blob/main/docs/standard/ADS-1.md). The collection runs every "
            "Monday; each file records its collection date. Corrections are logged at https://priyalifescience.com/corrections .\n\n"
            "UPDATE FREQUENCY (Metadata tab): Weekly\n\n"
            "LICENCE (Settings): Other (specified in description)\n")
    (out / "kaggle_3_provenance_and_settings.txt").write_text(prov, encoding="utf-8")

    nb = {"nbformat": 4, "nbformat_minor": 5,
          "metadata": {"kernelspec": {"name": "python3", "display_name": "Python 3", "language": "python"}},
          "cells": [{"cell_type": t, "metadata": {}, "source": s, **({"outputs": [], "execution_count": None} if t == "code" else {})}
                    for t, s in NOTEBOOK_CELLS]}
    (out / "kaggle_4_airmid_starter_notebook.ipynb").write_text(json.dumps(nb, ensure_ascii=False, indent=1), encoding="utf-8")
    meta = dataset_metadata(cat, schemas, card, a.kaggle_id)
    (out / "kaggle_5_dataset-metadata.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    print("wrote 5 files to", out)


if __name__ == "__main__":
    main()
