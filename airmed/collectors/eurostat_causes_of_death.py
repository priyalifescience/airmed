"""Eurostat: causes of death, age-standardised death rates per 100,000 inhabitants, by country, sex and year.

Table hlth_cd_asdr2 (standardised death rate by NUTS 2 region of residence; country and EU rows only). All 93
causes in Eurostat's European shortlist (ICD-10 chapters and the selected causes within them) are kept, for all
ages, total and by sex.

Dropped to keep the file small: NUTS 1/2 regions, and the age groups "less than 65 years" and "65 years or over"
(only age TOTAL is kept). Death counts (hlth_cd_aro) are not included.
"""

from . import _eurostat_health as h

KEY = "eurostat_causes_of_death"
TABLES = {
    "hlth_cd_asdr2": {"filters": [("age", "TOTAL")],
                      "dims": [("sex", "sex"), ("age", "age"), ("icd10", "cause")]},
}
FIELDS = h.fields_for([], TABLES)


def fetch_raw() -> bytes:
    return h.fetch_tables(TABLES)


def parse(raw: bytes) -> list:
    return h.parse_tables(raw, TABLES, FIELDS)
