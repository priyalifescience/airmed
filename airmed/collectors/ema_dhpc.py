"""EMA: direct healthcare professional communications (DHPCs) for human medicines, from EMA's JSON report.

A DHPC is the safety or supply letter a company sends to doctors and pharmacists after agreeing the text with EMA
(quality defects, shortages, new safety information, referral outcomes). The file is a sister of the EMA tables on
https://www.ema.europa.eu/en/medicines/download-medicine-data ; EMA publishes it as XLSX and, under the JSON name
used here, as JSON with the same rows (checked 25 Nov 2026: 177 rows in both).

Veterinary DHPCs in the same file are left out, as in the other EMA collectors. The letters themselves (PDFs) are
not collected. The file names no company and no person; only the medicine, its substance and the EMA page.
"""

import json

from ..http import fetch
from ..util import iso_date, split_list

KEY = "ema_dhpc"
FIELDS = ["medicine_name", "active_substances", "dhpc_type", "regulatory_outcome", "procedure_number",
          "referral_name", "atc_code", "therapeutic_area", "related_national_medicines", "dissemination_date",
          "url", "first_published", "last_updated"]
URL = "https://www.ema.europa.eu/en/documents/report/dhpc-output-json-report_en.json"
MIN_RECORDS = 140


def fetch_raw() -> bytes:
    return fetch(URL, timeout=120)


def parse(raw: bytes, min_records: int = MIN_RECORDS) -> list:
    data = json.loads(raw)
    rows = data.get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise RuntimeError("EMA DHPC report: reply is not {'data': [...]}")
    expected = data.get("meta", {}).get("total_records")
    if expected is not None and expected != len(rows):
        raise RuntimeError(f"EMA file says {expected} records but holds {len(rows)}")
    out = []
    for r in rows:
        if r.get("category") != "Human":
            continue
        if not r.get("name_of_medicine") or not r.get("dhpc_url"):
            raise RuntimeError("EMA DHPC report: a human row has no medicine name or URL; layout changed")
        out.append({
            "medicine_name": r.get("name_of_medicine", "").strip(),
            "active_substances": (r.get("active_substances") or "").strip(),
            "dhpc_type": "; ".join(split_list(r.get("dhpc_type", ""))),
            "regulatory_outcome": (r.get("regulatory_outcome") or "").strip(),
            "procedure_number": (r.get("procedure_number") or "").strip(),
            "referral_name": (r.get("referral_name") or "").strip(),
            "atc_code": (r.get("atc_code_human") or "").strip(),
            "therapeutic_area": split_list(r.get("therapeutic_area_mesh", "")),
            "related_national_medicines": (r.get("other_related_medicines_nationally_authorised") or "").strip(),
            "dissemination_date": iso_date(r.get("dissemination_date", "")),
            "url": r["dhpc_url"].strip(),
            "first_published": iso_date(r.get("first_published_date", "")),
            "last_updated": iso_date(r.get("last_updated_date", "")),
        })
    if len(out) < min_records:
        raise RuntimeError(f"only {len(out)} human DHPCs; refusing a partial dataset")
    urls = [r["url"] for r in out]
    if len(set(urls)) != len(urls):
        raise RuntimeError("EMA DHPC report: duplicate DHPC URLs")
    out.sort(key=lambda r: r["url"])
    return out
