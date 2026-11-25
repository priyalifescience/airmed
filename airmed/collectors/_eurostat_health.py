"""Shared fetch/parse for the Eurostat health pack (eurostat_health_personnel, eurostat_hospital_beds,
eurostat_causes_of_death, eurostat_health_expenditure, eurostat_pharma_berd, eurostat_medicine_use_ehis).

Same API, licence and country rule as eurostat_pharma_industry: only countries whose data Eurostat allows for
commercial reuse are kept, here the EU and EFTA (EEA + Switzerland) plus EU and euro-area aggregates. Regions
(NUTS) and other countries are dropped. Every table is requested with a geo filter, so the downloads stay small.

A table spec is a dict:
    filters  list of (dimension, code) query parameters sent to the API (e.g. [("nace_r2", "C21")])
    dims     list of (eurostat dimension, output column) pairs; each gives <column>_code and <column>
    extra    optional dict of constant output columns for every row of that table
The time dimension becomes "year", unit becomes unit_code/unit, geo becomes country_code/country.
Columns that a table does not have are left empty (missing).
"""

import json
import urllib.parse

from ..http import fetch
from .eurostat_pharma_trade import decode_jsonstat

API = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/"
EU = ["AT", "BE", "BG", "CY", "CZ", "DE", "DK", "EE", "EL", "ES", "FI", "FR", "HR", "HU", "IE", "IT", "LT", "LU",
      "LV", "MT", "NL", "PL", "PT", "RO", "SE", "SI", "SK"]
EFTA = ["IS", "LI", "NO", "CH"]
COUNTRIES = set(EU + EFTA)
# Requested aggregates; codes a table does not have are ignored by the API
AGGREGATES = ["EU27_2020", "EU28", "EU27_2007", "EU25", "EU15", "EA", "EA21", "EA20", "EA19", "EA18", "EA17"]
LICENCE_NOTE = ("Eurostat free re-use policy (Commission Decision 2011/833/EU); countries outside the EU/EFTA are "
                "excluded per the copyright notice's exceptions")


def geo_allowed(code: str) -> bool:
    return code in COUNTRIES or code.startswith(("EU", "EA"))


def table_url(table: str, filters) -> str:
    q = [("format", "JSON"), ("lang", "EN")] + list(filters) + [("geo", g) for g in EU + EFTA + AGGREGATES]
    return API + table + "?" + urllib.parse.urlencode(q)


def fetch_tables(tables: dict) -> bytes:
    docs = {}
    for table, spec in tables.items():
        docs[table] = json.loads(fetch(table_url(table, spec.get("filters", [])), timeout=300))
    return json.dumps(docs).encode("utf-8")


def fields_for(lead: list, tables: dict) -> list:
    """dataset, country_code, country, year, <lead constants>, <dim>_code, <dim> ..., unit_code, unit, value, flags."""
    cols = []
    for spec in tables.values():
        for _, col in spec["dims"]:
            if col not in cols:
                cols.append(col)
    out = ["dataset", "country_code", "country", "year"] + list(lead)
    for col in cols:
        out += [col + "_code", col]
    return out + ["unit_code", "unit", "value", "flags"]


def parse_tables(raw: bytes, tables: dict, fields: list, keep=None) -> list:
    """Decode each table's JSON-stat reply into long rows with the given fields.

    keep(table, codes) -> bool is an optional extra filter (e.g. drop fine breakdowns)."""
    docs = json.loads(raw)
    out = []
    for table, spec in tables.items():
        doc = docs[table]
        mapped = {d for d, _ in spec["dims"]} | {"freq", "geo", "time", "unit"}
        unexpected = set(doc["id"]) - mapped
        if unexpected:
            raise RuntimeError(f"{table}: unmapped dimensions {sorted(unexpected)}")
        allowed = {}
        for dim, code in spec.get("filters", []):
            allowed.setdefault(dim, set()).add(code)
        for codes, labels, value, status in decode_jsonstat(doc):
            if codes.get("freq") != "A":
                raise RuntimeError(f"{table}: unexpected frequency {codes}")
            for dim, want in allowed.items():
                if codes.get(dim, next(iter(want))) not in want:
                    raise RuntimeError(f"{table}: filter {dim} in {sorted(want)} not applied: {codes}")
            geo = codes["geo"]
            if not geo_allowed(geo):
                continue
            if keep is not None and not keep(table, codes):
                continue
            row = {f: "" for f in fields}
            row.update(spec.get("extra", {}))
            row.update({"dataset": table, "country_code": geo, "country": labels["geo"], "year": codes["time"],
                        "unit_code": codes.get("unit", ""), "unit": labels.get("unit", ""),
                        "value": "" if value is None else value, "flags": status or ""})
            for dim, col in spec["dims"]:
                row[col + "_code"] = codes[dim]
                row[col] = labels[dim]
            out.append(row)
    sort_cols = ["dataset", "country_code"] + [f for f in fields if f.endswith("_code") and f != "country_code"] + ["year"]
    out.sort(key=lambda r: tuple(r[c] for c in sort_cols))
    return out
