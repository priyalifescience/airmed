"""OECD Health Statistics, Pharmaceutical market key indicators (dataflow HEALTH_PHMC@DF_KEY_INDIC): the share of
generics in the pharmaceutical market, by country, year and market, in value and in volume, in long format.

DF_KEY_INDIC combines three measures: consumption (PH_CON, the same observations as oecd_pharma_consumption), sales
(PH_SALES, the same as oecd_pharma_sales) and the generics share (PH_MARKET). Only PH_MARKET is taken here, so no
observation appears twice in Airmid; it is the same content as the dataflow HEALTH_PHMC@DF_GEN_MRKT.

Markets: _T total pharmaceutical market, TPP third-party-payer (reimbursed) market, COMMUNITY community pharmacy
market, HOSPITAL hospital pharmaceutical market. Units: PT_SL_VAL_M share of sales value in the same market,
PT_SL_VOL_M share of volume (DDDs, packs or units, per country notes) in the same market.

Third-party data (v1.8, checked 25 Nov 2026 against the OECD Health Statistics 2026 Sources and Methods, "Generic
drug market"): the series below are compiled from commercial market-research databases and are left out (EXCLUDED):
Canada total market from 2017 (IQVIA MIDAS) and community pharmacy market (IQVIA CompuScript), Chile (IQVIA "Private
Market"), France community pharmacy market (GERS), Italy up to 2010 (AIFA data integrated with IMS Health),
Peru (CLOSEUP database), Switzerland from 2021 (IQVIA), Türkiye (via IQVIA), United Kingdom total, community and
hospital markets (IQVIA, 2019 onwards; the third-party-payer series from NHS sources is kept). The dataflow
metadata itself states no restriction.
"""

import csv
import io

from ..http import fetch

KEY = "oecd_pharma_market_indicators"
FIELDS = ["country_code", "country", "indicator_code", "indicator", "market_code", "market", "unit_code", "unit",
          "year", "value", "flags"]
# key order: REF_AREA.MEASURE.UNIT_MEASURE.MARKET_TYPE.PHARMACEUTICAL
URL = ("https://sdmx.oecd.org/public/rest/data/OECD.ELS.HD,HEALTH_PHMC@DF_KEY_INDIC,/"
       ".PH_MARKET...?format=csvfilewithlabels")
SOURCES_AND_METHODS = ("https://webfs-els.oecd.org/files/Health-Statistics/HEALTH_PHMC_Pharmaceutical-Market/"
                       "3_Generic-drug-market.pdf")
UNITS = {"PT_SL_VAL_M", "PT_SL_VOL_M"}
MARKETS = {"_T", "TPP", "COMMUNITY", "HOSPITAL"}
NEEDED = ["REF_AREA", "Reference area", "MEASURE", "Measure", "UNIT_MEASURE", "Unit of measure", "MARKET_TYPE",
          "Market type", "PHARMACEUTICAL", "TIME_PERIOD", "OBS_VALUE", "OBS_STATUS", "OBS_STATUS2", "OBS_STATUS3"]
# (country, markets or None for all, first year, last year, reason); None = open-ended.
# Source: SOURCES_AND_METHODS country notes.
EXCLUDED = [
    ("CAN", {"_T"}, 2017, None, "IQVIA MIDAS database (via PMPRB)"),
    ("CAN", {"COMMUNITY"}, None, None, "IQVIA Solutions Canada CompuScript data"),
    ("CHL", None, None, None, "IQVIA 'Private Market' database"),
    ("FRA", {"COMMUNITY"}, None, None, "GERS, the industry's commercial sales-statistics group"),
    ("ITA", None, None, 2010, "AIFA data integrated with IMS Health databases until 2010"),
    ("PER", None, None, None, "CLOSEUP (Close-Up International) database"),
    ("CHE", None, 2021, None, "IQVIA"),
    ("TUR", None, None, None, "via IQVIA (formerly IMS Health), Turkiye Pharmaceutical Index"),
    ("GBR", {"_T", "COMMUNITY", "HOSPITAL"}, 2019, None, "IQVIA"),
]


def fetch_raw() -> bytes:
    return fetch(URL, timeout=300)


def excluded(country: str, market: str, year: str) -> bool:
    y = int(year)
    return any(c == country and (m is None or market in m) and (lo is None or y >= lo) and (hi is None or y <= hi)
               for c, m, lo, hi, _ in EXCLUDED)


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
        if (r["MEASURE"] != "PH_MARKET" or r["UNIT_MEASURE"] not in UNITS or r["MARKET_TYPE"] not in MARKETS
                or r["PHARMACEUTICAL"] != "_Z"):
            raise RuntimeError(f"unexpected OECD row {r['REF_AREA']} {r['MEASURE']} {r['UNIT_MEASURE']} "
                               f"{r['MARKET_TYPE']} {r['PHARMACEUTICAL']}")
        if excluded(r["REF_AREA"], r["MARKET_TYPE"], r["TIME_PERIOD"]):
            continue
        key = (r["REF_AREA"], r["MARKET_TYPE"], r["UNIT_MEASURE"], r["TIME_PERIOD"])
        if key in seen:
            raise RuntimeError(f"duplicate OECD observation {key}")
        seen.add(key)
        flags = ";".join(f for f in (r["OBS_STATUS"], r["OBS_STATUS2"], r["OBS_STATUS3"]) if f)
        out.append({"country_code": r["REF_AREA"], "country": r["Reference area"], "indicator_code": r["MEASURE"],
                    "indicator": r["Measure"], "market_code": r["MARKET_TYPE"], "market": r["Market type"],
                    "unit_code": r["UNIT_MEASURE"], "unit": r["Unit of measure"], "year": r["TIME_PERIOD"],
                    "value": _num(r["OBS_VALUE"]), "flags": flags})
    out.sort(key=lambda x: (x["country_code"], x["market_code"], x["unit_code"], x["year"]))
    return out
