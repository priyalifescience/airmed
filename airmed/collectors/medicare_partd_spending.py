"""US Medicare Part D Spending by Drug (CMS, data.cms.gov), annual, by brand name, generic name and manufacturer.

Source: data.cms.gov data API, dataset "Medicare Part D Spending by Drug" (OEDA). CMS publishes one wide table per
release: one row per drug (brand name + generic name) and manufacturer, plus one "Overall" row per drug that sums all
its manufacturers, and five years of figures side by side (Tot_Spndng_2020 ... Tot_Spndng_2024 and so on), with the
change in average spending per dosage unit over the latest year and the five-year compound annual growth rate.
Airmid turns it into long format: one row per drug, manufacturer and year. The years are read from the column names,
so a new release with a new five-year window needs no code change.

Spending is gross drug cost (Medicare, plan and beneficiary payments) BEFORE manufacturer rebates and other price
concessions, which CMS is not allowed to publish per drug. It is not net spending.

Beneficiary counts under 11 are suppressed by CMS (blank); Airmid keeps them blank and never fills them in.

Count check: the API's own row count (/data/stats) must equal the rows downloaded, and every drug (brand + generic)
must have exactly one "Overall" row; the parser refuses the download otherwise.

ACCESS NOTE (21 October 2026): data.cms.gov answers 403 "Access Denied" (Akamai edge) to every request from Ireland,
including the Linux box and an ordinary Chrome browser; the source is therefore registered as "pending" until a
reachable route exists. The parser is tested offline on a synthetic fixture built from CMS's documented columns.
"""

import json
import re
import time

from ..http import fetch

KEY = "medicare_partd_spending"
FIELDS = ["year", "brand_name", "generic_name", "manufacturer", "row_type", "manufacturer_count",
          "total_spending_usd", "total_dosage_units", "total_claims", "total_beneficiaries",
          "avg_spending_per_dosage_unit_weighted_usd", "avg_spending_per_claim_usd",
          "avg_spending_per_beneficiary_usd", "outlier_flag",
          "chg_avg_spending_per_dosage_unit_vs_prior_year", "cagr_avg_spending_per_dosage_unit_5y"]
DATASET_ID = "7e0b4365-fd63-4a29-8f5e-e0ac9f66a81b"     # "Medicare Part D Spending by Drug" (latest release)
DATA = "https://data.cms.gov/data-api/v1/dataset/{id}/data?size={size}&offset={offset}"
STATS = "https://data.cms.gov/data-api/v1/dataset/{id}/data/stats"
PAGE = 5000
MAX_ROWS = 200000       # a real release has about 14,000 rows; more means a broken reply
MIN_DRUGS = 1000        # a real release has about 3,500 drugs with an Overall row
EXTRA_PAUSE = 0.5
OVERALL = "Overall"

# per-year columns: CMS name pattern -> Airmid field
YEAR_COLS = {
    r"Tot_Spndng_(\d{4})": "total_spending_usd",
    r"Tot_Dsg_Unts_(\d{4})": "total_dosage_units",
    r"Tot_Clms_(\d{4})": "total_claims",
    r"Tot_Benes_(\d{4})": "total_beneficiaries",
    r"Avg_Spnd_Per_Dsg_Unt_Wghtd_(\d{4})": "avg_spending_per_dosage_unit_weighted_usd",
    r"Avg_Spnd_Per_Clm_(\d{4})": "avg_spending_per_claim_usd",
    r"Avg_Spnd_Per_Bene_(\d{4})": "avg_spending_per_beneficiary_usd",
    r"Outlier_Flag_(\d{4})": "outlier_flag",
}
CHG = re.compile(r"Chg_Avg_Spnd_Per_Dsg_Unt_(\d{2})_(\d{2})")
CAGR = re.compile(r"CAGR_Avg_Spnd_Per_Dsg_Unt_(\d{2})_(\d{2})")
NEEDED = ["Brnd_Name", "Gnrc_Name", "Tot_Mftr", "Mftr_Name"]


def fetch_raw(dataset_id: str = DATASET_ID) -> bytes:
    """One stats call plus about three pages of 5,000 rows."""
    stats = json.loads(fetch(STATS.format(id=dataset_id), timeout=120))
    rows = []
    for offset in range(0, MAX_ROWS, PAGE):
        time.sleep(EXTRA_PAUSE)
        page = json.loads(fetch(DATA.format(id=dataset_id, size=PAGE, offset=offset), timeout=240))
        if not isinstance(page, list):
            raise RuntimeError("data.cms.gov returned something other than a list of rows")
        rows.extend(page)
        if len(page) < PAGE:
            return json.dumps({"dataset_id": dataset_id, "stats": stats, "rows": rows}).encode("utf-8")
    raise RuntimeError("more Part D rows than expected; refusing a partial download")


def _num(v):
    """CMS sends numbers as text; blank (suppressed or not applicable) stays blank."""
    if v is None:
        return ""
    s = str(v).strip().replace(",", "")
    if s == "":
        return ""
    f = float(s)
    return int(f) if f.is_integer() and re.fullmatch(r"-?\d+(\.0+)?", s) else f


def _year_map(columns) -> dict:
    """{year: {airmid field: CMS column}} from the column names of the release."""
    years = {}
    for col in columns:
        for pat, field in YEAR_COLS.items():
            m = re.fullmatch(pat, col)
            if m:
                years.setdefault(int(m.group(1)), {})[field] = col
    return years


def parse(raw: bytes, min_drugs: int = MIN_DRUGS) -> list:
    data = json.loads(raw)
    rows = data.get("rows") or []
    if not rows:
        raise RuntimeError("no Part D rows in the download")
    total = (data.get("stats") or {}).get("total_rows")
    if total is None or int(total) != len(rows):
        raise RuntimeError(f"Part D: downloaded {len(rows)} rows but the API reports {total}")
    cols = list(rows[0])
    missing = [c for c in NEEDED if c not in cols]
    if missing:
        raise RuntimeError(f"Part D: columns missing {missing}")
    years = _year_map(cols)
    if len(years) < 2 or any(len(m) != len(YEAR_COLS) for m in years.values()):
        raise RuntimeError(f"Part D: unexpected per-year columns {sorted(years)}")
    latest = max(years)
    chg = [c for c in cols if CHG.fullmatch(c)]
    cagr = [c for c in cols if CAGR.fullmatch(c)]
    if len(chg) != 1 or len(cagr) != 1 or int(CHG.fullmatch(chg[0]).group(2)) != latest % 100:
        raise RuntimeError(f"Part D: change columns {chg} {cagr} do not match latest year {latest}")

    overall_per_drug = {}
    out = []
    for r in rows:
        brand, generic = str(r.get("Brnd_Name") or "").strip(), str(r.get("Gnrc_Name") or "").strip()
        mftr = str(r.get("Mftr_Name") or "").strip()
        if not brand and not generic:
            raise RuntimeError("Part D: a row without brand or generic name")
        is_overall = mftr == OVERALL
        if is_overall:
            overall_per_drug[(brand, generic)] = overall_per_drug.get((brand, generic), 0) + 1
        for y in sorted(years):
            m = years[y]
            rec = {
                "year": y,
                "brand_name": brand,
                "generic_name": generic,
                "manufacturer": "" if is_overall else mftr,
                "row_type": "overall" if is_overall else "manufacturer",
                "manufacturer_count": _num(r.get("Tot_Mftr")),
            }
            for field in ("total_spending_usd", "total_dosage_units", "total_claims", "total_beneficiaries",
                          "avg_spending_per_dosage_unit_weighted_usd", "avg_spending_per_claim_usd",
                          "avg_spending_per_beneficiary_usd"):
                rec[field] = _num(r.get(m[field]))
            flag = str(r.get(m["outlier_flag"]) or "").strip()
            rec["outlier_flag"] = int(flag) if flag in ("0", "1") else ""
            rec["chg_avg_spending_per_dosage_unit_vs_prior_year"] = _num(r.get(chg[0])) if y == latest else ""
            rec["cagr_avg_spending_per_dosage_unit_5y"] = _num(r.get(cagr[0])) if y == latest else ""
            if all(rec[f] == "" for f in ("total_spending_usd", "total_claims", "total_dosage_units")):
                continue        # the drug was not in Part D that year
            out.append(rec)

    drugs = {(str(r.get("Brnd_Name") or "").strip(), str(r.get("Gnrc_Name") or "").strip()) for r in rows}
    bad = [d for d in drugs if overall_per_drug.get(d, 0) != 1]
    if bad:
        raise RuntimeError(f"Part D: {len(bad)} drugs without exactly one Overall row, e.g. {bad[:3]}")
    if len(drugs) < min_drugs:
        raise RuntimeError(f"Part D: only {len(drugs)} drugs")
    out.sort(key=lambda x: (x["year"], x["brand_name"], x["generic_name"], x["row_type"] != "overall",
                            x["manufacturer"]))
    keys = [(x["year"], x["brand_name"], x["generic_name"], x["row_type"], x["manufacturer"]) for x in out]
    if len(keys) != len(set(keys)):
        raise RuntimeError("Part D: duplicate drug/manufacturer/year rows")
    return out
