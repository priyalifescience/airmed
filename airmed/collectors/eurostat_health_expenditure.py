"""Eurostat: current health care expenditure (System of Health Accounts, SHA 2011) by country and year, long format.

Two Eurostat tables, each row tagged with its table code:
- hlth_sha11_hc: by function (ICHA-HC: curative, rehabilitative, long-term care, ancillary, medical goods incl.
  pharmaceuticals HC51, prevention, governance), 58 categories;
- hlth_sha11_hf: by financing scheme (ICHA-HF: government, compulsory insurance, voluntary, out-of-pocket), 16
  categories.
The category column holds the function (hc table) or the financing scheme (hf table).

Units kept: million euro, euro per inhabitant, PPS per inhabitant, % of GDP and % of current health expenditure.
Dropped to keep the file small: constant-price units (2010 and 2015 prices), national-currency units and million PPS.
EU and EFTA countries plus EU/euro-area aggregates only (see _eurostat_health).
"""

from . import _eurostat_health as h

KEY = "eurostat_health_expenditure"
UNITS = ["MIO_EUR", "EUR_HAB", "PPS_HAB", "PC_GDP", "PC_CHE"]
_UNIT_FILTER = [("unit", u) for u in UNITS]
TABLES = {
    "hlth_sha11_hc": {"filters": _UNIT_FILTER, "dims": [("icha11_hc", "category")]},
    "hlth_sha11_hf": {"filters": _UNIT_FILTER, "dims": [("icha11_hf", "category")]},
}
FIELDS = h.fields_for([], TABLES)


def fetch_raw() -> bytes:
    return h.fetch_tables(TABLES)


def parse(raw: bytes) -> list:
    return h.parse_tables(raw, TABLES, FIELDS)
