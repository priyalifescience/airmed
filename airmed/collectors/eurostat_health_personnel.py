"""Eurostat: health personnel by country and year, in long format.

Two Eurostat tables, each row tagged with its table code:
- hlth_rs_prs2: physicians, nurses, midwives, dentists, pharmacists, physiotherapists and caring personnel, by
  working status (practising, professionally active, licensed to practise), as number, per 100,000 inhabitants and
  inhabitants per professional;
- hlth_rs_physcat: physicians by category (generalists, general practitioners, specialists and specialist groups),
  as number and per 100,000 inhabitants. This table has no working-status dimension, so work_status is empty.

EU and EFTA countries plus EU aggregates only (see _eurostat_health). Nothing else is dropped.
"""

from . import _eurostat_health as h

KEY = "eurostat_health_personnel"
TABLES = {
    "hlth_rs_prs2": {"dims": [("med_spec", "profession"), ("wstatus", "work_status")]},
    "hlth_rs_physcat": {"dims": [("med_spec", "profession")]},
}
FIELDS = h.fields_for([], TABLES)


def fetch_raw() -> bytes:
    return h.fetch_tables(TABLES)


def parse(raw: bytes) -> list:
    return h.parse_tables(raw, TABLES, FIELDS)
