"""EMA: post-authorisation procedures for human medicines (opinions and withdrawn applications on changes to an
authorised medicine, such as extensions of indication), from EMA's JSON report.

Sister file of the EMA tables on https://www.ema.europa.eu/en/medicines/download-medicine-data (XLSX there; the JSON
name used here holds the same rows, checked 25 Nov 2026: 158 rows in both). EMA lists only procedures it has
published a page for (withdrawn applications and CHMP opinions), not every variation.

Join key: ema_product_number (EMEA/H/C/...) links to ema_medicines. Veterinary rows are left out, as in the other
EMA collectors. The holder is a company; a holder name that looks like a person's is withheld (privacy.looks_personal)
and holder_status says so.
"""

import json

from ..http import fetch
from ..privacy import looks_personal
from ..util import iso_date, split_list, yes

KEY = "ema_post_authorisation"
FIELDS = ["ema_product_number", "medicine_name", "inn", "active_substance", "holder", "atc_code", "therapeutic_area",
          "procedure_status", "opinion_status", "opinion_date", "withdrawal_date", "authorisation_date", "orphan",
          "biosimilar", "generic", "conditional_approval", "exceptional_circumstances", "accelerated_assessment",
          "prime", "advanced_therapy", "additional_monitoring", "url", "first_published", "last_updated",
          "holder_status"]
URL = "https://www.ema.europa.eu/en/documents/report/medicines-output-post_authorisation_json-report_en.json"
MIN_RECORDS = 120


def fetch_raw() -> bytes:
    return fetch(URL, timeout=120)


def is_veterinary(r: dict) -> bool:
    """True for a veterinary procedure that EMA's report tags as category "Human" (seen 14 Dec 2026: Mometamax Ultra,
    EMEA/V/C/004987, a /medicines/veterinary/ page, category "Human"). The product number and page say veterinary."""
    number = (r.get("ema_product_number") or "").strip().upper()
    url = (r.get("medicine_url") or "").lower()
    return number.startswith("EMEA/V/") or "/medicines/veterinary/" in url


def parse(raw: bytes, min_records: int = MIN_RECORDS) -> list:
    data = json.loads(raw)
    rows = data.get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise RuntimeError("EMA post-authorisation report: reply is not {'data': [...]}")
    expected = data.get("meta", {}).get("total_records")
    if expected is not None and expected != len(rows):
        raise RuntimeError(f"EMA file says {expected} records but holds {len(rows)}")
    out = []
    for r in rows:
        if r.get("category") != "Human" or is_veterinary(r):
            continue
        if not r.get("ema_product_number") or not r.get("medicine_url") or not r.get("post_authorisation_procedure_status"):
            raise RuntimeError("EMA post-authorisation report: product number, URL or status missing; layout changed")
        holder = (r.get("marketing_authorisation_developer_applicant_holder") or "").strip()
        status = ""
        if looks_personal(holder):
            holder, status = "", "withheld: holder name may be a person"
        out.append({
            "ema_product_number": r["ema_product_number"].strip(),
            "medicine_name": (r.get("name_of_medicine") or "").strip(),
            "inn": (r.get("international_non_proprietary_name_common_name") or "").strip(),
            "active_substance": (r.get("active_substance") or "").strip(),
            "holder": holder,
            "atc_code": (r.get("atc_code_human") or "").strip(),
            "therapeutic_area": split_list(r.get("therapeutic_area_mesh", "")),
            "procedure_status": r["post_authorisation_procedure_status"].strip(),
            "opinion_status": (r.get("post_authorisation_opinion_status") or "").strip(),
            "opinion_date": iso_date(r.get("post_authorisation_opinion_date", "")),
            "withdrawal_date": iso_date(r.get("withdrawal_of_application_date", "")),
            "authorisation_date": iso_date(r.get("marketing_authorisation_date", "")),
            "orphan": yes(r.get("orphan_medicine")),
            "biosimilar": yes(r.get("biosimilar")),
            "generic": yes(r.get("generic")),
            "conditional_approval": yes(r.get("conditional_approval")),
            "exceptional_circumstances": yes(r.get("exceptional_circumstances")),
            "accelerated_assessment": yes(r.get("accelerated_assessment")),
            "prime": yes(r.get("prime_priority_medicine")),
            "advanced_therapy": yes(r.get("advanced_therapy")),
            "additional_monitoring": yes(r.get("additional_monitoring")),
            "url": r["medicine_url"].strip(),
            "first_published": iso_date(r.get("first_published_date", "")),
            "last_updated": iso_date(r.get("last_updated_date", "")),
            "holder_status": status,
        })
    if len(out) < min_records:
        raise RuntimeError(f"only {len(out)} human post-authorisation procedures; refusing a partial dataset")
    urls = [r["url"] for r in out]
    if len(set(urls)) != len(urls):
        raise RuntimeError("EMA post-authorisation report: duplicate procedure URLs")
    out.sort(key=lambda r: (r["ema_product_number"], r["url"]))
    return out
