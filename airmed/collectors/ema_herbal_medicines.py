"""EMA: herbal substances assessed by the Committee on Herbal Medicinal Products (HMPC): EU herbal monographs, EU
list entries and public statements, with assessment status and dates.

Sister file of the EMA tables on https://www.ema.europa.eu/en/medicines/download-medicine-data . EMA publishes it
only as XLSX (no JSON name answered, 25 Nov 2026); it is read with the standard library (zipfile + XML), one sheet,
a few title rows, then a header row starting "Latin name".

Botanical names: EMA's export drops the space between a species and its author (italic runs are joined), giving
"Fragaria vescaL." and "Fragaria moschataWeston". Airmid puts the space back where a lower-case letter is followed
directly by a capital ("Fragaria vesca L."). All other text is kept as EMA writes it. No companies or persons.
"""

import datetime as dt
import io
import re
import xml.etree.ElementTree as ET
import zipfile

from ..http import fetch
from ..util import iso_date, split_list, yes

KEY = "ema_herbal_medicines"
FIELDS = ["latin_name", "english_name", "botanical_name", "combination", "therapeutic_area", "status",
          "assessment_outcome", "additional_information", "inventory_date", "priority_list_date", "url",
          "first_published", "last_updated"]
URL = "https://www.ema.europa.eu/en/documents/report/medicines-output-herbal_medicines-report_en.xlsx"
MIN_RECORDS = 170

_M = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
# header text in the workbook (lower case) -> our field
COLUMNS = {
    "latin name": "latin_name", "combination": "combination", "english common name": "english_name",
    "botanical name": "botanical_name", "therapeutic area": "therapeutic_area", "status": "status",
    "outcome of european assessment": "assessment_outcome", "additional information": "additional_information",
    "date added to the inventory": "inventory_date", "date added to the priority list": "priority_list_date",
    "first published date": "first_published", "last updated date": "last_updated",
    "herbal medicine url": "url",
}


def fetch_raw() -> bytes:
    return fetch(URL, timeout=120)


def _clean(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def cell_date(value: str) -> str:
    """dd/mm/yyyy text or an Excel serial day number -> YYYY-MM-DD; '' when empty."""
    v = _clean(value)
    if re.fullmatch(r"\d+(\.0+)?", v):
        n = int(float(v))
        return (dt.date(1899, 12, 30) + dt.timedelta(days=n)).isoformat() if 20000 < n < 80000 else ""
    return iso_date(v)


def read_table(raw: bytes, first_header: str, columns: dict, label: str) -> list:
    """Rows of the first worksheet below the header row whose column A is `first_header`, as {field: text}.

    Shared with ema_outside_eu_opinions (same EMA export layout). Raises when the header or a column is missing."""
    try:
        z = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile:
        raise RuntimeError(f"{label}: reply is not an XLSX workbook")
    strings = []
    if "xl/sharedStrings.xml" in z.namelist():
        strings = ["".join(t.text or "" for t in si.iter(_M + "t"))
                   for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall(_M + "si")]
    sheets = sorted(n for n in z.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n))
    if not sheets:
        raise RuntimeError(f"{label}: workbook has no worksheet")
    header, out = None, []
    for row in ET.fromstring(z.read(sheets[0])).iter(_M + "row"):
        cells = {}
        for c in row.findall(_M + "c"):
            v = c.find(_M + "v")
            if v is not None:
                val = strings[int(v.text)] if c.get("t") == "s" else v.text
            else:
                inline = c.find(_M + "is")
                val = "".join(t.text or "" for t in inline.iter(_M + "t")) if inline is not None else ""
            val = _clean(val)
            if val:
                cells[re.match(r"[A-Z]+", c.get("r"))[0]] = val
        if not cells:
            continue
        if header is None:
            if cells.get("A", "").lower() == first_header:
                header = {col: columns[h.lower()] for col, h in cells.items() if h.lower() in columns}
                lost = set(columns.values()) - set(header.values())
                if lost:
                    raise RuntimeError(f"{label}: column(s) {sorted(lost)} not found; layout changed")
            continue
        out.append({f: cells.get(col, "") for col, f in header.items()})
    if header is None:
        raise RuntimeError(f"{label}: header row not found; layout changed")
    return out


def parse(raw: bytes, min_records: int = MIN_RECORDS) -> list:
    out = []
    for r in read_table(raw, "latin name", COLUMNS, "EMA herbal medicines"):
        if not r["latin_name"] or not r["url"]:
            continue
        out.append({
            "latin_name": r["latin_name"],
            "english_name": r["english_name"],
            "botanical_name": "; ".join(re.sub(r"(?<=[a-z])(?=[A-Z])", " ", b) for b in split_list(r["botanical_name"])),
            "combination": yes(r["combination"]),
            "therapeutic_area": split_list(r["therapeutic_area"]),
            "status": r["status"],
            "assessment_outcome": "; ".join(split_list(r["assessment_outcome"])),
            "additional_information": r["additional_information"],
            "inventory_date": cell_date(r["inventory_date"]),
            "priority_list_date": cell_date(r["priority_list_date"]),
            "url": r["url"],
            "first_published": cell_date(r["first_published"]),
            "last_updated": cell_date(r["last_updated"]),
        })
    if len(out) < min_records:
        raise RuntimeError(f"only {len(out)} herbal substances; refusing a partial dataset")
    urls = [r["url"] for r in out]
    if len(set(urls)) != len(urls):
        raise RuntimeError("EMA herbal medicines: duplicate URLs")
    out.sort(key=lambda r: (r["latin_name"].lower(), r["url"]))
    return out
