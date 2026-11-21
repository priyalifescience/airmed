"""European Commission: Union Register of medicinal products (open dataset): every medicine and orphan designation
in the Community Register, with its marketing-authorisation holder (MAH) or sponsor and where that holder is based.

Source: DG SANTE's open dataset ods_products.json (BETA, CC BY 4.0), one JSON record per register entry: human and
veterinary medicines (centrally authorised, plus nationally authorised medicines that went through an EU referral
decision) and orphan designations, with status (active, withdrawn, refused, expired, suspended ...), EU number,
active substance, indication, ATC codes, the holder's name and address, EMA link, first authorisation date, last
Commission decision date and the number of procedures and decisions.

What this adds to the EMA sets already in Airmid: the HOLDER'S LOCATION (about 1,000 entries are held by companies
at an Irish address), the Commission decision history (dates and counts) and refused, withdrawn and expired
entries.

Holder country: the address ends with the country in the holder's own language (Deutschland, Nederland, Ελλάδα,
Belgique/België ...); Airmid maps it to an ISO 3166-1 alpha-2 code (COUNTRIES) and keeps the address as written.

Personal data: some orphan designations are sponsored by an individual (e.g. a doctor). A holder name that looks
like a personal name is withheld together with its address and register URI (see privacy.looks_personal), and
`name_status` says so. ATC: only the codes are kept (the source's ATC descriptions are not copied).

Count check: the reply must be {"data": [...]} with at least 5,000 entries, every entry with a register URI, type
and status; the parser refuses it otherwise.
"""

import json
import re

from ..http import fetch
from ..privacy import looks_personal

KEY = "eu_union_register_medicines"
FIELDS = ["register_id", "register_url", "product_type", "category", "status", "eu_number", "name", "other_names",
          "active_substance", "indication", "atc_codes", "orphan_designation_ids", "holder_id", "holder_name",
          "holder_location", "holder_country_code", "authorisation_date", "last_decision_date", "total_procedures",
          "total_decisions", "ema_url", "name_status"]
URL = "https://ec.europa.eu/health/documents/community-register/ods/ods_products.json"
MIN_ROWS = 5000
# country as written at the end of holder addresses -> ISO 3166-1 alpha-2 (checked against the 3 Nov 2026 file)
COUNTRIES = {
    "ireland": "IE", "deutschland": "DE", "deutschand": "DE", "germany": "DE", "nederland": "NL",
    "netherlands": "NL", "france": "FR", "united kingdom": "GB", "united-kingdom": "GB", "united kindom": "GB",
    "españa": "ES", "espaňa": "ES", "spain": "ES", "italia": "IT", "italy": "IT", "sverige": "SE", "svërige": "SE",
    "sweden": "SE", "belgique/belgië": "BE", "belgië/belgique": "BE", "belgië": "BE", "belgïe": "BE", "belgie": "BE",
    "belgique": "BE", "belgium": "BE", "danmark": "DK", "denmark": "DK", "österreich": "AT", "austria": "AT",
    "magyarország": "HU", "hungary": "HU", "suomi": "FI", "finland": "FI", "slovenija": "SI", "slovenia": "SI",
    "česká republika": "CZ", "czech republic": "CZ", "íceland": "IS", "ísland": "IS", "iceland": "IS",
    "norge": "NO", "norway": "NO", "polska": "PL", "poland": "PL", "ελλάδα": "GR", "greece": "GR",
    "portugal": "PT", "grand-duché de luxembourg": "LU", "luxembourg": "LU", "malta": "MT", "българия": "BG",
    "bulgaria": "BG", "liechtenstein": "LI", "κύπρος": "CY", "cyprus": "CY", "românia": "RO", "romania": "RO",
    "hrvatska": "HR", "croatia": "HR", "slovakia": "SK", "slovensko": "SK", "eesti": "EE", "estonia": "EE",
    "latvijas republika": "LV", "latvija": "LV", "latvia": "LV", "lietuva": "LT", "lithuania": "LT",
    "switzerland": "CH", "schweiz": "CH", "suisse": "CH", "united states": "US", "usa": "US",
}
# German cities written without a country (seen in the file)
CITY_ONLY = {"berlin": "DE", "leverkusen": "DE"}
_COUNTRY_RE = re.compile(r"(" + "|".join(sorted((re.escape(k) for k in COUNTRIES), key=len, reverse=True)) + r")\W*$",
                         re.I)


def fetch_raw() -> bytes:
    return fetch(URL, timeout=240)


def country_code(location: str) -> str:
    loc = (location or "").strip()
    m = _COUNTRY_RE.search(loc)
    if m:
        return COUNTRIES[m.group(1).lower()]
    last = loc.rsplit(" ", 1)[-1].strip(" .").lower()
    return CITY_ONLY.get(last, "")


def _en(items) -> str:
    """The English text of a [{LanguageCode, Text}] list (or the first text if no English one)."""
    items = items or []
    for it in items:
        if (it.get("LanguageCode") or "").upper() == "EN":
            return (it.get("Text") or "").strip()
    return (items[0].get("Text") or "").strip() if items else ""


def _id(uri: str) -> str:
    m = re.search(r"/([a-z]+\d+)\.htm$", uri or "")
    return m.group(1) if m else ""


def parse(raw: bytes, min_rows: int = MIN_ROWS) -> list:
    doc = json.loads(raw)
    if not isinstance(doc, dict) or not isinstance(doc.get("data"), list):
        raise RuntimeError("Union Register: reply is not {'data': [...]}")
    out = []
    for n, e in enumerate(doc["data"]):
        if not e.get("URI") or not e.get("Type") or not e.get("Status"):
            raise RuntimeError(f"Union Register entry {n}: URI, Type or Status missing")
        mah = e.get("MAH") or {}
        holder, location, holder_uri = (mah.get("Name") or "").strip(), (mah.get("Address") or "").strip(), mah.get("URI") or ""
        status = ""
        code = country_code(location)
        if looks_personal(holder):
            holder, location, holder_uri, status = "", "", "", "withheld: holder name may be a person"
        out.append({
            "register_id": _id(e["URI"]), "register_url": e["URI"], "product_type": e["Type"],
            "category": e.get("Category") or "", "status": e["Status"], "eu_number": e.get("EUNumber") or "",
            "name": _en(e.get("Name")),
            "other_names": "; ".join((x.get("Text") or "").strip() for x in e.get("AssociatedNames") or []),
            "active_substance": _en(e.get("ActiveSubstance")), "indication": _en(e.get("Indication")),
            "atc_codes": "; ".join(a.get("Code") or "" for a in e.get("ATC") or [] if a.get("Code")),
            "orphan_designation_ids": "; ".join(_id(o.get("URI")) for o in e.get("AssociatedOrphanDesignations") or []),
            "holder_id": _id(holder_uri), "holder_name": holder, "holder_location": location,
            "holder_country_code": code, "authorisation_date": e.get("AuthorisationDate") or "",
            "last_decision_date": e.get("LastDecisionDate") or "", "total_procedures": e.get("TotalProcedures") or "",
            "total_decisions": e.get("TotalDecisions") or "", "ema_url": e.get("EMALink") or "", "name_status": status,
        })
    if len(out) < min_rows:
        raise RuntimeError(f"Union Register: only {len(out)} entries (expected at least {min_rows})")
    ids = [r["register_id"] for r in out]
    if len(set(ids)) != len(ids):
        raise RuntimeError("Union Register: duplicate register ids")
    out.sort(key=lambda r: (r["product_type"], r["register_id"]))
    return out
