"""CSO (Ireland): people receiving medicines on the General Medical Services (GMS) scheme, by ATC group, from PxStat.

Source: the CSO's GMSA tables, built from HSE Primary Care Reimbursement Service (PCRS) GMS dispensing records and
published as aggregate counts only (no person-level or prescriber-level data). They are the only open, ATC-coded
figures on medicine USE in the Republic of Ireland:
- GMSA01: GMS population, persons receiving one or more items, and percentage, by sex, HSE Health Region and single
  year of age (2022);
- GMSA02: persons active on the GMS receiving at least one item from each of 42 ATC level-3 groups, and the
  percentage of GMS persons, by sex, HSE Health Region and age group (2016 on);
- GMSA03: polypharmacy: persons by the number of distinct chemical substances (ATC level 5) received in the year
  (1 to 20+), by sex, HSE Health Region and age group (2016 on);
- GMSA04: co-prescribing: persons receiving an item from a base ATC level-1 group who also received an item from
  an ATC level-3 group (2016 on). This cube has about 380,000 published cells; only the Ireland rows are kept (the
  six HSE Health Region rows are left out to keep the file small; regions are in GMSA02 and GMSA03).

Window (the full cubes come to about 60 MB of CSV, above Airmid's 40 MB per-file limit): in GMSA02 and GMSA03 a
HSE Health Region row is kept only at all sexes and all ages; the sex-by-age detail is kept for Ireland. So region
is never crossed with sex or age group (e.g. women aged 65-69 in the HSE Midwest HR is left out).

One row per table, statistic, year and combination of breakdown categories; each breakdown has its own code and
label columns (empty when the table has no such breakdown). Codes and labels are CSO's. ATC codes and group names
are as published by the CSO; Airmid does not publish any ATC/DDD index of its own.

Cells the CSO suppresses for statistical disclosure control are empty in the source and are left out; some ATC3
groups are not listed at all for the same reason.
"""

import itertools
import json

from ..http import fetch

KEY = "cso_gms_medicine_use"
FIELDS = ["table", "table_title", "statistic_code", "statistic", "unit", "year", "sex_code", "sex",
          "health_region_code", "health_region", "age_group_code", "age_group", "base_atc1_code", "base_atc1",
          "atc_code", "atc", "distinct_substances_code", "distinct_substances", "value", "status"]
URL = "https://ws.cso.ie/public/api.restful/PxStat.Data.Cube_API.ReadDataset/{}/JSON-stat/2.0/en"
TABLES = ["GMSA01", "GMSA02", "GMSA03", "GMSA04"]
CONFIDENTIAL = -99999999
IRELAND = "IE"
# CSO dimension id -> column prefix
DIMS = {
    "C02199V02655": "sex",
    "C04506V05290": "health_region",
    "C02076V03371": "age_group",
    "C04442V05225": "atc",                  # GMSA02: ATC level 3
    "C04442V05225A": "atc",                 # GMSA04: ATC level 3 (also receiving)
    "C04442V05225B": "base_atc1",           # GMSA04: ATC level 1 (base)
    "C04484V05267": "distinct_substances",  # GMSA03: distinct ATC5 substances
}
COLUMNS = ["sex", "health_region", "age_group", "base_atc1", "atc", "distinct_substances"]
# smallest plausible published cell counts per table (a real release is far above these)
MIN_ROWS = {"GMSA01": 3000, "GMSA02": 2000, "GMSA03": 5000, "GMSA04": 20000}


def fetch_raw() -> bytes:
    """All tables as one JSON object {table code: JSON-stat 2.0 cube}."""
    return json.dumps({t: json.loads(fetch(URL.format(t), timeout=240)) for t in TABLES}).encode("utf-8")


def _codes(dim):
    idx = dim["category"]["index"]
    return list(idx) if isinstance(idx, list) else [k for k, _ in sorted(idx.items(), key=lambda kv: kv[1])]


def _cells(table: str, r: dict):
    """Yield ({dimension id: category code}, value) for every cell of a JSON-stat 2.0 cube (row-major order)."""
    ids, size, values = r["id"], r["size"], r["value"]
    n = 1
    for s in size:
        n *= s
    if isinstance(values, dict):  # JSON-stat may send a sparse object
        values = [values.get(str(i)) for i in range(n)]
    if len(values) != n:
        raise RuntimeError(f"CSO {table}: cube has {len(values)} values, expected {n}")
    codes = [_codes(r["dimension"][d]) for d in ids]
    if [len(c) for c in codes] != list(size):
        raise RuntimeError(f"CSO {table}: dimension sizes do not match the category lists")
    for combo, v in zip(itertools.product(*codes), values):
        yield dict(zip(ids, combo)), v


def _cube_rows(table: str, r: dict) -> list:
    ids = r["id"]
    if "TLIST(A1)" not in ids or "STATISTIC" not in ids:
        raise RuntimeError(f"CSO {table}: unexpected dimensions {ids}")
    unknown = [d for d in ids if d not in DIMS and d not in ("STATISTIC", "TLIST(A1)")]
    if unknown:
        raise RuntimeError(f"CSO {table}: unknown breakdowns {unknown}")
    labels = {d: r["dimension"][d]["category"].get("label", {}) for d in ids}
    units = r["dimension"]["STATISTIC"]["category"].get("unit", {})
    title = r.get("label", "").strip()
    region_dim = "C04506V05290"
    if table == "GMSA04" and IRELAND not in labels.get(region_dim, {}):
        raise RuntimeError("CSO GMSA04: no Ireland row in the HSE Health Region breakdown")
    out = []
    for c, v in _cells(table, r):
        if v is None:
            continue
        if table == "GMSA04" and c.get(region_dim) != IRELAND:
            continue
        if table in ("GMSA02", "GMSA03") and c.get(region_dim) != IRELAND and (
                c.get("C02199V02655") != "-" or c.get("C02076V03371") != "-"):
            continue
        row = {col + s: "" for col in COLUMNS for s in ("_code", "")}
        for d, col in DIMS.items():
            if d in c:
                row[col + "_code"], row[col] = c[d], labels[d].get(c[d], c[d]).strip()
        status = ""
        if v == CONFIDENTIAL:
            v, status = "", "confidential"
        sc = c["STATISTIC"]
        row.update({"table": table, "table_title": title, "statistic_code": sc,
                    "statistic": labels["STATISTIC"].get(sc, sc).strip(), "unit": units.get(sc, {}).get("label", ""),
                    "year": c["TLIST(A1)"], "value": v, "status": status})
        out.append({k: row[k] for k in FIELDS})
    return out


def parse(raw: bytes, min_rows: dict = None) -> list:
    cubes = json.loads(raw)
    missing = [t for t in TABLES if t not in cubes]
    if missing:
        raise RuntimeError(f"CSO tables missing from reply: {missing}")
    floors = MIN_ROWS if min_rows is None else min_rows
    out = []
    for t in TABLES:
        rows = _cube_rows(t, cubes[t])
        if len(rows) < floors.get(t, 0):
            raise RuntimeError(f"CSO {t}: only {len(rows)} published cells (expected at least {floors[t]})")
        out.extend(rows)
    return out
