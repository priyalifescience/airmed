"""EMA / HERA: the Union list of critical medicines (Heads of Medicines Agencies, EMA and European Commission).

The list names active substances (by ATC level 5 code and route of administration) whose supply the EU treats as
critical. EMA publishes it only as an Excel workbook with one tab: a cover block (document reference, date, title with
version and revision), a header row, then the substances grouped under ATC heading rows (anatomical main group, e.g.
"A - Alimentary tract and metabolism", and pharmacological subgroup, e.g. "A02B - Drugs for peptic ulcer ...").
It is read with the standard library (zipfile + XML); no spreadsheet package is needed. The workbook names no
companies or people; document properties, images and the page footer are not read.
"""

import datetime as dt
import io
import re
import xml.etree.ElementTree as ET
import zipfile

from ..http import fetch

KEY = "ema_union_critical_medicines"
FIELDS = ["atc_code", "substance", "route_of_administration", "inclusion_date", "atc_anatomical_group",
          "therapeutic_area", "atc_subgroup", "atc_subgroup_name", "list_version", "list_date",
          "document_reference"]
URL = "https://www.ema.europa.eu/en/documents/other/union-list-critical-medicines-en.xlsx"
PAGE = ("https://www.ema.europa.eu/en/human-regulatory-overview/post-authorisation/"
        "medicine-shortages-availability-issues/availability-medicines-during-crises/union-list-critical-medicines")
MIN_RECORDS = 250          # version 2.1 rev 2 (4 Nov 2026) holds 299; the list only grows between versions

_M = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_PR = "{http://schemas.openxmlformats.org/package/2006/relationships}"
ATC5 = re.compile(r"[A-Z]\d{2}[A-Z]{2}\d{2}")
HEADING = re.compile(r"([A-Z](?:\d{2}(?:[A-Z]{1,2})?)?)\s+-\s+(.+)")
DOC_REF = re.compile(r"EMA/\d+/\d{4}")
MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                      "september", "october", "november", "december"], 1)}
# header text (start, lower case) -> our field; the ATC description header carries a long explanation after it
COLUMNS = (("atc level 5", "atc_code"), ("atc description", "substance"),
           ("route of administration", "route_of_administration"), ("date of inclusion", "inclusion_date"))


def fetch_raw() -> bytes:
    return fetch(URL, timeout=120)


def _clean(s) -> str:
    return re.sub(r"\s+", " ", str(s or "").replace("\xa0", " ")).strip()


def excel_date(value: str) -> str:
    """Excel serial day number (1900 system), dd/mm/yyyy, yyyy-mm-dd or '4 November 2026' -> YYYY-MM-DD; else ''."""
    v = _clean(value)
    if re.fullmatch(r"\d+(\.\d+)?", v):
        n = int(float(v))
        if 36526 <= n < 80000:                     # 2000..2119: the list dates from 2023
            return (dt.date(1899, 12, 30) + dt.timedelta(days=n)).isoformat()
        return ""
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", v)
    if m:
        return f"{m[3]}-{int(m[2]):02d}-{int(m[1]):02d}"
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})(?:[T ].*)?", v)
    if m:
        return f"{m[1]}-{m[2]}-{m[3]}"
    m = re.fullmatch(r"(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})", v)
    if m and m[2].lower() in MONTHS:
        return f"{m[3]}-{MONTHS[m[2].lower()]:02d}-{int(m[1]):02d}"
    return ""


def _col(ref: str) -> str:
    return re.match(r"[A-Z]+", ref)[0]


def _first_sheet(z: zipfile.ZipFile) -> str:
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    target = {r.get("Id"): r.get("Target") for r in rels.iter(_PR + "Relationship")}
    sheet = next(wb.iter(_M + "sheet"), None)
    if sheet is None:
        raise RuntimeError("Union list workbook has no worksheet")
    t = target[sheet.get(_R + "id")].lstrip("/")
    return t if t.startswith("xl/") else "xl/" + t


def _rows(z: zipfile.ZipFile):
    """Yield {column letter: cleaned text} for each non-empty row of the first worksheet."""
    strings = []
    if "xl/sharedStrings.xml" in z.namelist():
        strings = ["".join(t.text or "" for t in si.iter(_M + "t"))
                   for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall(_M + "si")]
    root = ET.fromstring(z.read(_first_sheet(z)))
    for row in root.iter(_M + "row"):
        cells = {}
        for c in row.findall(_M + "c"):
            v = c.find(_M + "v")
            if v is not None:
                val = strings[int(v.text)] if c.get("t") == "s" else v.text
            else:
                inline = c.find(_M + "is")
                val = "".join(t.text or "" for t in inline.iter(_M + "t")) if inline is not None else ""
            if _clean(val):
                cells[_col(c.get("r"))] = val
        if cells:
            yield cells


def list_version(title: str) -> str:
    """'Union list of critical medicines - version 2.1 (revision 2)' -> '2.1 (revision 2)'."""
    m = re.search(r"version\s+(\d+(?:\.\d+)*)(?:\s*\((revision\s+\d+)\))?", title, re.I)
    if not m:
        return ""
    return m[1] + (f" ({m[2].lower()})" if m[2] else "")


def parse(raw: bytes, min_records: int = MIN_RECORDS) -> list:
    z = zipfile.ZipFile(io.BytesIO(raw))
    header, version, list_date, doc_ref = None, "", "", ""
    groups, subgroup = {}, ("", "")
    out, seen = [], set()
    for cells in _rows(z):
        first = _clean(cells.get("A", ""))
        if header is None:
            if first.lower().startswith("atc level 5"):
                header = {}
                for col, text in cells.items():
                    low = _clean(text).lower()
                    for start, field in COLUMNS:
                        if low.startswith(start):
                            header[field] = col
                lost = [f for _, f in COLUMNS if f not in header]
                if lost:
                    raise RuntimeError(f"Union list: column(s) {lost} not found; layout changed")
            elif len(cells) == 1 and first:
                if not doc_ref and DOC_REF.fullmatch(first):
                    doc_ref = first
                elif not list_date and excel_date(first):
                    list_date = excel_date(first)
                elif not version and "critical medicines" in first.lower():
                    version = list_version(first)
            continue

        code = _clean(cells.get(header["atc_code"], ""))
        if not code:
            m = HEADING.fullmatch(_clean(cells.get(header["substance"], "")))
            if m and len(m[1]) == 1:
                groups[m[1]] = m[2]
            elif m:
                subgroup = (m[1], m[2])
            continue
        if not ATC5.fullmatch(code):
            continue                                   # footer rows ("See websites for contact details", ...)
        if code in seen:
            raise RuntimeError(f"Union list: ATC code {code} listed twice")
        seen.add(code)
        sub_code, sub_name = subgroup if code.startswith(subgroup[0]) and subgroup[0] else ("", "")
        out.append({
            "atc_code": code,
            "substance": _clean(cells.get(header["substance"], "")),
            "route_of_administration": _clean(cells.get(header["route_of_administration"], "")),
            "inclusion_date": excel_date(cells.get(header["inclusion_date"], "")),
            "atc_anatomical_group": code[0],
            "therapeutic_area": groups.get(code[0], ""),
            "atc_subgroup": sub_code,
            "atc_subgroup_name": sub_name,
            "list_version": version,
            "list_date": list_date,
            "document_reference": doc_ref,
        })
    if header is None:
        raise RuntimeError("Union list: header row ('ATC level 5') not found; layout changed")
    if len(out) < min_records:
        raise RuntimeError(f"only {len(out)} critical medicines; refusing a partial dataset")
    out.sort(key=lambda r: r["atc_code"])
    return out
