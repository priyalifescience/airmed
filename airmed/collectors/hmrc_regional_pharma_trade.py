"""HM Revenue & Customs (UK): Regional Trade Statistics: quarterly trade in medicinal and pharmaceutical products
(SITC 54) by UK region (including Northern Ireland), partner country and flow, 2013 on.

Source: the uktradeinfo OData API (no key), RTS table filtered to CommoditySitc2Id 54, joined to HMRC's own Region,
Country and FlowType lookups. One row per quarter (MonthId 201301 = Q1 2013, 201304 = Q2 ...), flow (EU / non-EU
imports and exports), UK region and partner country, with the value in pounds sterling and net mass in kg as
published. Flow is Imports or Exports: in RTS HMRC codes every import 3 and every export 4, for EU and non-EU
partners alike, although its shared FlowType lookup calls them "Non-EU Imports/Exports"; the code is kept in
flow_type_id. Regional Trade Statistics allocate trade to regions by the location of the trading business (by
employee share for multi-region businesses), so they are experimental-style estimates, not port data.

Why it matters for Airmid: it is the only open series on Northern Ireland's medicine exports and imports, including
trade with Ireland (partner country IE) since the Windsor Framework, and it sits beside cso_pharma_exports (CSO,
SITC 54) for an all-island picture. Other UK regions are kept for comparison.

Count check: the number of RTS rows downloaded must equal the API's own @odata.count, and every region, country
and flow id must be found in HMRC's lookups.
"""

import datetime
import json
import time
import urllib.parse

from ..http import fetch

KEY = "hmrc_regional_pharma_trade"
FIELDS = ["quarter", "year", "quarter_number", "flow", "flow_type_id", "region_code", "region", "country_code", "country",
          "country_group", "sitc_code", "sitc", "value_gbp", "net_mass_kg"]
BASE = "https://api.uktradeinfo.com"
FILTER = "CommoditySitc2Id eq 54"
PAUSE = 2.0          # seconds between requests; the API rejects bursts
# RTS uses flow type 3 for every import and 4 for every export, whatever the partner (France and Ireland in 2013
# are 3/4 too): the "Non-EU" wording belongs to the FlowType lookup HMRC shares with the Overseas Trade Statistics.
RTS_FLOWS = {3: "Imports", 4: "Exports"}
MIN_ROWS = 50000     # a real reply has about 105,000 rows
FIRST_YEAR = 2013    # Regional Trade Statistics in the API start in Q1 2013


def _get(path: str) -> dict:
    return json.loads(fetch(BASE + path, timeout=180))


def _rts(flt: str, count: bool = False) -> dict:
    params = {"$filter": flt}
    if count:
        params["$count"] = "true"
        params["$top"] = "0"
    return _get("/RTS?" + urllib.parse.urlencode(params, quote_via=urllib.parse.quote))


def fetch_raw() -> bytes:
    # The API's own paging ($skip, used by its nextLink) answers HTTP 500 (checked 21 Nov 2026), so the series is
    # read one year at a time (about 8,000 rows a year, under the 30,000-row page) and the total checked at the end.
    count = _rts(FILTER, count=True).get("@odata.count")
    rows = []
    for year in range(FIRST_YEAR, datetime.date.today().year + 1):
        time.sleep(PAUSE)
        page = _rts(f"{FILTER} and MonthId ge {year}01 and MonthId le {year}12")
        if page.get("@odata.nextLink"):
            raise RuntimeError(f"HMRC RTS {year}: reply was paged; a year no longer fits in one page")
        rows.extend(page.get("value", []))
    time.sleep(PAUSE)
    lookups = {"Region": _get("/Region")["value"]}
    time.sleep(PAUSE)
    lookups["Country"] = _get("/Country")["value"]
    time.sleep(PAUSE)
    lookups["FlowType"] = _get("/FlowType")["value"]
    time.sleep(PAUSE)
    lookups["SITC"] = _get("/SITC?" + urllib.parse.urlencode({"$filter": "CommoditySitcId eq 54"},
                                                              quote_via=urllib.parse.quote))["value"]
    return json.dumps({"count": count, "rows": rows, **lookups}).encode("utf-8")


def parse(raw: bytes, min_rows: int = MIN_ROWS) -> list:
    d = json.loads(raw)
    rows = d.get("rows") or []
    if d.get("count") is None or len(rows) != d["count"]:
        raise RuntimeError(f"HMRC RTS: downloaded {len(rows)} rows, API count {d.get('count')}")
    if len(rows) < min_rows:
        raise RuntimeError(f"HMRC RTS: only {len(rows)} rows (expected at least {min_rows})")
    regions = {r["RegionId"]: r for r in d["Region"]}
    countries = {c["CountryId"]: c for c in d["Country"]}
    known = {f["FlowTypeId"] for f in d["FlowType"]}
    flows = {k: v for k, v in RTS_FLOWS.items() if k in known}
    sitc = {s["CommoditySitcId"]: s for s in d["SITC"]}
    out = []
    for r in rows:
        for key, table in (("GovRegionId", regions), ("CountryId", countries), ("FlowTypeId", flows),
                           ("CommoditySitc2Id", sitc)):
            if r.get(key) not in table:
                raise RuntimeError(f"HMRC RTS: {key} {r.get(key)} not in HMRC's lookup")
        month = str(r["MonthId"])
        if len(month) != 6 or month[4:] not in ("01", "04", "07", "10"):
            raise RuntimeError(f"HMRC RTS: unexpected MonthId {month}")
        qn = (int(month[4:]) - 1) // 3 + 1
        reg, ctry, s = regions[r["GovRegionId"]], countries[r["CountryId"]], sitc[r["CommoditySitc2Id"]]
        out.append({
            "quarter": f"{month[:4]}-Q{qn}", "year": month[:4], "quarter_number": str(qn),
            "flow": flows[r["FlowTypeId"]], "flow_type_id": str(r["FlowTypeId"]), "region_code": (reg.get("RegionCodeNumeric") or "").strip(),
            "region": (reg.get("RegionName") or "").strip(), "country_code": (ctry.get("CountryCodeAlpha") or "").strip(),
            "country": (ctry.get("CountryName") or "").strip(), "country_group": (ctry.get("Area1a") or "").strip(),
            "sitc_code": (s.get("SitcCode") or "").strip(), "sitc": (s.get("SitcDesc") or "").strip(),
            "value_gbp": r.get("Value"), "net_mass_kg": r.get("NetMass"),
        })
    out.sort(key=lambda x: (x["quarter"], x["region_code"], x["country_code"], x["flow"]))
    return out
