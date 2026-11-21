"""US FDA: Drug Establishments Current Registration Site (DECRS): every establishment with a current FDA drug
establishment registration, worldwide (about 10,500, of which about 85 in Ireland).

Source: FDA CDER's daily DECRS download (drls_reg.zip, a tab-separated text file inside). One row per registered
establishment: FEI number, DUNS, firm name, address, registration expiry, the operations it is registered for
(manufacture, API manufacture, analysis, pack, label, sterilize ...), and the registrant (parent) firm and DUNS.

Personal data: the file also names establishment and registrant CONTACT persons with their emails, and US agents
with phone numbers. None of these columns is read into the output. Some registrants and a few establishments are
individuals (sole traders); a firm or registrant name that looks like a personal name (two or three words, no
company word) is withheld and the row says so in `name_status`. The rule is cautious on purpose: it also withholds
some short company names; the FEI and DUNS numbers still identify every row.

Country: the ISO 3166 alpha-3 code FDA prints at the end of every address, e.g. "Ireland (IRL)", and the name in
front of it as FDA writes it (US territories such as Puerto Rico and Guam carry the code USA).
Count check: every data line must have the 14 published columns; the reply is refused when the header changes or
fewer than 5,000 establishments come back.
"""

import io
import re
import zipfile
from datetime import datetime

from ..http import fetch
from ..privacy import looks_personal

KEY = "fda_drug_establishments"
FIELDS = ["fei_number", "duns_number", "firm_name", "site_location", "country_code", "country", "registration_expiry",
          "operations", "registrant_name", "registrant_duns", "excluded", "name_status"]
URL = "https://www.accessdata.fda.gov/cder/drls_reg.zip"
HEADER = ["FEI_NUMBER", "DUNS_NUMBER", "FIRM_NAME", "ADDRESS", "EXPIRATION_DATE", "OPERATIONS",
          "ESTABLISHMENT_CONTACT_NAME", "ESTABLISHMENT_CONTACT_EMAIL", "AGENT_DETAILS", "REGISTRANT_NAME",
          "REGISTRANT_DUNS", "REGISTRANT_CONTACT_NAME", "REGISTRANT_CONTACT_EMAIL", "EXCLUSION_FLAG"]
MIN_ROWS = 5000
COUNTRY_RE = re.compile(r"^(.*?)\s*\(([A-Z]{3})\)\s*$")
# FDA writes a few country names with a comma ("Korea, South"); the last address segment alone would be "South"
COMMA_NAMES = {"South", "North"}



def fetch_raw() -> bytes:
    return fetch(URL, timeout=180)


def _iso(d: str) -> str:
    try:
        return datetime.strptime(d, "%m/%d/%Y").strftime("%Y-%m-%d")
    except ValueError:
        return d


def parse(raw: bytes, min_rows: int = MIN_ROWS) -> list:
    z = zipfile.ZipFile(io.BytesIO(raw))
    txt = [n for n in z.namelist() if n.lower().endswith(".txt")]
    if len(txt) != 1:
        raise RuntimeError(f"DECRS: expected one .txt file in the zip, found {txt}")
    data = z.read(txt[0])
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("cp1252")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    header = [h.strip() for h in lines[0].split("\t")]
    if [h for h in header if h] != HEADER:
        raise RuntimeError(f"DECRS: header changed: {header}")
    out = []
    for n, ln in enumerate(lines[1:], start=2):
        cells = [c.strip() for c in ln.split("\t")]
        if len(cells) < len(HEADER) or any(cells[len(HEADER):]):
            raise RuntimeError(f"DECRS line {n}: {len(cells)} columns")
        r = dict(zip(HEADER, cells))
        m = COUNTRY_RE.match(r["ADDRESS"])
        country, code = "", ""
        if m:
            parts = [p.strip() for p in m.group(1).split(",")]
            country, code = parts[-1], m.group(2)
            if country in COMMA_NAMES and len(parts) > 1:
                country = parts[-2] + ", " + country
        withheld = []
        firm, registrant = r["FIRM_NAME"], r["REGISTRANT_NAME"]
        if looks_personal(firm):
            firm = ""
            withheld.append("firm")
        if looks_personal(registrant):
            registrant = ""
            withheld.append("registrant")
        out.append({
            "fei_number": r["FEI_NUMBER"], "duns_number": r["DUNS_NUMBER"], "firm_name": firm,
            "site_location": r["ADDRESS"] if "firm" not in withheld else "", "country_code": code, "country": country,
            "registration_expiry": _iso(r["EXPIRATION_DATE"]), "operations": r["OPERATIONS"],
            "registrant_name": registrant, "registrant_duns": r["REGISTRANT_DUNS"],
            "excluded": r["EXCLUSION_FLAG"],
            "name_status": ("withheld: " + " and ".join(withheld) + " name may be a person") if withheld else "",
        })
    if len(out) < min_rows:
        raise RuntimeError(f"DECRS: only {len(out)} establishments (expected at least {min_rows})")
    out.sort(key=lambda r: (r["country_code"], r["fei_number"], r["duns_number"]))
    return out
