"""ADS-1 text outputs (Airmid Data Standard v1, sections 2, 9 and 10): data dictionaries, dataset cards, the release
card and llms.txt, written into a built release folder from catalog.json, each dataset's published schema.json and
sources/registry.json. Nothing here is hand-written per dataset: every sentence is either fixed project text or a
registry, schema, catalog or quality-report fact.

    write_docs(dist, catalog, quality=None)
    python -m airmed.docs_out --dist dist/v1      (the same on a built release, e.g. after tools/quality_audit.py)

writes, in `dist` (the release folder, e.g. dist/v1):
  <key>/dictionary.csv   one row per field of <key>/schema.json (DICTIONARY_COLUMNS)
  <key>/README.md        the dataset card: a Hugging Face YAML header, then the 11 sections of ADS-1 section 9
  data_dictionary.csv    every dataset's dictionary rows, in catalog order
  DATA_DICTIONARY.md     the same fields, readable, per dataset (publisher, licence, attribution, licence notes,
                         records, key, then type, unit, vocabulary, missing values and description of each field)
  README.md              the release card: YAML header with one config per dataset, how to use and cite the release,
                         every licence condition the publishers require to be passed on
  llms.txt               a short guide for language-model agents (llmstxt.org format): licences, key files, datasets

Card text comes from the registry "card" block when the dataset has one (motivation, limitations, uses_to_avoid,
personal_data); otherwise the sections hold only registry facts (publisher, endpoint, licence, attribution, field
docs, fields never collected) and fixed project text. Motivation and limitations are never made up. Known limitations
also list the dataset's entries in quality.json (when given or present in `dist`) and the release check (g2.json).

Standard library only. The YAML headers use a small subset (block mappings and sequences, double-quoted strings) that
any YAML parser reads; read_front_matter() parses exactly that subset back (tests, tools).
"""

import csv
import json
import re
from pathlib import Path

from .output import HOMEPAGE, licence_entry, licence_tokens
from .registry import load_registry_document
from .schema import LIST_DELIMITER, ROW_ID, public_schema, string_schema

# Persistent identifiers (ADS-1 section 4.4): the dataset URI <base>/<key>/ and the field URI <base>/<key>/#<field>
# never depend on where a copy of the release is served.
PERSISTENT_BASE = "https://priyalifescience.com/opendata/airmid/v1/"
REPO_URL = "https://github.com/priyalifescience/airmed"
STANDARD_DOC_URL = REPO_URL + "/blob/main/docs/standard/ADS-1.md"
ISSUES_URL = REPO_URL + "/issues/new/choose"
CORRECTIONS_URL = "https://priyalifescience.com/corrections"
CONTACT_EMAIL = "info@priyalifescience.com"
PUBLISHER = "Priya Life Science"
CREDIT = '"Airmid Éireann, Priya Life Science"'

DICTIONARY_COLUMNS = ("dataset", "field", "position", "type", "format", "unit", "currency", "vocabulary", "entity",
                      "required", "pattern", "primary_key", "missing_values", "missing_meaning", "description",
                      "field_uri")

# Hugging Face licence identifiers (huggingface.co/docs/hub/repositories-licenses, read 2026-12-07) for the SPDX ids
# Airmid sources use. Any other id is "other" with license_name and license_link.
HF_LICENCES = {"CC-BY-4.0": "cc-by-4.0", "CC-BY-3.0": "cc-by-3.0", "CC-BY-SA-4.0": "cc-by-sa-4.0",
               "CC0-1.0": "cc0-1.0", "ODbL-1.0": "odbl", "ODC-By-1.0": "odc-by", "PDDL-1.0": "pddl",
               "etalab-2.0": "etalab-2.0"}
HF_RELEASE_LICENCE_NAME = "airmid-per-dataset-licences"

# Hugging Face size_categories buckets (upper bound exclusive).
SIZE_CATEGORIES = ((1_000, "n<1K"), (10_000, "1K<n<10K"), (100_000, "10K<n<100K"), (1_000_000, "100K<n<1M"),
                   (10_000_000, "1M<n<10M"), (100_000_000, "10M<n<100M"), (1_000_000_000, "100M<n<1B"))

# EU Publications Office data-theme authority table (the registry "themes" codes): URI and English label.
THEME_URI = "http://publications.europa.eu/resource/authority/data-theme/"
THEME_LABELS = {"AGRI": "Agriculture, fisheries, forestry and food", "ECON": "Economy and finance",
                "EDUC": "Education, culture and sport", "ENER": "Energy", "ENVI": "Environment",
                "GOVE": "Government and public sector", "HEAL": "Health", "INTR": "International issues",
                "JUST": "Justice, legal system and public safety", "REGI": "Regions and cities",
                "SOCI": "Population and society", "TECH": "Science and technology", "TRAN": "Transport"}

# What the privacy guard does (airmed/privacy.py and the release re-check in airmed/release.py).
PRIVACY_GUARD = ("Every record passes the Airmid Éireann privacy guard: fields whose names suggest people or contacts "
                 "are never selected, and values that contain an email address or a phone number are blanked at "
                 "collection and counted; the release checks every value again and is refused if one is found.")
NOT_MEDICAL_ADVICE = "Nothing here is medical advice."

# Release-level files (ADS-1 section 2.1) in the order the release card and llms.txt list them: (path, what it is).
RELEASE_FILES = (
    ("catalog.json", "every dataset with its source, licence, record count, fields and file links (the simple API)"),
    ("datapackage.json", "Frictionless Data Package (v2) for the whole release, one table per dataset"),
    ("croissant.json", "Croissant 1.1 metadata for the whole collection (each dataset also has its own)"),
    ("data_dictionary.csv", "every field of every dataset: type, unit, vocabulary, missing values, description"),
    ("DATA_DICTIONARY.md", "every field described, readable"),
    ("quality.json", "quality report per dataset (completeness, validity, uniqueness, freshness)"),
    ("quality.md", "the quality report, readable"),
    ("provenance.json", "the weekly run: when and from where each dataset was collected"),
    ("g2.json", "release check per dataset (rows, exact duplicate rows dropped, type, key and placeholder checks)"),
    ("dcat.jsonld", "DCAT-AP metadata (JSON-LD) for data portals"),
    ("dcat.ttl", "DCAT-AP metadata (Turtle)"),
    ("CHANGELOG.md", "record counts compared with the previous release, then the schema changes (gate G7)"),
    ("citation.bib", "citation (BibTeX)"),
    ("citation.ris", "citation (RIS)"),
    ("llms.txt", "a short guide to this folder for language-model agents"),
)
# The language of the values of the datasets whose source publishes them in a language other than English (ISO 639-1),
# for the "language" of the Hugging Face card header: product names, forms, statuses and free text as the source wrote
# them (checked on the 1.8.1 data, 2026-12-07: e.g. "comprimé pelliculé", "Autorisation active"; "Mittel gegen Viren";
# "Legemiddel"; "myyntilupa"; "Lék v jiné síle"). Field names, descriptions and cards are English, so "en" is listed
# too. A dataset not listed here holds English values. (A registry "language" key would be the better home: it needs
# a registry change outside the card blocks.)
VALUE_LANGUAGES = {
    **{k: "fr" for k in ("fr_bdpm_medicines", "fr_bdpm_availability", "fr_bdpm_compositions", "fr_bdpm_has_opinions",
                         "fr_open_medic")},
    **{k: "it" for k in ("it_aifa_clinical_trials", "it_aifa_manufacturing_sites", "it_aifa_medicines_spending",
                         "it_aifa_reimbursed_medicines", "it_aifa_shortages")},
    "cz_sukl_medicines": "cs", "cz_sukl_supply_notices": "cs", "no_fest_medicines": "no", "nl_gip_medicine_use": "nl",
    "fi_fimea_medicines": "fi", "ch_specialities_list": "de",
}


def card_languages(keys) -> list:
    """The card header's "language": "en" first, then the other value languages of these datasets, sorted."""
    return ["en"] + sorted({VALUE_LANGUAGES[k] for k in keys if k in VALUE_LANGUAGES} - {"en"})


# The medicine cross-reference (tools/link_medicines.py), listed when the release folder has it (the weekly run
# publishes without it when that step fails).
LINK_FILES = (
    ("links/medicine_links.csv", "Airmid's own cross-reference of active substances across datasets (CC BY 4.0)"),
    ("links/medicine_links.json", "the same cross-reference as JSON"),
    ("links/schema.json", "Table Schema (v2) of links/medicine_links.csv"),
)
# Per-dataset files (ADS-1 section 2.2): (name, what it is); "{key}" is the dataset key.
DATASET_FILES = (
    ("{key}.csv", "the data (UTF-8, comma, header row; the CSV is the contract)"),
    ("{key}.json", "the same records as one JSON object (lists are JSON arrays)"),
    ("datapackage.json", "Frictionless Data Package (v2) for this dataset"),
    ("schema.json", "Table Schema (v2) of the CSV: types, units, missing values, primary key"),
    ("croissant.json", "Croissant 1.1 metadata for this dataset alone, with its own licence"),
    ("dictionary.csv", "one row per field"),
    ("README.md", "this card"),
)


# ---------------------------------------------------------------------------------------------- small helpers

def size_category(n: int) -> str:
    """The Hugging Face size_categories bucket for n records."""
    for limit, label in SIZE_CATEGORIES:
        if n < limit:
            return label
    return "1B<n<10B"


def hf_licence(licence_id: str, refs: dict, statement_url: str = "") -> dict:
    """YAML licence keys for a dataset card: {"license": <HF id>} when the licence_id is one id that Hugging Face
    lists, else {"license": "other", "license_name": <licence_id lower-cased, spaces as ->, "license_link": <the
    licence text (licence_refs path or SPDX page) for one id, else the source's licence statement URL>}."""
    tokens = licence_tokens(licence_id)
    if len(tokens) == 1 and tokens[0] in HF_LICENCES:
        return {"license": HF_LICENCES[tokens[0]]}
    out = {"license": "other", "license_name": re.sub(r"[^a-z0-9.]+", "-", (licence_id or "unknown").lower()).strip("-")}
    link = licence_entry(tokens[0], refs).get("path") if len(tokens) == 1 else ""
    link = link or statement_url
    if link:
        out["license_link"] = link
    return out


def tag(text: str) -> str:
    """A registry keyword as a Hugging Face tag: lower case, runs of other characters as "-"."""
    return re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")


_URL_RE = re.compile(r"https?://[^\s;,()\[\]<>\"']+")


def urls_in(text) -> list:
    """The http(s) URLs written in a registry text (an endpoint may add a note or list several)."""
    out = []
    for u in _URL_RE.findall(text or ""):
        u = u.rstrip(".:")
        if u not in out:
            out.append(u)
    return out


def source_urls(source: dict) -> list:
    out = urls_in(source.get("endpoint", ""))
    for u in source.get("endpoints") or []:
        for v in urls_in(u):
            if v not in out:
                out.append(v)
    return out


def _cell(text) -> str:
    """Text for a Markdown table cell."""
    return str(text if text is not None else "").replace("\r", " ").replace("\n", " ").replace("|", "\\|")


def _code(text) -> str:
    """Inline code that survives backticks in the text."""
    s = str(text)
    return f"`` {s} ``" if "`" in s else f"`{s}`"


def _yaml_scalar(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    s = json.dumps(str(v), ensure_ascii=False)  # a JSON string is a YAML double-quoted scalar
    return s.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029").replace("\u0085", "\\u0085")


def front_matter(meta: dict) -> str:
    """A YAML header ("---" ... "---") for a dict of scalars, lists of scalars and lists of flat dicts."""
    lines = ["---"]
    for k, v in meta.items():
        if isinstance(v, list):
            if not v:
                lines.append(f"{k}: []")
                continue
            lines.append(f"{k}:")
            for item in v:
                if isinstance(item, dict):
                    for i, (ik, iv) in enumerate(item.items()):
                        lines.append(("- " if i == 0 else "  ") + f"{ik}: {_yaml_scalar(iv)}")
                else:
                    lines.append(f"- {_yaml_scalar(item)}")
        else:
            lines.append(f"{k}: {_yaml_scalar(v)}")
    lines.append("---")
    return "\n".join(lines) + "\n"


def split_front_matter(text: str) -> tuple:
    """(YAML text without the --- lines, the Markdown body) of a card; ("", text) when it has no header."""
    if not text.startswith("---\n"):
        return "", text
    end = text.find("\n---\n", 4)
    if end < 0:
        return "", text
    return text[4:end], text[end + 5:].lstrip("\n")


def _parse_scalar(s: str):
    s = s.strip()
    if s.startswith('"'):
        return json.loads(s)
    if s in ("true", "false"):
        return s == "true"
    if s == "[]":
        return []
    if re.fullmatch(r"-?[0-9]+", s):
        return int(s)
    return s


def read_front_matter(text: str) -> dict:
    """Parse the YAML header that front_matter() writes (that subset only; raises ValueError on anything else)."""
    yaml_text, _ = split_front_matter(text)
    out, key, item = {}, None, None
    for n, line in enumerate(yaml_text.split("\n"), 1):
        if not line.strip():
            continue
        if line.startswith("- "):
            if key is None or not isinstance(out.get(key), list):
                raise ValueError(f"line {n}: list item outside a list")
            rest = line[2:]
            m = re.match(r"([A-Za-z_][A-Za-z0-9_]*): (.*)$", rest)
            if m and not rest.startswith('"'):
                item = {m[1]: _parse_scalar(m[2])}
                out[key].append(item)
            else:
                item = None
                out[key].append(_parse_scalar(rest))
        elif line.startswith("  "):
            m = re.match(r"  ([A-Za-z_][A-Za-z0-9_]*): (.*)$", line)
            if not m or item is None:
                raise ValueError(f"line {n}: unexpected indentation")
            item[m[1]] = _parse_scalar(m[2])
        else:
            m = re.match(r"([A-Za-z_][A-Za-z0-9_]*):(?: (.*))?$", line)
            if not m:
                raise ValueError(f"line {n}: not a key")
            key, item = m[1], None
            out[key] = [] if m[2] is None else _parse_scalar(m[2])
    return out


def cadence_text(cadence: str) -> str:
    if not cadence or cadence == "P7D":
        return "weekly (every 7 days, ISO 8601 P7D)"
    m = re.fullmatch(r"P([0-9]+)D", cadence)
    return f"every {m[1]} days (ISO 8601 {cadence})" if m else f"ISO 8601 period {cadence}"


def _type_text(f: dict) -> str:
    t = f.get("type", "string")
    if t == "list":
        return f'list of {f.get("itemType", "string")} (joined with "{f.get("delimiter", LIST_DELIMITER)}")'
    if f.get("format") == "uri":
        return f"{t} (URI)"
    return t


def _missing_values(f: dict) -> list:
    return [v for v in f.get("missingValues") or [] if v != ""]


def _missing_meaning(f: dict) -> dict:
    mm = f.get("x_missing_meaning")
    return mm if isinstance(mm, dict) else {}


def _plural(n: int, word: str, plural: str = None) -> str:
    return f"{n:,} {word if n == 1 else (plural or word + 's')}"


def publisher_name(publisher: str) -> str:
    """A publisher without its qualifiers ("U.S. Food and Drug Administration (openFDA, FAERS)" -> "U.S. Food and
    Drug Administration"), as tools/data_archive.py lists sources."""
    return (publisher or "").split(",")[0].split(" (")[0].strip()


def publisher_names(publishers) -> list:
    """The distinct publishers of a release, sorted: publisher_name() of each, a joint publisher ("European
    Commission / Publications Office of the European Union") counted as each of its parts, and a name written with
    and without "U.S. " counted once (as "U.S. ...", the longer form the registry also uses)."""
    names = set()
    for p in publishers:
        for part in publisher_name(p).split(" / "):
            if part.strip():
                names.add(part.strip())
    names = {n for n in names if f"U.S. {n}" not in names}
    return sorted(names, key=str.lower)


# ---------------------------------------------------------------------------------------------- data dictionary

def dictionary_rows(key: str, schema: dict, base: str = PERSISTENT_BASE) -> list:
    """The dictionary rows (dicts keyed by DICTIONARY_COLUMNS) for a dataset's published schema.

    required = "true" when the field has the required constraint or is part of the primary key (Table Schema:
    primary-key fields are non-null); missing_values = the field's legacy placeholders read as missing (the empty
    cell is missing everywhere and is not listed), joined with "; "; missing_meaning = codes that look like missing
    but are values, as a JSON object {code: meaning} (meanings may contain "; ")."""
    pk = schema.get("primaryKey") or []
    if isinstance(pk, str):
        pk = [pk]
    rows = []
    for i, f in enumerate(schema.get("fields", []), 1):
        cons = f.get("constraints") or {}
        name = f["name"]
        rows.append({
            "dataset": key,
            "field": name,
            "position": str(i),
            "type": f.get("type", "string"),
            "format": f.get("format", ""),
            "unit": f.get("x_unit", ""),
            "currency": f.get("x_currency", ""),
            "vocabulary": f.get("x_vocabulary", ""),
            "entity": f.get("x_entity", ""),
            "required": "true" if cons.get("required") or name in pk else "false",
            "pattern": cons.get("pattern", ""),
            "primary_key": "true" if name in pk else "false",
            "missing_values": "; ".join(_missing_values(f)),
            "missing_meaning": json.dumps(_missing_meaning(f), ensure_ascii=False) if _missing_meaning(f) else "",
            "description": f.get("description", ""),
            "field_uri": f"{base}{key}/#{name}",
        })
    return rows


def write_dictionary_csv(path: Path, rows) -> None:
    """A dictionary CSV in the dialect of the data CSVs (UTF-8 without BOM, comma, minimal quoting, CRLF)."""
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(DICTIONARY_COLUMNS)
        for r in rows:
            w.writerow([r.get(c, "") for c in DICTIONARY_COLUMNS])


def _key_text(schema: dict) -> str:
    pk = schema.get("primaryKey") or []
    if isinstance(pk, str):
        pk = [pk]
    if pk == [ROW_ID]:
        text = (f"no natural key: {_code(ROW_ID)}, a content-derived id (the first 16 hex characters of the SHA-256 "
                f"of the row), identifies each row")
    elif pk:
        text = " + ".join(_code(p) for p in pk) + " (unique and non-empty in every row)"
    else:
        text = "none declared"
    nk = schema.get("x_natural_key")
    if nk:
        text += "; " + " + ".join(_code(p) for p in nk) + " are unique together where filled (natural key)"
    return text


def data_dictionary_md(catalog: dict, schemas: dict) -> str:
    """DATA_DICTIONARY.md: what release.py wrote before ADS-1 phase F (publisher, licence, attribution, licence
    notes, records and each field's description) plus, from the schema, the key and each field's type, unit,
    vocabulary and missing values."""
    out = ["# Airmid Éireann: data dictionary", "",
           f"Release {catalog.get('release', '')}. Every field of every dataset. The same rows, machine-readable: "
           "`data_dictionary.csv` (all datasets) and `<dataset>/dictionary.csv`.", "",
           "An empty cell is a missing value. The \"Missing values\" column lists the other cells read as missing "
           "(legacy placeholders, marked \"read as missing\") and codes that look like missing but are values "
           "(`code` = meaning).", ""]
    for d in catalog.get("datasets", []):
        schema = schemas.get(d["key"]) or {}
        out += [f"## `{d['key']}`: {d['title']}", "",
                f"Publisher: {d.get('publisher', '')}. Licence: [{d.get('licence', '')}]({d.get('licence_url', '')}).",
                f"Attribution: {d.get('attribution', '')}", *(f"Licence note: {n}" for n in d.get("licence_notes") or []),
                f"Records: {int(d.get('records', 0)):,}", f"Key: {_key_text(schema)}", "",
                "| Field | Type | Unit | Vocabulary | Missing values | Description |", "|---|---|---|---|---|---|"]
        for f in schema.get("fields", []):
            unit = " ".join(x for x in (f.get("x_unit", ""), f.get("x_currency", "")) if x)
            missing = [f"{_code(v)} (read as missing)" for v in _missing_values(f)]
            missing += [f"{_code(k)} = {v}" for k, v in _missing_meaning(f).items()]
            vocab = f.get("x_vocabulary", "")
            if f.get("x_entity") == "organisation":
                vocab = (vocab + "; " if vocab else "") + "organisation names"
            out.append(f"| {_code(f['name'])} | {_cell(_type_text(f))} | {_cell(unit)} | {_cell(vocab)} | "
                       f"{_cell('; '.join(missing))} | {_cell(f.get('description', ''))} |")
        out.append("")
    return "\n".join(out)


# ---------------------------------------------------------------------------------------------- dataset card

def _pct(ratio: float) -> str:
    """A share as a percentage that never rounds a miss up to 100% ("99.97%", not "100.0%")."""
    for digits in (1, 2, 3):
        text = f"{ratio * 100:.{digits}f}"
        if float(text) < 100 or ratio >= 1:
            return text + "%"
    return "more than 99.999%"


def _quality_lines(q: dict) -> list:
    """Known-limitation lines from one dataset's quality.json entry (ADS-1 section 8 shape; keys it lacks are
    skipped)."""
    lines = []
    issues = [str(i) for i in q.get("known_issues") or []]
    lines += issues
    fr = q.get("freshness") or {}
    if fr.get("stale"):
        reason = fr.get("stale_reason") or (f"older than its expected cadence (retrieved "
                                            f"{str(fr.get('retrieved', ''))[:10]})")
        if reason not in issues:  # a documented outage is a known issue already
            lines.append(f"Stale at this release: {reason.rstrip('.')}.")
    if q.get("pk_unique") is False:
        lines.append("The primary key is not unique in this release"
                     + (f" ({q['pk_problem']})" if q.get("pk_problem") else "") + "; see `quality.json`.")
    for field, ph in (q.get("placeholders") or {}).items():
        if not isinstance(ph, dict):
            continue
        vals = [f"{_code(v)} ({n:,} rows)" if isinstance(n, int) else _code(v)
                for v, n in ph.items() if v != "until"]
        if vals:
            until = f"; to be blanked by {ph['until']}" if ph.get("until") else ""
            lines.append(f"{_code(field)}: legacy placeholder {', '.join(vals)} means missing{until}.")
    empty = q.get("always_empty") or []
    if empty:
        lines.append("Always empty in this release: " + ", ".join(_code(e) for e in empty) + ".")
    for field, cv in (q.get("code_validity") or {}).items():
        ratio = cv.get("valid_ratio") if isinstance(cv, dict) else None
        if isinstance(ratio, (int, float)) and ratio < 1:
            ex = cv.get("examples_invalid") or []
            vocab = cv.get("vocabulary") or "declared"
            lines.append(f"{_code(field)}: {_pct(ratio)} of values match the {vocab} pattern"
                         + (f" (not matching, e.g. {', '.join(_code(e) for e in ex[:3])})" if ex else "") + ".")
    return lines


def dataset_card(d: dict, schema: dict, source: dict, ctx: dict, pkg: dict = None, quality: dict = None,
                 g2: dict = None) -> str:
    """README.md for one dataset folder. d = its catalog.json entry; schema = its published schema.json; source =
    its registry entry; ctx = release facts (write_docs builds it); pkg = its datapackage.json; quality = its
    quality.json entry; g2 = its g2.json entry."""
    key, title = d["key"], d["title"]
    source, pkg, quality, g2 = source or {}, pkg or {}, quality or {}, g2 or {}
    card = source.get("card") or {}
    rai = source.get("rai") or {}
    refs = ctx["refs"]
    n = int(d.get("records", 0))
    fields = schema.get("fields", [])
    retrieved = str(d.get("retrieved", ""))[:10]
    version = d.get("version") or ctx["version"]
    base = ctx["base_url"]
    publisher = d.get("publisher") or source.get("publisher", "")
    licence_id = d.get("licence_id") or source.get("licence_id", "")
    keywords = list(d.get("keywords") or source.get("keywords") or [])

    tags = ["tabular"]
    for k in keywords:
        t = tag(k)
        if t and t not in tags:
            tags.append(t)
    tags += [t for t in ("pandas", "mlcroissant") if t not in tags]
    meta = {"pretty_name": title, **hf_licence(licence_id, refs, d.get("licence_url", "")),
            "language": card_languages([key]),
            "tags": tags, "size_categories": [size_category(n)],
            "configs": [{"config_name": "default", "data_files": f"{key}.csv"}],
            "source_datasets": source_urls(source) or urls_in(d.get("source_endpoint", ""))}

    doi = ctx["concept_doi"]
    vdoi = ctx.get("version_doi")
    L = [front_matter(meta), f"# {title}", ""]
    L += [f"Dataset `{key}` of Airmid Éireann, Ireland's open pharma data project by {PUBLISHER}. "
          f"Data version {version} (standard ADS-1).", ""]
    files = [f"[{name.format(key=key)}]({name.format(key=key)})" for name, _ in DATASET_FILES if name != "README.md"]
    listed = {name.format(key=key) for name, _ in DATASET_FILES}
    files += [f"[{n}]({n})" for n in (str(f.get("url", "")).rsplit("/", 1)[-1] for f in d.get("files") or [])
              if n and n not in listed]  # extra tables, e.g. org_groups/aliases.csv
    L +=["Files: " + " · ".join(files) + f". Live copy: {base}{key}/", ""]

    # 1. Summary
    lic_short = licence_id or d.get("licence", "")
    L += ["## 1. Summary", "",
          f"{title}. {n:,} records from {publisher}, retrieved on {retrieved} and released by Airmid Éireann, the "
          f"open pharma data project of {PUBLISHER}, as CSV and JSON with a typed Table Schema, a data dictionary "
          f"and Croissant metadata. Licence: {lic_short}. Data version {version}.", "",
          f"- Records: {n:,}", f"- Fields: {len(fields)}", f"- Retrieved: {retrieved}",
          f"- Dataset URI: {PERSISTENT_BASE}{key}/",
          f"- DOI: [{vdoi}](https://doi.org/{vdoi}) (this version)" if vdoi else
          f"- DOI: [{doi}](https://doi.org/{doi}) (Airmid Éireann, all versions)", ""]

    # 2. Motivation
    L += ["## 2. Motivation", ""]
    if card.get("motivation"):
        L += [card["motivation"], ""]
    else:
        L += [f"Airmid Éireann carries this dataset as part of its collection: {ctx['release_description']}", ""]
    if keywords:
        L += ["Keywords: " + ", ".join(keywords) + ".", ""]
    themes = [f"{THEME_LABELS.get(t, t)} ({t})" for t in source.get("themes") or []]
    if themes:
        L += ["Themes (EU data themes): " + ", ".join(themes) + ".", ""]

    # 3. Composition
    L += ["## 3. Composition", "",
          f"{_plural(n, 'row')}, {_plural(len(fields), 'field')}. Key: {_key_text(schema)}.", ""]
    if schema.get("x_keep_exact_duplicates"):
        L += [f"Identical rows are kept as separate records here: {schema['x_keep_exact_duplicates']}", ""]
    L += ["| # | Field | Type | Unit | Vocabulary | Description |", "|---|---|---|---|---|---|"]
    for i, f in enumerate(fields, 1):
        typ = _type_text(f)
        if f.get("x_entity") == "organisation":
            typ += ", organisation names"
        cons = f.get("constraints") or {}
        if cons.get("pattern"):
            typ += f", pattern {_code(cons['pattern'])}"
        unit = " ".join(x for x in (f.get("x_unit", ""), f.get("x_currency", "")) if x)
        L.append(f"| {i} | {_code(f['name'])} | {_cell(typ)} | {_cell(unit)} | {_cell(f.get('x_vocabulary', ''))} "
                 f"| {_cell(f.get('description', ''))} |")
    L.append("")
    L += ["Missing values: an empty cell in the CSV (null in the JSON copy) is missing.", ""]
    for f in fields:
        extra = _missing_values(f)
        if extra:
            until = f" (legacy {'placeholder' if len(extra) == 1 else 'placeholders'}, to be blanked by " \
                    f"{f['x_airmid_placeholder_until']})" if f.get("x_airmid_placeholder_until") else ""
            L.append(f"- {_code(f['name'])}: {', '.join(_code(v) for v in extra)} also "
                     f"{'means' if len(extra) == 1 else 'mean'} missing{until}.")
        for code, meaning in _missing_meaning(f).items():
            meaning = str(meaning).strip()
            L.append(f"- {_code(f['name'])}: {_code(code)} is a value, not missing: {meaning}"
                     + ("" if meaning.endswith((".", "!", "?")) else "."))
    if L[-1] != "":
        L.append("")

    # 4. Collection
    L += ["## 4. Collection", "", f"- Publisher: {publisher}", f"- Source: {d.get('source_endpoint') or source.get('endpoint', '')}"]
    if rai.get("collection_type"):
        L.append(f"- How: {rai['collection_type']}")
    if rai.get("timeframe"):
        L.append(f"- Time frame: {rai['timeframe']}")
    L.append(f"- Refreshed: {cadence_text(source.get('cadence', ''))}")
    L.append(f"- Retrieved for this release: {d.get('retrieved', '')}")
    src_version = ((pkg.get("sources") or [{}])[0] or {}).get("version") or \
        (quality.get("freshness") or {}).get("source_updated")
    if src_version:
        L.append(f"- Source file date: {src_version}")
    if d.get("first_released") or source.get("first_released"):
        L.append(f"- First released by Airmid Éireann: {d.get('first_released') or source.get('first_released')}")
    spatial = d.get("spatial") or source.get("spatial") or []
    if spatial:
        meanings = ctx.get("spatial_values") or {}
        L.append("- Area covered: " + ", ".join(f"{s} ({meanings[s].split(':')[0]})" if s in meanings else s
                                                for s in spatial))
    if d.get("browse_url") and d["browse_url"] != HOMEPAGE:
        L.append(f"- On the website: {d['browse_url']}")
    L.append("")

    # 5. Preprocessing
    L += ["## 5. Preprocessing", "",
          "The source statement for this dataset (from the Airmid registry; it records how Airmid Éireann changed "
          "the data):", "", "> " + " ".join(str(d.get("attribution", "")).split()), ""]
    never = source.get("fields_never") or []
    if never:
        L += ["Never collected: " + "; ".join(never) + ".", ""]
    at_release = []
    dropped = int(d.get("exact_duplicates_dropped") or 0)
    if dropped:
        at_release.append(f"{_plural(dropped, 'exact duplicate row')} (identical in every column) dropped, first copy kept.")
    names = [f["name"] for f in fields]
    if ROW_ID in names:
        at_release.append(f"{_code(ROW_ID)} added as the last column (no natural key).")
    org = [x for x in names if x.endswith("_org_group")]
    if org:
        at_release.append("Organisation-group columns added at the end: " + ", ".join(_code(x) for x in org) + ".")
    blanked = int((pkg.get("airmed") or {}).get("values_blanked_by_privacy_guard") or 0)
    if blanked:
        by = (pkg.get("airmed") or {}).get("blanked_by_field") or {}
        at_release.append(f"{_plural(blanked, 'value')} blanked by the privacy guard"
                          + (" (" + ", ".join(f"{_code(k)} {v:,}" for k, v in by.items()) + ")" if by else "") + ".")
    if at_release:
        L += ["Changed at collection or release by Airmid Éireann:", "", *(f"- {x}" for x in at_release), ""]

    # 6. Uses
    L += ["## 6. Uses", ""]
    avoid = card.get("uses_to_avoid") or ""
    if avoid:
        L += [f"Uses to avoid: {avoid}", ""]
    L += ["Use the data under its licence and with the attribution and licence notes in section 9."
          + ("" if "medical advice" in avoid.lower() else f" {NOT_MEDICAL_ADVICE}"), ""]

    # 7. Personal and sensitive data
    L += ["## 7. Personal and sensitive data", ""]
    if card.get("personal_data"):
        L += [card["personal_data"], ""]
    L += [PRIVACY_GUARD, ""]

    # 8. Known limitations
    L += ["## 8. Known limitations", ""]
    lim = []
    if card.get("limitations"):
        lim.append(card["limitations"])
    lim += _quality_lines(quality)
    for w in g2.get("warnings") or []:
        lim.append(f"Release check (g2.json): {w}")
    if lim:
        L += [f"- {x}" for x in lim] + [""]
    else:
        L += ["None recorded for this release. See `quality.json` at the release root for completeness, validity "
              "and freshness figures.", ""]

    # 9. Licence and attribution
    L += ["## 9. Licence and attribution", "", f"- Licence: {d.get('licence') or source.get('licence', '')}"]
    for t in licence_tokens(licence_id):
        e = licence_entry(t, refs)
        L.append(f"- Licence id: {_code(t)}" + (f", {e['title']}" if e.get("title") else "")
                 + (f": {e['path']}" if e.get("path") else ""))
    if d.get("licence_url"):
        L.append(f"- Licence statement: {d['licence_url']}")
    quotes = source.get("licence_quotes") or {}
    for name, url in (source.get("licence_urls") or {}).items():
        if url != d.get("licence_url") or quotes.get(name):
            L.append(f"- Licence terms ({name.replace('_', ' ')}): {url}"
                     + (f', which state: "{quotes[name]}"' if quotes.get(name) else ""))
    for name, quote in quotes.items():
        if name not in (source.get("licence_urls") or {}):
            L.append(f'- Licence terms ({name.replace("_", " ")}) state: "{quote}"')
    L += [f"- Attribution: {d.get('attribution', '')}"]
    notes = d.get("licence_notes") or []
    if notes:
        L += ["", "Licence notes (conditions and disclaimers the publisher requires to be passed on with the data):", ""]
        L += [f"- {x}" for x in notes]
    L += ["", f"Please credit the original source and {CREDIT}.", ""]

    # 10. Maintenance
    L += ["## 10. Maintenance", "",
          f"Refreshed {cadence_text(source.get('cadence', ''))} by the open-source collectors at {REPO_URL}. "
          f"The live copy at {base}{key}/ is replaced by each release; `quality.json` at the release root gives "
          "the age of every dataset.", "",
          f"Found an error? Use the issue forms ({ISSUES_URL}) or email {CONTACT_EMAIL}. Corrections are logged at "
          f"{CORRECTIONS_URL}.", ""]

    # 11. Cite
    year = str(ctx.get("release", ""))[:4]
    cite_doi = vdoi or doi
    L += ["## 11. Cite", "",
          f"{PUBLISHER} ({year}). Airmid Éireann: Ireland's Open Pharma Data Project. Dataset `{key}`: {title}. "
          f"Data version {version}. https://doi.org/{cite_doi}. {base}{key}/", "",
          "Credit the original source too, with the attribution in section 9. BibTeX and RIS citations of the "
          "release: `citation.bib`, `citation.ris` at the release root.", ""]
    return "\n".join(L)


# ---------------------------------------------------------------------------------------------- release card

def release_card(catalog: dict, ctx: dict, quality: dict = None) -> str:
    """README.md of the release: the Hugging Face YAML header with one config per dataset, then what README.md held
    before ADS-1 phase F (description, release, data version, files, licence and credit, every dataset's licence
    conditions, the citation line) arranged in the dataset-card sections."""
    ds = catalog.get("datasets", [])
    total = sum(int(d.get("records", 0)) for d in ds)
    now = catalog.get("release", "")
    version = catalog.get("version") or ctx["version"]
    base = ctx["base_url"]
    doi = ctx["concept_doi"]
    vdoi = ctx.get("version_doi")
    tags = ["tabular"] + [t for t in (tag(k) for k in ctx["release_keywords"]) if t and t != "tabular"]
    tags += [t for t in ("pandas", "mlcroissant") if t not in tags]
    meta = {"pretty_name": ctx["release_title"], "license": "other", "license_name": HF_RELEASE_LICENCE_NAME,
            "license_link": f"{base}catalog.json", "language": card_languages(d["key"] for d in ds), "tags": tags,
            "size_categories": [size_category(total)],
            "configs": [{"config_name": d["key"], "data_files": f"{d['key']}/{d['key']}.csv"} for d in ds]}
    publishers = publisher_names(d.get("publisher", "") for d in ds if d.get("publisher"))
    L = [front_matter(meta), f"# {ctx['release_title']}", "",
         "Open datasets on medicines, clinical trials, approvals, shortages and the pharma industry, collected by",
         f"[{PUBLISHER}]({HOMEPAGE}) from official public sources.", "",
         f"Release: {now}", "", f"Data version: {version} (standard: {ctx['standard']})", "",
         f"The rules every file follows (types, missing values, keys, versions, licences) are the Airmid Data "
         f"Standard ADS-1: {STANDARD_DOC_URL}", ""]

    L += ["## Files", ""]
    old = {  # the lines README.md had before ADS-1 phase F, kept word for word
        "catalog.json": "- `catalog.json`: every dataset with its source, licence, record count, fields and file links (the simple API)",
        "datapackage.json": "- `datapackage.json`: Frictionless Data Package (v2) for the whole release, one table per dataset",
        "g2.json": "- `g2.json`: release check per dataset (rows, exact duplicate rows dropped, type, key and placeholder checks)",
        "DATA_DICTIONARY.md": "- `DATA_DICTIONARY.md`: every field described",
    }
    for name, what in RELEASE_FILES + tuple(f for f in LINK_FILES if ctx.get("has_links")):
        L.append(old.get(name) or f"- `{name}`: {what}")
    L += ["- `<dataset>/<dataset>.csv` and `.json`: the data",
          "- `<dataset>/datapackage.json`: Frictionless Data Package (v2) for one dataset",
          "- `<dataset>/schema.json`: Table Schema (v2) of the CSV: field types, units, missing values and primary key",
          "- `<dataset>/croissant.json`: Croissant 1.1 metadata for one dataset, with its own licence",
          "- `<dataset>/README.md`: the dataset card (what it holds, where it comes from, licence, limitations, how to cite)",
          "- `<dataset>/dictionary.csv`: one row per field", ""]

    # 1. Summary
    L += ["## 1. Summary", "",
          f"{_plural(len(ds), 'dataset')} and {total:,} records from {_plural(len(publishers), 'publisher')}, "
          f"refreshed weekly. Each dataset keeps its source's licence. DOI: [{doi}](https://doi.org/{doi}) "
          "(all versions)" + (f"; this version: [{vdoi}](https://doi.org/{vdoi})" if vdoi else "") + ".", ""]
    # 2. Motivation
    L += ["## 2. Motivation", "", ctx["release_description"], ""]
    # 3. Composition
    L += ["## 3. Composition", "", "| Dataset | Title | Records | Licence | Card |", "|---|---|---|---|---|"]
    for d in ds:
        L.append(f"| {_code(d['key'])} | {_cell(d['title'])} | {int(d.get('records', 0)):,} | "
                 f"{_cell(d.get('licence_id') or d.get('licence', ''))} | [README]({d['key']}/README.md) |")
    L += ["", "Every field of every dataset is in `data_dictionary.csv`. An empty cell is a missing value.", ""]
    # 4. Collection
    L += ["## 4. Collection", "",
          f"Collected by open-source collectors ({REPO_URL}) from each publisher's official API, bulk file or open-data "
          "portal; each dataset card names its source. Publishers: " + "; ".join(publishers) + ".", ""]
    # 5. Preprocessing
    dropped = sum(int(d.get("exact_duplicates_dropped") or 0) for d in ds)
    L += ["## 5. Preprocessing", "",
          "Each dataset card quotes its source statement, which records how Airmid Éireann changed the data. At "
          f"release, exact duplicate rows are dropped ({dropped:,} in this release), a dataset without a natural key "
          f"gets the content-derived `{ROW_ID}` as its last column, and every CSV is checked against its schema "
          "(`g2.json`).", ""]
    # 6. Uses
    L += ["## 6. Uses", "", "Each dataset card lists uses to avoid where the publisher states them. " + NOT_MEDICAL_ADVICE, ""]
    # 7. Personal and sensitive data
    L += ["## 7. Personal and sensitive data", "", PRIVACY_GUARD, ""]
    # 8. Known limitations
    L += ["## 8. Known limitations", ""]
    summary = (quality or {}).get("summary") or {}
    if summary.get("stale"):
        L += ["Stale at this release: " + ", ".join(_code(k) for k in summary["stale"]) + ".", ""]
    L += ["Each dataset card lists its own limitations; `quality.json` gives completeness, validity, uniqueness and "
          "freshness per dataset.", ""]
    # 9. Licence and credit (the text README.md had, word for word)
    L += ["## 9. Licence and credit", "",
          ctx["licence_summary"] + " The licence, its link and the attribution to use are listed for every dataset in",
          "`catalog.json`, `DATA_DICTIONARY.md` and the dataset's `datapackage.json`. Please credit the original source and",
          '"Airmid Éireann, Priya Life Science". Nothing here is medical advice.', ""]
    if any(d.get("licence_notes") for d in ds):
        L += ["### Licence conditions and disclaimers", "",
              "These datasets carry conditions or notices that their publishers require to be passed on with the data:", ""]
        for d in ds:
            if d.get("licence_notes"):
                L += [f"#### `{d['key']}`: {d['title']}", "", *(f"- {x}" for x in d["licence_notes"]), ""]
    # 10. Maintenance
    L += ["## 10. Maintenance", "",
          f"Refreshed weekly; the live release is {base} and each release replaces it. Found an error? Use the issue "
          f"forms ({ISSUES_URL}) or email {CONTACT_EMAIL}. Corrections are logged at {CORRECTIONS_URL}.", ""]
    # 11. Cite (the line README.md had, then the DOI)
    L += ["## 11. Cite", "",
          f"{PUBLISHER} ({now[:4]}). Airmid Éireann: Ireland's Open Pharma Data Project. {base}catalog.json", "",
          f"DOI: https://doi.org/{doi} (all versions)" + (f"; this version: https://doi.org/{vdoi}" if vdoi else "")
          + ". BibTeX: `citation.bib`; RIS: `citation.ris`.", ""]
    return "\n".join(L)


# ---------------------------------------------------------------------------------------------- llms.txt

def llms_txt(catalog: dict, ctx: dict) -> str:
    """llms.txt for the data folder (llmstxt.org format: H1, a blockquote summary, notes, then link lists)."""
    ds = catalog.get("datasets", [])
    total = sum(int(d.get("records", 0)) for d in ds)
    base = ctx["base_url"]
    version = catalog.get("version") or ctx["version"]
    L = [f"# {ctx['release_title']}", "",
         f"> {ctx['release_description']} {_plural(len(ds), 'dataset')}, {total:,} records; release "
         f"{catalog.get('release', '')}, data version {version}, standard ADS-1. {ctx['licence_summary']}", "",
         f"- Each dataset folder ({base}<key>/) holds `<key>.csv` (the contract: UTF-8, comma, header row), "
         "`<key>.json` (the same records), `schema.json` (Table Schema v2: types, units, missing values, primary "
         "key), `datapackage.json`, `croissant.json`, `dictionary.csv` and `README.md` (the dataset card).",
         "- An empty CSV cell is missing (null in JSON). List cells are joined with \"; \" (real arrays in the JSON "
         "copy). A column typed date holds YYYY-MM-DD. Codes and identifiers are strings: keep leading zeros. "
         "Each column's type, unit and meaning: `schema.json` or `data_dictionary.csv`.",
         f"- Licences differ per dataset (listed below and in catalog.json). Credit the original source and {CREDIT}. "
         f"{NOT_MEDICAL_ADVICE}",
         f"- The rules: Airmid Data Standard ADS-1, {STANDARD_DOC_URL}", "",
         "## Release files", ""]
    for name in ("catalog.json", "datapackage.json", "croissant.json", "quality.json", "data_dictionary.csv",
                 "README.md", "provenance.json"):
        what = dict(RELEASE_FILES).get(name) or "the release card: how to use, licences, how to cite"
        L.append(f"- [{name}]({base}{name}): {what}")
    # every licence id the datasets use, once, with its terms (the root datapackage.json lists the same)
    used = {}
    for d in ds:
        for t in licence_tokens(d.get("licence_id", "")):
            used[t] = used.get(t, 0) + 1
    if used:
        L += ["", "## Licences", ""]
        for t, n in used.items():
            e = licence_entry(t, ctx["refs"])
            text = f"{t}" + (f": {e['title']}" if e.get("title") else "")
            L.append(f"- [{text}]({e['path']}) ({_plural(n, 'dataset')})" if e.get("path")
                     else f"- {text} ({_plural(n, 'dataset')})")
    L += ["", "## Datasets", ""]
    for d in ds:
        lic = d.get("licence_id") or d.get("licence", "")
        L.append(f"- [{d['key']}]({base}{d['key']}/README.md): {d['title']}. {int(d.get('records', 0)):,} records; "
                 f"licence {lic}; CSV {base}{d['key']}/{d['key']}.csv")
    L += ["", "## Optional", ""]
    for name in ("DATA_DICTIONARY.md", "quality.md", "dcat.jsonld", "CHANGELOG.md", "citation.bib"):
        L.append(f"- [{name}]({base}{name}): {dict(RELEASE_FILES)[name]}")
    L.append(f"- [Source code]({REPO_URL}): collectors and release builder (EUPL-1.2)")
    return "\n".join(L) + "\n"


# ---------------------------------------------------------------------------------------------- write_docs

def _read_json(path: Path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write_text(path: Path, text: str) -> None:
    """UTF-8 with LF line ends on every system, so a release built anywhere is byte-identical."""
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _base_url(catalog: dict, fallback: str) -> str:
    url = catalog.get("datapackage_url") or ""
    if url.endswith("datapackage.json"):
        return url[: -len("datapackage.json")]
    for d in catalog.get("datasets", []):
        for f in d.get("files") or []:
            suffix = f"{d['key']}/{f.get('url', '').rsplit('/', 1)[-1]}"
            if f.get("url", "").endswith(suffix):
                return f["url"][: -len(suffix)]
    return fallback


def _schema_for(dist: Path, d: dict, schema_dir, sources) -> dict:
    """The dataset's published schema.json; else the schema built from sources/schemas; else every catalog field as
    a string (a catalog from before ADS-1)."""
    s = _read_json(dist / d["key"] / "schema.json")
    if isinstance(s, dict) and s.get("fields"):
        return s
    try:
        return public_schema(d["key"], schema_dir=schema_dir, sources=sources)
    except (FileNotFoundError, KeyError):
        s = string_schema([f["name"] for f in d.get("fields") or []])
        docs = {f["name"]: f.get("description", "") for f in d.get("fields") or []}
        for f in s["fields"]:
            if docs.get(f["name"]):
                f["description"] = docs[f["name"]]
        return s


def write_docs(dist: Path, catalog: dict, quality: "dict | None" = None, *, registry_document: dict = None,
               schema_dir=None, version_doi: str = None, base_url: str = None) -> dict:
    """Write the ADS-1 text outputs into the release folder `dist` (see the module docstring).

    catalog = the release's catalog.json; quality = quality.json (read from dist when not given and present);
    registry_document = the whole sources/registry.json (read when not given); version_doi = the Zenodo version DOI
    of this release when it exists (the concept DOI is cited otherwise); base_url = where the release is served
    (taken from catalog.json when not given). Returns {"datasets", "dictionary_rows", "files"}."""
    from . import release as rel  # here, not at import time: release.py imports this module
    dist = Path(dist)
    doc = registry_document if registry_document is not None else load_registry_document()
    sources = doc.get("sources") or {}
    refs = doc.get("licence_refs") or {}
    if isinstance(refs, list):
        refs = {(e.get("id") or e.get("licence_id")): e for e in refs if isinstance(e, dict)}
    if quality is None:
        quality = _read_json(dist / "quality.json")
    g2 = _read_json(dist / "g2.json") or {}
    ctx = {"base_url": base_url or _base_url(catalog, rel.BASE_URL), "version": catalog.get("version", ""),
           "release": catalog.get("release", ""), "concept_doi": rel.CONCEPT_DOI, "version_doi": version_doi,
           "refs": refs, "spatial_values": {k: v for k, v in (doc.get("spatial_values") or {}).items()
                                            if not k.startswith("_")},
           "release_title": rel.RELEASE_TITLE, "release_description": rel.RELEASE_DESCRIPTION,
           "release_keywords": rel.RELEASE_KEYWORDS, "licence_summary": rel.LICENCE_SUMMARY,
           "standard": rel.STANDARD, "has_links": (dist / LINK_FILES[0][0]).exists()}

    schemas, all_rows, written = {}, [], []
    for d in catalog.get("datasets", []):
        key = d["key"]
        folder = dist / key
        folder.mkdir(parents=True, exist_ok=True)
        schema = schemas[key] = _schema_for(dist, d, schema_dir, sources)
        rows = dictionary_rows(key, schema)
        write_dictionary_csv(folder / "dictionary.csv", rows)
        all_rows += rows
        card = dataset_card(d, schema, sources.get(key) or {}, ctx, pkg=_read_json(folder / "datapackage.json"),
                            quality=((quality or {}).get("datasets") or {}).get(key),
                            g2=(g2.get("datasets") or {}).get(key))
        _write_text(folder / "README.md", card)
        written += [f"{key}/dictionary.csv", f"{key}/README.md"]
    write_dictionary_csv(dist / "data_dictionary.csv", all_rows)
    _write_text(dist / "DATA_DICTIONARY.md", data_dictionary_md(catalog, schemas))
    _write_text(dist / "README.md", release_card(catalog, ctx, quality))
    _write_text(dist / "llms.txt", llms_txt(catalog, ctx))
    written += ["data_dictionary.csv", "DATA_DICTIONARY.md", "README.md", "llms.txt"]
    return {"datasets": len(schemas), "dictionary_rows": len(all_rows), "files": written}


def main(argv=None) -> int:
    """python -m airmed.docs_out --dist dist/v1 [--version-doi 10.5281/zenodo.N]: (re)write the text outputs of a
    built release, e.g. after tools/quality_audit.py has written quality.json, so the cards list its findings."""
    import argparse
    ap = argparse.ArgumentParser(prog="python -m airmed.docs_out", description=main.__doc__)
    ap.add_argument("--dist", required=True, help="release folder (with catalog.json)")
    ap.add_argument("--version-doi", help="Zenodo version DOI of this release, when it exists")
    a = ap.parse_args(argv)
    dist = Path(a.dist)
    catalog = _read_json(dist / "catalog.json")
    if not isinstance(catalog, dict):
        ap.error(f"{dist / 'catalog.json'} not found or not JSON")
    res = write_docs(dist, catalog, version_doi=a.version_doi)
    print(f"docs: {res['datasets']} datasets, {res['dictionary_rows']} dictionary rows, {len(res['files'])} files "
          f"-> {dist}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
