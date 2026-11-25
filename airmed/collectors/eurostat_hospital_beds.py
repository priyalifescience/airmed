"""Eurostat: hospital beds by country and year, in long format.

Two Eurostat tables, each row tagged with its table code:
- hlth_rs_bds1: hospital beds by function (curative, rehabilitative, long-term, other; HP.1 hospitals) and type of
  care (total, somatic, psychiatric);
- hlth_rs_bds2: hospital beds by hospital ownership (public, not-for-profit private, for-profit private).
Units: number, per 100,000 inhabitants, inhabitants per bed. Columns a table does not have are empty.

EU and EFTA countries plus EU aggregates only (see _eurostat_health). Nothing else is dropped.
"""

from . import _eurostat_health as h

KEY = "eurostat_hospital_beds"
TABLES = {
    "hlth_rs_bds1": {"dims": [("facility", "bed_type"), ("hlthcare", "care_type")]},
    "hlth_rs_bds2": {"dims": [("owner", "ownership")]},
}
FIELDS = h.fields_for([], TABLES)


def fetch_raw() -> bytes:
    return h.fetch_tables(TABLES)


def parse(raw: bytes) -> list:
    return h.parse_tables(raw, TABLES, FIELDS)
