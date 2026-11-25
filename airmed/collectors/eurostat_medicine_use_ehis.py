"""Eurostat: European Health Interview Survey (EHIS), share of people aged 15+ who report using medicines in the
past two weeks, by country, sex, age group and education level.

Two Eurostat tables, each row tagged with its table code and a plain medicine column:
- hlth_ehis_md1e: prescribed medicines;
- hlth_ehis_md2e: non-prescribed medicines (not prescribed by a doctor).
Survey waves 2014 (EHIS 2) and 2019 (EHIS 3). Units: percentage and age-standardised percentage.
EU and EFTA countries plus EU aggregates only (see _eurostat_health). Nothing else is dropped.
"""

from . import _eurostat_health as h

KEY = "eurostat_medicine_use_ehis"
_DIMS = [("isced11", "education"), ("sex", "sex"), ("age", "age")]
TABLES = {
    "hlth_ehis_md1e": {"dims": _DIMS, "extra": {"medicine": "prescribed"}},
    "hlth_ehis_md2e": {"dims": _DIMS, "extra": {"medicine": "non-prescribed"}},
}
FIELDS = h.fields_for(["medicine"], TABLES)


def fetch_raw() -> bytes:
    return h.fetch_tables(TABLES)


def parse(raw: bytes) -> list:
    return h.parse_tables(raw, TABLES, FIELDS)
