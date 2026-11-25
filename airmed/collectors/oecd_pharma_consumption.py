"""OECD Health Statistics, Pharmaceutical market (dataflow HEALTH_PHMC@DF_PHMC_CONSUM): pharmaceutical consumption
in defined daily doses (DDD) per 1,000 inhabitants per day, by country, year and ATC group, in long format.

ATC groups are the OECD selection: the ATC main groups (A, B, C, G, H, J, M, N, R) and selected 3- and 4-character
groups (for example A10 drugs used in diabetes, A10A insulins, A10B blood glucose lowering drugs, C10 lipid modifying
agents, J01 antibacterials, N06A antidepressants). Data cover total consumption where possible (hospitals included);
the country notes in the OECD "Sources and Methods" say where they do not.

Third-party data (v1.8, checked 25 Nov 2026 against the OECD Health Statistics 2026 Sources and Methods for this
indicator): the series below are compiled from commercial market-research databases and are left out (EXCLUDED):
Chile (blended with the IQVIA "Private Market" database), Peru (blended with the Close-Up International database),
Türkiye 2008-2012 (gathered via IMS Health, now IQVIA). The dataflow metadata itself states no restriction.
"""

import csv
import io

from ..http import fetch

KEY = "oecd_pharma_consumption"
FIELDS = ["country_code", "country", "atc_code", "atc_group", "unit_code", "unit", "year", "value", "flags"]
# key order: REF_AREA.MEASURE.UNIT_MEASURE.MARKET_TYPE.PHARMACEUTICAL
URL = ("https://sdmx.oecd.org/public/rest/data/OECD.ELS.HD,HEALTH_PHMC@DF_PHMC_CONSUM,/"
       ".PH_CON.DDD_10P3HB._Z.?format=csvfilewithlabels")
SOURCES_AND_METHODS = ("https://webfs-els.oecd.org/files/Health-Statistics/HEALTH_PHMC_Pharmaceutical-Market/"
                       "1_Total-pharmaceutical-consumption-by-DDDs.pdf")
NEEDED = ["REF_AREA", "Reference area", "MEASURE", "UNIT_MEASURE", "Unit of measure", "MARKET_TYPE", "PHARMACEUTICAL",
          "Pharmaceutical", "TIME_PERIOD", "OBS_VALUE", "OBS_STATUS", "OBS_STATUS2", "OBS_STATUS3"]
# (country, first year, last year, reason); None = open-ended. Source: SOURCES_AND_METHODS country notes.
EXCLUDED = [
    ("CHL", None, None, "compiled in part from the IQVIA 'Private Market' database"),
    ("PER", None, None, "compiled in part from the Close-Up International database"),
    ("TUR", 2008, 2012, "gathered via IMS Health (now IQVIA), Intercontinental Medical Statistics"),
]


def fetch_raw() -> bytes:
    return fetch(URL, timeout=300)


def excluded(country: str, year: str) -> bool:
    y = int(year)
    return any(c == country and (lo is None or y >= lo) and (hi is None or y <= hi) for c, lo, hi, _ in EXCLUDED)


def _num(s: str):
    if s == "":
        return ""
    f = float(s)
    return int(f) if f.is_integer() and "." not in s and "e" not in s.lower() else f


def parse(raw: bytes) -> list:
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    missing = [c for c in NEEDED if c not in (reader.fieldnames or [])]
    if missing:
        raise RuntimeError(f"OECD CSV is missing columns {missing}")
    out, seen = [], set()
    for r in reader:
        if None in r or None in r.values():
            raise RuntimeError(f"OECD CSV line {reader.line_num} has the wrong number of columns (truncated reply?)")
        if r["TIME_PERIOD"] == "" and r["OBS_VALUE"] == "":
            continue   # series-level attribute line without an observation
        if r["MEASURE"] != "PH_CON" or r["UNIT_MEASURE"] != "DDD_10P3HB" or r["MARKET_TYPE"] != "_Z":
            raise RuntimeError(f"unexpected OECD row {r['REF_AREA']} {r['MEASURE']} {r['UNIT_MEASURE']}")
        if excluded(r["REF_AREA"], r["TIME_PERIOD"]):
            continue
        key = (r["REF_AREA"], r["PHARMACEUTICAL"], r["TIME_PERIOD"])
        if key in seen:
            raise RuntimeError(f"duplicate OECD observation {key}")
        seen.add(key)
        flags = ";".join(f for f in (r["OBS_STATUS"], r["OBS_STATUS2"], r["OBS_STATUS3"]) if f)
        out.append({"country_code": r["REF_AREA"], "country": r["Reference area"], "atc_code": r["PHARMACEUTICAL"],
                    "atc_group": r["Pharmaceutical"], "unit_code": r["UNIT_MEASURE"], "unit": r["Unit of measure"],
                    "year": r["TIME_PERIOD"], "value": _num(r["OBS_VALUE"]), "flags": flags})
    out.sort(key=lambda x: (x["country_code"], x["atc_code"], x["year"]))
    return out
