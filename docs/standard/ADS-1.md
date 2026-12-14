# Airmid Data Standard, version 1 (ADS-1)

ADS-1 is the set of rules every Airmid Éireann release follows. It tells you what files you get, what the values in
them mean, how rows and fields are identified, how versions work, which licence applies to what, and which checks a
release has passed before it is published.

- **Applies to:** every release built by `airmed` 1.9.0 or later, published at
  <https://priyalifescience.com/opendata/airmid/v1/>.
- **Standard version:** ADS-1 (1.0). Release files say `"standard": "ADS-1"`.
- **Built on:** Frictionless Data Package and Table Schema v2, MLCommons Croissant 1.1 (with the RAI extension),
  DCAT-AP 3.0.1, DataCite (through Zenodo) and the Hugging Face dataset card format.

Nothing in an Airmid release is medical advice.

---

## 1. Principles

1. **The CSV is the contract.** Each dataset's CSV is the primary form. The JSON copy holds the same rows.
2. **One source of truth.** Every metadata file (schemas, packages, Croissant, DCAT, dictionaries, cards) is generated
   from the dataset's schema and the source registry. Nothing is written twice by hand.
3. **Source values are kept.** Airmid does not correct or reformat what a publisher publishes. Where Airmid changes
   data, the change is stated in the dataset's attribution and card (section 5 of each card).
4. **Each dataset keeps its source's licence.** There is no single licence for a release.
5. **No personal data.** Names and contact details of people are never published (section 9).

---

## 2. Files

### 2.1 In every release folder

| File | What it is |
|---|---|
| `catalog.json` | Every dataset: source, publisher, licence, attribution, record count, fields, file links and hashes. The simple API. |
| `datapackage.json` | Frictionless Data Package v2 for the whole release: one table resource per dataset CSV, every licence used, and the medicine cross-reference. |
| `croissant.json` | Croissant 1.1 metadata for the whole collection, with one record set per dataset. |
| `data_dictionary.csv` | Every field of every dataset, one row each (section 2.3). |
| `DATA_DICTIONARY.md` | The same, readable. |
| `quality.json`, `quality.md` | The quality report (section 8). |
| `provenance.json` | The weekly run: when and from where each dataset was collected. |
| `g2.json` | The release check of every CSV against its schema (section 10). |
| `dcat.jsonld`, `dcat.ttl` | DCAT-AP metadata for data portals. |
| `README.md` | The release card: files, licence conditions, how to cite. Its YAML header is a Hugging Face dataset card with one `configs` entry per dataset. |
| `CHANGELOG.md` | Record counts compared with the previous release, and schema changes. |
| `citation.bib`, `citation.ris` | Ready citations. |
| `llms.txt` | A short guide to the folder for language-model agents. |
| `links/medicine_links.csv`, `.json`, `links/schema.json` | Airmid's own cross-reference of active substances across datasets. |

### 2.2 In every dataset folder (`<key>/`)

| File | What it is |
|---|---|
| `<key>.csv` | The data. |
| `<key>.json` | The same records as one JSON object: `source`, `attribution`, `licence`, `retrieved`, `count`, `records`. |
| `schema.json` | Table Schema v2 of the CSV: field types, formats, units, vocabularies, missing values, primary key. |
| `datapackage.json` | Frictionless Data Package v2 for this dataset: the CSV (typed, with dialect, size and hash) and the JSON copy, the source, the licence and the licence notes. |
| `croissant.json` | Croissant 1.1 metadata for this dataset alone, carrying its own licence. Point machine-learning tools here. |
| `README.md` | The dataset card (section 2.4). |
| `dictionary.csv` | This dataset's rows of `data_dictionary.csv`. |

### 2.3 Data dictionary columns

`data_dictionary.csv` and each `dictionary.csv` have these columns, in this order:

| Column | Meaning |
|---|---|
| `dataset` | Dataset key. |
| `field` | Field (column) name. |
| `position` | 1-based column position in the CSV. |
| `type` | Table Schema type: `string`, `integer`, `number`, `boolean`, `date`, `datetime`, `year`, `yearmonth` or `list`. |
| `format` | `uri` for web addresses, else empty. |
| `unit` | UCUM unit code for quantities (`{count}`, `%`, `kg`, `mo`, `1` for ratios...). |
| `currency` | ISO 4217 code for money fields (`EUR`, `USD`, `GBP`...). |
| `vocabulary` | The code list or identifier scheme the values come from (`ATC`, `NCT ID`, `GLEIF LEI`, `ISO 3166-1 alpha-2`...). |
| `entity` | `organisation` when the column holds names of companies or other organisations. |
| `required` | `true` when the cell is never empty (a required field or part of the primary key). |
| `pattern` | Regular expression a valid value matches in full, when one is declared. |
| `primary_key` | `true` for the fields of the primary key. |
| `missing_values` | Cells other than the empty cell that mean "missing" in this field (legacy placeholders), joined with `; `. |
| `missing_meaning` | Codes that look like "missing" but are real values, as a JSON object `{"code": "meaning"}`. |
| `description` | What the field holds. |
| `field_uri` | The field's persistent identifier (section 4.4). |

### 2.4 Dataset cards

Each `<key>/README.md` starts with a YAML header that Hugging Face reads (`pretty_name`, `license`, `language`,
`tags`, `size_categories`, `configs`, `source_datasets`), then eleven sections based on *Datasheets for Datasets*
(Gebru et al.):

1. **Summary**: what it is, record count, collection date, version, DOI.
2. **Motivation**: why Airmid carries it.
3. **Composition**: the key, every field with its type, unit, vocabulary and description, and what counts as missing.
4. **Collection**: publisher, source address, how and how often it is collected, the source file's own date when it
   gives one.
5. **Preprocessing**: the source statement, which records how Airmid changed the data, what is never collected, and
   what the release changed (duplicate rows dropped, columns added, values blanked by the privacy guard).
6. **Uses**: uses to avoid, where the publisher or the data call for it.
7. **Personal and sensitive data**.
8. **Known limitations**: from the card, the quality report and the release check.
9. **Licence and attribution**: the licence, its identifier, the attribution line and every licence note.
10. **Maintenance**: refresh cadence and how to report an error.
11. **Cite**.

Card text is written from the source registry. Where a dataset has no hand-written motivation or limitations yet,
the card says only what the registry records; it never fills the gap with guesses.

---

## 3. Values

The schema of each dataset (`schema.json`) declares the type of every column. The types describe the CSV exactly as
it is written; a release is checked against them (section 10).

| Kind | Rule |
|---|---|
| **CSV dialect** | UTF-8 without byte-order mark, comma delimiter, double-quote quoting (quotes doubled inside a quoted cell, quoting only where needed), CRLF line ends, one header row. Declared in each `datapackage.json` as `dialect`. |
| **Missing** | An empty cell in the CSV, `null` (or an empty string) in the JSON copy. |
| **Legacy placeholders** | Some sources write words such as `Unknown` or `N/A` for missing. Where a column still holds one, its schema lists it in the field's `missingValues`, with `x_airmid_placeholder_until` giving the version by which it will be blanked. Read those cells as missing. The data are not changed. Every release looks for new, undeclared placeholders (check G2, section 10). |
| **Codes that look like missing** | Some codes are real values: ClinicalTrials.gov phase `NA` means "not applicable"; Eurostat partner `NA` is Namibia. The schema lists them in `x_missing_meaning`; the dictionary in `missing_meaning`. Do not read them as missing. |
| **date** | `YYYY-MM-DD`. |
| **Partial dates** | Where a source gives `YYYY-MM` or `YYYY` in the same column as full dates (for example ClinicalTrials.gov start dates), the column stays `string` with the pattern `\d{4}(-\d{2}(-\d{2})?)?`. Some other date-like columns keep the source's own format as text, with a pattern. |
| **year, yearmonth** | `YYYY` and `YYYY-MM`. |
| **datetime** | RFC 3339 with an offset, e.g. `2026-11-20T05:46:20+00:00`. |
| **integer** | Digits with an optional leading `-`; no grouping, no `.0`, no leading zeros. |
| **number** | `.` as the decimal mark; no grouping, no currency symbol, no `%`. Units go in the schema (`x_unit`, `x_currency`), not in the cells. |
| **boolean** | The words the source uses (`yes`/`no`, `True`/`False`, `Y`/`N`, `SI`/`NO`, `Oui`/`Non`), declared per field as `trueValues` and `falseValues`. |
| **Codes and identifiers** | Always strings, even when all digits: keep leading zeros (NDC, CRO numbers, DIN, CSO codes, FEI, ZIP). Airmid never trims or reformats a source identifier. |
| **Lists** | In the CSV, items are joined with `; ` (type `list`, `delimiter: "; "`, with an `itemType`). In the JSON copy they are real arrays. A column whose items can contain `;` is typed `string`, and the JSON copy is then the authoritative form. |
| **URLs** | Type `string` with `format: uri`. |
| **Text** | UTF-8, as the source publishes it. |

### 3.1 Schema extensions

Besides standard Table Schema keys, Airmid schemas use these keys. Tools that do not know them can ignore them.

| Key | Where | Meaning |
|---|---|---|
| `x_unit` | field | UCUM unit of a quantity. |
| `x_currency` | field | ISO 4217 currency of a money field. |
| `x_vocabulary` | field | Code list or identifier scheme. |
| `x_entity` | field | `organisation`: the column holds organisation names. |
| `x_missing_meaning` | field | `{code: meaning}` for codes that look like missing but are values. |
| `x_airmid_placeholder_until` | field | Version by which the field's legacy placeholders will be blanked. |
| `x_natural_key` | schema | Fields that are unique together where filled, in a dataset whose primary key is `airmid_row_id`. |
| `x_keep_exact_duplicates` | schema | Why identical rows are distinct records in this dataset (they are not dropped). |
| `x_row_id_exclude` | schema | File-level columns (the same value on every row from one source file) left out of `airmid_row_id`. |

---

## 4. Names, keys and identifiers

### 4.1 Dataset keys

Lower-case ASCII, `[a-z][a-z0-9_]{2,39}`, usually `<publisher or country>_<topic>` (`hpra_medicines`,
`it_aifa_shortages`). Keys never change; renaming one would be a major version. The Frictionless resource name is
the key with `_` replaced by `-`.

### 4.2 Field names

ASCII snake_case, `[a-z][a-z0-9_]{0,62}`. Existing names never change, even where spelling varies between datasets
(`organization` in one, `organisation` in others). Columns are never reordered: new columns are added at the end.

### 4.3 Primary keys and duplicate rows

- Every dataset declares a primary key in `schema.json`: one or more fields that are non-empty and unique in every
  row. Where the source has its own identifier, that is the key (`nct_id`; `licence_number` + `product_name`).
- **Exact duplicate rows** (identical in every column) are dropped at release, first copy kept, from the CSV and the
  JSON copy alike. The count is in `catalog.json`, the dataset's `datapackage.json`, `g2.json` and the card. A
  dataset where identical rows are distinct records says so in `x_keep_exact_duplicates` and keeps them.
- Where no natural key exists, the release adds **`airmid_row_id`** as the last column:
  - the canonical row is the dataset's own fields sorted by name, with their values as written in the CSV, joined
    with the unit separator U+001F (fields in `x_row_id_exclude` are left out);
  - `airmid_row_id` is the first 16 hexadecimal characters of the SHA-256 (UTF-8) of the canonical row;
  - in a dataset that keeps identical rows, the n-th copy (n = 2, 3, ...) has U+001F and n appended before hashing;
  - it stays the same while the row is unchanged. It is not a running row number.

### 4.4 Persistent identifiers

| What | Identifier |
|---|---|
| Dataset | `https://priyalifescience.com/opendata/airmid/v1/<key>/` |
| Field | `https://priyalifescience.com/opendata/airmid/v1/<key>/#<field>` |
| The project, all versions | DOI [10.5281/zenodo.23336432](https://doi.org/10.5281/zenodo.23336432) (Zenodo concept DOI; the `id` of the root `datapackage.json`) |
| One version | The Zenodo version DOI listed in `CITATION.cff` and the repository README |

`/v1/` is the version of the folder layout and of `catalog.json`, not of the data. It changes only if either changes
in a way that breaks existing users.

### 4.5 Versions

- **Software and metadata version:** Semantic Versioning, e.g. `1.9.0`.
  - **Major:** a field removed or renamed, an incompatible type change, a primary-key change, or a dataset key
    renamed.
  - **Minor:** a new dataset, new trailing columns, new metadata files, or a type tightened compatibly (for example
    `string` to `date` where every value already was a date).
  - **Patch:** fixes with no schema change.
- **Data version:** each weekly refresh, written as the software version with the data date as build metadata:
  `1.9.0+data.2026-12-07`. It appears in `catalog.json`, every `datapackage.json`, Croissant `version` and the cards.
  A weekly refresh never changes the software version.
- **Live and frozen copies:** the website folder is live: it is replaced every week and is described as a live
  dataset (Croissant `isLiveDataset: true`, no checksums in the Croissant files; `catalog.json` gives the SHA-256 of
  this week's files). Copies on Zenodo and Kaggle are frozen snapshots: their Croissant files say
  `isLiveDataset: false`, give the SHA-256 of every CSV and point at the CSV inside the copy, not at the website.

---

## 5. Vocabularies and identifier columns

Columns that hold codes from a known scheme say so in `x_vocabulary` and, where the scheme has a fixed shape, a
`pattern`. Examples:

| Vocabulary | Shape (pattern) | Notes |
|---|---|---|
| ATC | `[A-Z](\d{2}([A-Z]([A-Z](\d{2})?)?)?)?` (levels 1 to 5) | Codes only, as each source publishes them. Airmid adds no WHO ATC names or defined daily doses from the WHO index. Veterinary ATCvet codes (a `Q` before the ATC code) and cells with several codes joined by `;` are valid in the quality report. |
| NCT ID | `NCT\d{8}` | ClinicalTrials.gov study identifier. |
| EudraCT number | `\d{4}-\d{6}-\d{2}` | |
| EU product number | `EU/1/...` | Union Register. Pack ranges and lists as a source writes them (`EU/1/96/011/001-004`, `EU/1/96/005/002, 004`) are valid. |
| EMA product number | `EMEA/H/C/\d{6}` | |
| GLEIF LEI | `[A-Z0-9]{18}\d{2}` | The quality report also verifies the check digits (ISO 7064 mod 97-10). |
| Wikidata QID, ROR | `Q[1-9]\d*`, `https://ror.org/0[a-z0-9]{6}\d{2}` | |
| CRO company number | digits, kept as text | Ireland's Companies Registration Office. |
| ISO 3166-1 alpha-2 / alpha-3 | `[A-Z]{2}` / `[A-Z]{3}` | Country text from a source is kept as published. |
| NUTS, NACE, SITC, CPV, ICD-10 | as published | Codes as the source gives them, without classification label tables that carry their own licence. |
| NDC, FDA FEI, DUNS | kept as text | DUNS appears only where an FDA file publishes it; Airmid never adds it from elsewhere. |
| RxNorm RXCUI | digits, kept as text | Only what the source file itself publishes. |
| UCUM, ISO 4217 | in the schema | Units and currencies. |

SNOMED CT is not used: it needs a licence.

Where a scheme has a Wikidata property (ATC P267, NCT ID P3098, GLEIF LEI P1278, ROR P6782, ISO 3166-1 alpha-2
P297, UNII P652, MeSH P486, RxNorm P3345, CRO company number P9679), the field's Croissant description names it in
`equivalentProperty`.

**Pattern misses are reported, not hidden.** Sources contain real codes that do not fit the expected shape. Airmid
keeps the original value; the share of values that match is reported per field (`g2.json`, `quality.json`), and a
miss never blocks a release on its own.

**Organisations.** Columns that hold names of companies or other organisations carry `x_entity: "organisation"`. The
source name is never changed. Where a release adds an organisation-group column for such a column, it is named
`<column>_org_group`, added at the end, filled only from identifier matches (never guessed), and empty when unknown.
Names withheld as possible personal names never get a group.

The groups are published as the dataset `org_groups` (`org_groups.csv`: one row per group, `org_group_id` of the
form `og:<slug>`, never reused; and `aliases.csv`: one row per normalised name, with the group, the legal entity's
LEI, Wikidata QID or Irish CRO number, and the basis of the alias). A name gets a group only when its normalised form
equals an alias. The normalised form: Unicode NFKC, upper case, `&` as `AND`, every other character that is not a
letter or digit as a space, spaces collapsed, then one trailing legal form (`LTD`, `PLC`, `INC`, `GMBH`, `S P A`,
`A S`...) removed. Words such as `PHARMACEUTICALS` are kept. In the automatic layer, groups and aliases come only from
identifier links in the `pharma_company_ids` dataset (GLEIF ultimate parent, Wikidata parent organisation, CRO numbers
linked by identifier); a name that two groups claim is left out. A list column gets a list of groups. The root
`datapackage.json` declares a foreign key from each single-value `<column>_org_group` to `org_groups.org_group_id`,
and Croissant a `references` link. `quality.json` gives the share of organisation cells with a group, per column and
for the release.

---

## 6. Licences

- Every dataset carries its source's licence, unchanged: in `catalog.json` (`licence`, `licence_url`, `licence_id`,
  `attribution`, `licence_notes`), in its `datapackage.json` (`licenses`, `licence_notes`), in its Croissant file and
  in its card.
- `licence_id` is an SPDX identifier where one exists: `CC-BY-4.0`, `CC0-1.0`, `ODbL-1.0`, `OGL-UK-3.0`,
  `OGL-Canada-2.0`, `NLOD-2.0` and others. A dataset under two licences combines them (`CC0-1.0 AND CC-BY-4.0`).
- Publisher terms without an SPDX identifier get an id of the form `LicenseRef-airmid-<name>` (for example
  `LicenseRef-airmid-ema-legal-notice`, `LicenseRef-airmid-ctgov-terms`). Each points to the publisher's own terms.
  These ids are labels for finding the terms; the publisher's text is what applies.
- **Licence notes** are conditions and disclaimers a publisher requires to be passed on with the data. They are
  listed word for word in the dataset card, the release `README.md`, `DATA_DICTIONARY.md` and `datapackage.json`.
  If you share the data, pass them on.
- **Attribution:** use the dataset's attribution line, and credit "Airmid Éireann, Priya Life Science".
- The root `datapackage.json` and `croissant.json` list every licence used; each dataset's own files carry only its
  own licence. In Hugging Face card headers, a licence Hugging Face lists (`cc-by-4.0`, `cc0-1.0`, `odbl`...) is used
  as is; any other is `license: other` with `license_name` and `license_link`.
- Airmid's own medicine cross-reference (`links/`) is CC BY 4.0.

---

## 7. Provenance

- Every dataset names its publisher and source address (`source_endpoint` in `catalog.json`, `sources` in
  `datapackage.json`) and the time it was retrieved (`retrieved`).
- Where the source file carries its own date, the dataset's `datapackage.json` gives it as `sources[].version`.
- `provenance.json` records the weekly run as a whole and, per dataset, the collector code, the source's own date
  where it gives one, and the changes stated in the attribution line (`modifications_stated`). The collectors do not
  keep HTTP status codes, and ClinicalTrials.gov's own data timestamp is not recorded yet.
- How Airmid changed the data is stated in the attribution line and in section 5 of the card.
- `catalog.json` gives each dataset's time span (`temporal`: the earliest and latest value of its date-like columns,
  leaving out dates after the release day such as expiry dates); DCAT gives it as `dct:temporal` and Croissant as
  `temporalCoverage`.

---

## 8. Quality report

`quality.json` (with a readable `quality.md`) reports, for the release and for each dataset, figures in four common
data-quality dimensions:

- **Completeness:** the share of non-missing values per field; columns that are always empty.
- **Validity:** values that fit their declared type and pattern; code-pattern conformance per vocabulary column;
  legacy placeholders still present.
- **Uniqueness:** whether the primary key is unique; exact duplicate rows dropped.
- **Timeliness:** when each dataset was retrieved, the source's own date where it gives one, its expected cadence and
  whether it is stale.

It also lists known issues per dataset. The thresholds are explained in `quality.md`. Each dataset's overall score
(the mean of the four, 0 to 1) is also in `catalog.json` as `quality`, next to `quality_url`.

---

## 9. Personal data

- Collectors never select fields whose names suggest people or contacts.
- Values that contain an email address or a phone number are blanked at collection and counted (the count is in
  each `datapackage.json`). The release checks every value again and is refused if one is found.
- Where a dataset holds organisation names (sponsors, holders, companies) and a name reads as a person's name, the
  name is blanked. The dataset's attribution line or field descriptions say so, and some datasets add a
  `..._withheld` column that flags the blanked rows. A blank in such a column is not always missing data.
- Each card's section 7 describes the privacy guard and, where the registry records it, what the dataset holds about
  people.

---

## 10. Checks before publishing

A release is published only when it passes these checks. If one fails, nothing is published and the previous release
stays online. G1, G2 and G7 run inside the release build, and G8 right after it, in every weekly run. G3 to G6 use
external validators (frictionless, mlcroissant, pySHACL, pyld) in a separate gate environment and run with
`tools/gate.sh`, which also checks that every release URL named in `llms.txt`, `README.md`, `catalog.json` and
`dcat.jsonld` exists; until that step is part of the weekly run it is run on release candidates, and for its first two
weekly runs it may report without blocking.

| Check | What it verifies |
|---|---|
| G1: registry and schemas | Every published dataset has a schema whose fields match the collector's fields, in order; its primary key exists; its licence id is valid. |
| G2: cells | Every CSV cell against its type, format, constraints and pattern; the primary key is unique and non-empty; list items do not contain the delimiter; no new placeholders. Type errors, key problems or new placeholders in more than 0.1% of a dataset's rows refuse the release; fewer are reported in `g2.json`. Pattern misses are reported only. |
| G3: Frictionless | `frictionless validate` on the root `datapackage.json` (every resource). Cell errors that G2 already reported for the same dataset and field (below its 0.1% limit, or pattern misses), in no more cells than G2 counted, are listed in the gate report and do not refuse; every other error refuses. |
| G4: Croissant | The root and every dataset `croissant.json` validate with `mlcroissant`, and sample records load. |
| G5: DCAT-AP | `dcat.jsonld` and `dcat.ttl` against the DCAT-AP 3.0.1 SHACL shapes. |
| G6: JSON-LD | Croissant and DCAT files expand as valid JSON-LD. |
| G7: schema changes | Compared with the previous release: a field removed or renamed, an incompatible type change, a key change, or a dataset that left the release (a dataset key removed or renamed) is refused unless the major version changed. A source put on hold may leave. Additions are listed in `CHANGELOG.md`. |
| G8: quality thresholds | Duplicate rows after the drop and new always-empty columns refuse the release; drops in code validity and stale datasets are reported. The comparison is with the last published release, so a refused release is never the baseline. |

The release also refuses a dataset whose CSV and JSON copies disagree, a dataset that shrank by more than 20% since
the previous release (usually a broken download, not news), and any source not approved in the registry.

---

## 11. Reporting a problem

Use the issue forms at <https://github.com/priyalifescience/airmed/issues/new/choose> or email
info@priyalifescience.com. Corrections are logged at <https://priyalifescience.com/corrections>.
