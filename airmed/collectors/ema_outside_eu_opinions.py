"""EMA: scientific opinions on medicines for use outside the EU (EU-M4all, formerly Article 58 of Regulation (EC)
No 726/2004), given by the CHMP with the WHO for medicines meant for low- and middle-income countries.

Sister file of the EMA tables on https://www.ema.europa.eu/en/medicines/download-medicine-data . EMA publishes it
only as XLSX (no JSON name answered, 25 Nov 2026); it is read with the same standard-library reader as
ema_herbal_medicines. The table is small (19 opinions on 25 Nov 2026).

Not collected: the therapeutic indication (product information text, as for ema_medicines). The opinion holder is a
company; a name that looks like a person's is withheld (privacy.looks_personal) and holder_status says so.
"""

from ..http import fetch
from ..privacy import looks_personal
from ..util import split_list
from .ema_herbal_medicines import cell_date, read_table

KEY = "ema_outside_eu_opinions"
FIELDS = ["opinion_number", "medicine_name", "opinion_status", "active_substance", "inn", "therapeutic_area",
          "atc_code", "pharmacotherapeutic_group", "latest_procedure", "holder", "opinion_date", "outcome_date",
          "url", "first_published", "last_updated", "holder_status"]
URL = "https://www.ema.europa.eu/en/documents/report/medicines-output-opinions_outside_eu-report_en.xlsx"
MIN_RECORDS = 15

COLUMNS = {
    "name of medicine": "medicine_name", "ema opinion number": "opinion_number",
    "ema opinion status": "opinion_status", "active substance": "active_substance",
    "international non-proprietary name (inn) / common name": "inn", "therapeutic area (mesh)": "therapeutic_area",
    "atc code (human)": "atc_code", "latest procedure affecting product information": "latest_procedure",
    "opinion holder": "holder", "pharmacotherapeutic group (human)": "pharmacotherapeutic_group",
    "date of opinion": "opinion_date", "date of outcome": "outcome_date", "first published date": "first_published",
    "last updated date": "last_updated", "opinion on medicines for use outside eu url": "url",
}


def fetch_raw() -> bytes:
    return fetch(URL, timeout=120)


def parse(raw: bytes, min_records: int = MIN_RECORDS) -> list:
    out = []
    for r in read_table(raw, "name of medicine", COLUMNS, "EMA opinions outside EU"):
        if not r["medicine_name"] or not r["url"]:
            continue
        holder, status = r["holder"], ""
        if looks_personal(holder):
            holder, status = "", "withheld: holder name may be a person"
        out.append({
            "opinion_number": r["opinion_number"],
            "medicine_name": r["medicine_name"],
            "opinion_status": r["opinion_status"],
            "active_substance": r["active_substance"],
            "inn": r["inn"],
            "therapeutic_area": split_list(r["therapeutic_area"]),
            "atc_code": r["atc_code"],
            "pharmacotherapeutic_group": "; ".join(split_list(r["pharmacotherapeutic_group"])),
            "latest_procedure": r["latest_procedure"],
            "holder": holder,
            "opinion_date": cell_date(r["opinion_date"]),
            "outcome_date": cell_date(r["outcome_date"]),
            "url": r["url"],
            "first_published": cell_date(r["first_published"]),
            "last_updated": cell_date(r["last_updated"]),
            "holder_status": status,
        })
    if len(out) < min_records:
        raise RuntimeError(f"only {len(out)} opinions for use outside the EU; refusing a partial dataset")
    urls = [r["url"] for r in out]
    if len(set(urls)) != len(urls):
        raise RuntimeError("EMA opinions outside EU: duplicate URLs")
    out.sort(key=lambda r: (r["opinion_number"], r["url"]))
    return out
