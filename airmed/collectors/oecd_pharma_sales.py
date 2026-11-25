"""OECD Health Statistics, Pharmaceutical market (dataflow HEALTH_PHMC@DF_PHMC_SALES): pharmaceutical sales on the
domestic market, in total and by ATC group, by country and year, in long format.

Sales are meant to be at retail prices including hospital sales; many countries deviate (reimbursed drugs only,
ex-factory or wholesale prices, hospitals excluded), and the observation flag D ("definition differs") marks this.
Units: national currency, US dollars (PPP and exchange-rate converted), the same per person, and the ATC group's
share of total sales value (PT_SL_VAL). Totals use atc_code _T, the residual "products not elsewhere classified" _O.

Third-party data (v1.8, checked 25 Nov 2026 against the OECD Health Statistics 2026 Sources and Methods for this
indicator): the series below are compiled from commercial market-research databases and are left out (EXCLUDED):
Belgium from 2021 (pharma.be figures based on PharmaScan and IQVIA data), Canada 2012-2023 (IQVIA CompuScript, then
IQVIA MIDAS; 2024 is a CIHI NPDUIS / PMPRB estimate and is kept), Chile (IQVIA "Private Market" database), France
from 2010 (GERS, the industry's commercial sales-statistics group), Peru (Close-Up International database),
Switzerland from 2021 (IQVIA), Türkiye (all years, 2008 onwards via IQVIA), United Kingdom from 2009 (IQVIA / IMS
Health). The dataflow metadata itself states no restriction.
"""

import csv
import io

from ..http import fetch

KEY = "oecd_pharma_sales"
FIELDS = ["country_code", "country", "atc_code", "atc_group", "unit_code", "unit", "unit_multiplier", "year", "value",
          "flags"]
# key order: REF_AREA.MEASURE.UNIT_MEASURE.MARKET_TYPE.PHARMACEUTICAL
URL = ("https://sdmx.oecd.org/public/rest/data/OECD.ELS.HD,HEALTH_PHMC@DF_PHMC_SALES,/"
       ".PH_SALES.._Z.?format=csvfilewithlabels")
SOURCES_AND_METHODS = ("https://webfs-els.oecd.org/files/Health-Statistics/HEALTH_PHMC_Pharmaceutical-Market/"
                       "2_Total-pharmaceutical-sales.pdf")
UNITS = {"XDC", "USD_PPP", "USD_EXC", "USD_PPP_PS", "USD_EXC_PS", "PT_SL_VAL"}
NEEDED = ["REF_AREA", "Reference area", "MEASURE", "UNIT_MEASURE", "Unit of measure", "MARKET_TYPE", "PHARMACEUTICAL",
          "Pharmaceutical", "TIME_PERIOD", "OBS_VALUE", "OBS_STATUS", "OBS_STATUS2", "OBS_STATUS3", "Unit multiplier"]
# (country, first year, last year, reason); None = open-ended. Source: SOURCES_AND_METHODS country notes.
EXCLUDED = [
    ("BEL", 2021, None, "pharma.be figures based on PharmaScan and IQVIA data"),
    ("CAN", 2012, 2023, "IQVIA Solutions Canada CompuScript (2012-2017) and MIDAS (2018-2023) data"),
    ("CHL", None, None, "compiled in part from the IQVIA 'Private Market' database"),
    ("FRA", 2010, None, "GERS (Groupement pour l'Elaboration et la Realisation de Statistiques), commercial"),
    ("PER", None, None, "compiled in part from the Close-Up International database"),
    ("CHE", 2021, None, "IQVIA"),
    ("TUR", None, None, "via IQVIA (formerly IMS Health), Turkiye Pharmaceutical Index"),
    ("GBR", 2009, None, "IQVIA (previously IMS Health); 2009 prescription charge income from IMS Health"),
]


def fetch_raw() -> bytes:
    return fetch(URL, timeout=600)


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
        if r["MEASURE"] != "PH_SALES" or r["UNIT_MEASURE"] not in UNITS or r["MARKET_TYPE"] != "_Z":
            raise RuntimeError(f"unexpected OECD row {r['REF_AREA']} {r['MEASURE']} {r['UNIT_MEASURE']}")
        if excluded(r["REF_AREA"], r["TIME_PERIOD"]):
            continue
        key = (r["REF_AREA"], r["PHARMACEUTICAL"], r["UNIT_MEASURE"], r["TIME_PERIOD"])
        if key in seen:
            raise RuntimeError(f"duplicate OECD observation {key}")
        seen.add(key)
        flags = ";".join(f for f in (r["OBS_STATUS"], r["OBS_STATUS2"], r["OBS_STATUS3"]) if f)
        out.append({"country_code": r["REF_AREA"], "country": r["Reference area"], "atc_code": r["PHARMACEUTICAL"],
                    "atc_group": r["Pharmaceutical"], "unit_code": r["UNIT_MEASURE"], "unit": r["Unit of measure"],
                    "unit_multiplier": r["Unit multiplier"], "year": r["TIME_PERIOD"], "value": _num(r["OBS_VALUE"]),
                    "flags": flags})
    out.sort(key=lambda x: (x["country_code"], x["atc_code"], x["unit_code"], x["year"]))
    return out
