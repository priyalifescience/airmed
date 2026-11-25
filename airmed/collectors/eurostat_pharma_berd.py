"""Eurostat: business enterprise R&D expenditure (BERD) in pharmaceutical manufacturing (NACE Rev. 2 C21), by
country and year, with manufacturing (C) and all activities (TOTAL) alongside for comparison.

Table rd_e_berdindr2 (BERD by NACE Rev. 2 activity), all units: million euro, euro per inhabitant, million national
currency, million PPS, PPS at 2005 prices, % of GDP. Other NACE activities are not requested.
EU and EFTA countries plus EU/euro-area aggregates only (see _eurostat_health).
"""

from . import _eurostat_health as h

KEY = "eurostat_pharma_berd"
NACE = ["C21", "C", "TOTAL"]
TABLES = {
    "rd_e_berdindr2": {"filters": [("nace_r2", n) for n in NACE], "dims": [("nace_r2", "nace")]},
}
FIELDS = h.fields_for([], TABLES)


def fetch_raw() -> bytes:
    return h.fetch_tables(TABLES)


def parse(raw: bytes) -> list:
    return h.parse_tables(raw, TABLES, FIELDS)
