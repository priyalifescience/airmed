"""Regenerate .zenodo.json (the text Zenodo shows for each GitHub release) from the live catalog.json.

    python tools/zenodo_meta.py --version 1.9.0 [--catalog <url or local catalog.json>] [--out <file>]

Run it before tagging a release, so the Zenodo record lists every dataset with its record count, grouped by topic.
It only writes a file; it never uploads anything (Zenodo reads .zenodo.json when the GitHub release is published).

DataCite metadata (ADS-1 section 1, DataCite 4.x through Zenodo's deposit fields):
  related_identifiers  the existing entries, plus isSupplementTo the GitHub repository and isDocumentedBy the
                       Airmid Data Standard (docs/standard/ADS-1.md)
  subjects             the EU data themes of the released datasets (registry "themes"), each with its EU
                       Publications Office authority URI, most used first
  dates                Collected: the earliest and latest collection date of the datasets in the catalog
"""
import argparse
import html
import json
import sys
import urllib.request
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from airmed.docs_out import REPO_URL, STANDARD_DOC_URL, THEME_LABELS, THEME_URI  # noqa: E402

BASE = "https://priyalifescience.com/opendata/airmid/v1/"
REGISTRY = ROOT / "sources" / "registry.json"
ZENODO_JSON = ROOT / ".zenodo.json"
# Related identifiers every record gets (Zenodo relation names, DataCite relationType in camel case).
RELATED = [
    {"identifier": REPO_URL, "relation": "isSupplementTo", "resource_type": "software"},
    {"identifier": STANDARD_DOC_URL, "relation": "isDocumentedBy", "resource_type": "other"},
]
GROUPS = [
    ("Clinical trials", ["ctgov_ireland", "ctgov_europe", "ctgov_india", "ctgov_china"]),
    ("Medicines and approvals", ["hpra_medicines", "ema_medicines", "ema_orphans", "eu_orphan_exclusivity", "ema_prime",
                                 "ema_paediatric_plans", "fda_approvals", "fda_orange_book", "fda_purple_book",
                                 "hc_approvals", "hc_drug_product_database", "dailymed_spl_index"]),
    ("Shortages and safety", ["ema_shortages", "fda_shortages", "ema_referrals", "ema_psusa", "mhra_safety_alerts",
                              "fda_device_recalls", "fda_warning_letters", "faers_counts", "ecdc_antimicrobial_consumption"]),
    ("Industry, trade and spending", ["cso_pharma_exports", "cso_pharma_industry_stats", "eurostat_pharma_trade",
                                      "eurostat_pharma_industry", "oecd_pharma_spending", "nhs_prescription_costs",
                                      "medicaid_drug_spending", "nadac_prices", "pharma_company_ids", "epa_pharma_licences",
                                      "eea_industrial_emissions_ireland", "dete_annual_employment_survey",
                                      "dete_employment_permits"]),
    ("Health services and research", ["ntpf_waiting_lists", "cordis_health", "openalex_ireland_pharma",
                                      "openalex_europe_pharma", "nih_ireland", "research_ireland_grants"]),
    ("Irish health system, public spending and parliament", ["cso_health_accounts", "cso_hospital_discharges",
                                                             "doh_health_key_trends", "ni_bso_gp_prescribing",
                                                             "etenders_health_awards", "oireachtas_medicine_questions"]),
    ("European national registers, prices and use", ["fr_bdpm_medicines", "fr_bdpm_compositions", "fr_bdpm_has_opinions",
                                                      "fr_bdpm_availability", "fr_open_medic", "nl_gip_medicine_use",
                                                      "it_aifa_reimbursed_medicines", "it_aifa_shortages",
                                                      "it_aifa_clinical_trials", "it_aifa_manufacturing_sites",
                                                      "it_aifa_medicines_spending", "scot_phs_prescribing",
                                                      "fi_fimea_medicines", "no_fest_medicines"]),
    ("Ireland in the world", ["fda_drug_recalls", "fda_ndc_directory", "hc_recalls", "hc_notice_of_compliance",
                              "sg_hsa_registered_products", "nz_pharmac_schedule", "worldbank_health_indicators"]),
    ("Prices, deals and mergers", ["pcrs_reimbursable_items", "sec_product_revenue", "sec_8k_deals",
                                   "ec_merger_cases_pharma"]),
    ("Switzerland and the Czech Republic", ["ch_specialities_list", "cz_sukl_medicines", "cz_sukl_supply_notices"]),
]


def read_catalog(where: str) -> dict:
    """catalog.json from a local path or a URL."""
    p = Path(where)
    if not str(where).startswith(("http://", "https://")) and p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    with urllib.request.urlopen(where, timeout=60) as r:
        return json.load(r)


def related_identifiers(existing=None) -> list:
    """The existing related identifiers, then RELATED; one entry per (identifier, relation)."""
    out, seen = [], set()
    for r in list(existing or []) + RELATED:
        k = (r.get("identifier"), r.get("relation"))
        if k not in seen:
            seen.add(k)
            out.append(dict(r))
    return out


def subjects(catalog: dict, sources: dict) -> list:
    """Zenodo subjects for the EU data themes of the catalog's datasets (registry "themes"), most used first: term
    = the theme's English label, identifier = its authority URI."""
    count = Counter(t for d in catalog.get("datasets", []) for t in (sources.get(d["key"]) or {}).get("themes") or [])
    return [{"term": THEME_LABELS.get(t, t), "identifier": THEME_URI + t, "scheme": "url"}
            for t, _ in sorted(count.items(), key=lambda kv: (-kv[1], kv[0]))]


def collected_dates(catalog: dict) -> list:
    """[{start, end, type "Collected", description}] over the datasets' collection dates ([] when none)."""
    days = sorted(str(d.get("retrieved", ""))[:10] for d in catalog.get("datasets", []) if d.get("retrieved"))
    if not days:
        return []
    return [{"start": days[0], "end": days[-1], "type": "Collected",
             "description": "Collection dates of the datasets in this release (each dataset's retrieved time is "
                            "in catalog.json)."}]


def build(z: dict, cat: dict, version: str, sources: dict) -> dict:
    """The .zenodo.json content: `z` (the current file) with description, version, keywords and the DataCite
    fields regenerated from the catalog and the registry."""
    z = dict(z)
    ds = {d["key"]: d for d in cat["datasets"]}
    total = sum(int(d["records"]) for d in ds.values())
    day = cat["release"][:10]
    placed = {k for _, keys in GROUPS for k in keys}
    groups = GROUPS + ([("Other", sorted(k for k in ds if k not in placed))] if set(ds) - placed else [])
    parts = [
        f"<p><strong>Airmid Éireann</strong> is the open-data project of Priya Life Science. It collects public records on "
        f"medicines, clinical trials, approvals, shortages, safety, trade, spending and research for Ireland, compared with Europe and the world "
        f"from official publishers, checks them, and releases them as CSV and JSON with each source's licence, typed "
        f"schemas, a data dictionary, dataset cards, checksums and DCAT-AP metadata, following the Airmid Data "
        f'Standard (<a href="{STANDARD_DOC_URL}">ADS-1</a>).</p>',
        f"<p>This software release contains the collectors and release builder. The data release of {day} holds "
        f"<strong>{len(ds)} datasets and {total:,} records</strong>, refreshed weekly at "
        f'<a href="{BASE}">priyalifescience.com/opendata/airmid/v1</a> '
        f'(index: <a href="{BASE}catalog.json">catalog.json</a>; search: <a href="{BASE}search/">search by meaning</a>).</p>',
    ]
    for title, keys in groups:
        items = [f"<li>{html.escape(ds[k]['title'])}: {int(ds[k]['records']):,} records "
                 f"({html.escape(ds[k]['publisher'].split(',')[0].split(' (')[0])})</li>" for k in keys if k in ds]
        if items:
            parts.append(f"<p><strong>{title}</strong></p><ul>{''.join(items)}</ul>")
    parts.append("<p>No personal names or contact details are published. The data have multiple licences: each dataset keeps "
                 "the licence of its source (listed in catalog.json and each datapackage.json); they are not all CC BY 4.0. "
                 "This software is EUPL-1.2. Not medical advice. Project page: "
                 '<a href="https://priyalifescience.com/airmed">priyalifescience.com/airmed</a>.</p>')
    z["description"] = "".join(parts)
    z["version"] = version
    z.pop("publication_date", None)  # Zenodo uses the GitHub release date
    kw = set(z.get("keywords", []))
    kw |= {"open data", "Europe", "Canada", "patents", "drug spending", "pharmacovigilance", "DCAT-AP"}
    z["keywords"] = sorted(kw, key=str.lower)
    z["related_identifiers"] = related_identifiers(z.get("related_identifiers"))
    subj = subjects(cat, sources)
    if subj:
        z["subjects"] = subj
    dates = collected_dates(cat)
    if dates:
        z["dates"] = dates
    return z


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", required=True)
    ap.add_argument("--catalog", default=BASE + "catalog.json", help="URL or local path of catalog.json")
    ap.add_argument("--zenodo", default=str(ZENODO_JSON), help="the .zenodo.json to start from")
    ap.add_argument("--out", help="where to write (default: the --zenodo file)")
    ap.add_argument("--registry", default=str(REGISTRY))
    a = ap.parse_args(argv)
    cat = read_catalog(a.catalog)
    sources = json.loads(Path(a.registry).read_text(encoding="utf-8")).get("sources", {})
    z = build(json.loads(Path(a.zenodo).read_text(encoding="utf-8")), cat, a.version, sources)
    out = Path(a.out or a.zenodo)
    out.write_text(json.dumps(z, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"{out.name}: version {a.version}, {len(cat['datasets'])} datasets, "
          f"{sum(int(d['records']) for d in cat['datasets']):,} records, {len(z['description'])} chars")


if __name__ == "__main__":
    main()
