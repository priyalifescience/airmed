"""Write DCAT-AP 3.0.1 metadata for a release, so open-data portals (data.gov.ie, data.europa.eu) can harvest it.

    python tools/dcat.py --dist dist/v1

Writes dist/v1/dcat.jsonld (JSON-LD) and dist/v1/dcat.ttl (Turtle) from catalog.json and the source registry
(sources/registry.json): one dcat:Catalog, a dcat:Dataset per dataset and a dcat:Distribution per file.

What goes where (DCAT-AP 3.0.1; ADS-1 section 5.3):
  - Licences are on the Distributions, never on the Dataset (DCAT-AP 3 has no licence on a Dataset). dct:license is
    one dct:LicenseDocument per licence: the EU licence authority URI (registry licence_nal) when there is one, else
    the licence's own page (the path the data packages give it); rdfs:label is the licence title and dct:type its
    ADMS licence type where the licence is a plain one (attribution, share-alike or public domain). A licence_id that
    combines licences ("A AND B") gets one node for the combination that names both. dct:rights is a
    dct:RightsStatement with the source's licence text (registry "licence") and its licence notes.
  - The source publisher is a foaf:Agent (one node per publisher), the dataset's dct:rightsHolder; the source
    endpoint is prov:wasDerivedFrom. Priya Life Science is the dct:publisher of the compiled release.
  - Each Dataset has dct:identifier (its key), dcat:version (the data version), dct:issued (registry
    first_released), dct:modified (the collection time), dct:temporal (when catalog.json gives the dataset a time
    span, "temporal" {"start", "end"}: release.py takes the earliest and latest value of its date-like fields, up to
    the release day), dct:spatial (registry spatial: EU
    country authority URIs, the EU continent Europe for "EU" and GeoNames Earth for "WORLD"), dcat:theme (registry
    themes), dcat:keyword (registry keywords), dct:accrualPeriodicity (registry cadence), dct:accessRights PUBLIC,
    dcat:landingPage only when the dataset has a web page of its own (registry browse_url other than /airmed),
    dct:conformsTo the ADS-1 standard, and foaf:page the release's quality.json (ADS-1 section 8). No dct:language:
    the registry does not record the language of each source's values (many are not in English).
  - Each Distribution has dcat:accessURL (the dataset folder), dcat:downloadURL, dct:format, dcat:mediaType,
    dct:license, dct:rights, the byte size and SHA-256 from catalog.json, and dct:conformsTo: the dataset's
    schema.json for the CSV, the Data Package v2 profile for datapackage.json (typed JSON), and Croissant 1.1 for
    croissant.json (tools/croissant.py; its byte size is given when the file is already in the release folder).
    quality.json (tools/quality_audit.py) and croissant.json are part of every ADS-1 release, so they are linked
    whether or not those tools ran before this one; the weekly gate refuses a release that lacks them.
Every vocabulary term used (EU authority tables, ADMS licence types) is one node in the graph, typed, with its
skos:inScheme and its English skos:prefLabel (LABELS), so the file can be checked against the DCAT-AP 3.0.1 SHACL
shapes (tools/gate/shacl/) without loading the vocabularies.
Checksums: spdx:algorithm is the SPDX 2 term http://spdx.org/rdf/terms#checksumAlgorithm_sha256 (the namespace
DCAT-AP 3.0.1 declares). The 3.0.1 vocabulary shapes expect "https://spdx.org/rdf/terms" there; SEMIC keeps the SPDX
2 IRIs (github.com/SEMICeu/DCAT-AP issues 402 and 478), so that one vocabulary-shape result is expected.
"""

import argparse
import copy
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from airmed.output import DATAPACKAGE_PROFILE, HOMEPAGE, JSON_COPY_DESCRIPTION, licence_entry, licence_tokens  # noqa: E402
from airmed.registry import licence_refs as registry_licence_refs, load_registry  # noqa: E402

BASE = "https://priyalifescience.com/opendata/airmid/v1/"
EU = "http://publications.europa.eu/resource/authority/"
IANA = "https://www.iana.org/assignments/media-types/"
ADMS_LICENCE_TYPE = "http://purl.org/adms/licencetype/"
CROISSANT_1_1 = "http://mlcommons.org/croissant/1.1"
# The public text of the Airmid Data Standard (ADS-1 section 11: docs/standard/ADS-1.md in the repository).
ADS1_URI = "https://github.com/priyalifescience/airmed/blob/main/docs/standard/ADS-1.md"
WORLD = "https://sws.geonames.org/6295630/"  # GeoNames "Earth" (the EU authority tables have no world entry)
EUROPE = EU + "continent/EUROPE"

# file kind -> (EU file-type code, IANA media type)
FORMATS = {"csv": ("CSV", "text/csv"), "json": ("JSON", "application/json"),
           "datapackage": ("JSON", "application/json"), "croissant": ("JSON_LD", "application/ld+json")}
FREQUENCY = {"P7D": "WEEKLY", "P1D": "DAILY", "P1M": "MONTHLY", "P3M": "QUARTERLY", "P1Y": "ANNUAL"}
# ISO 3166-1 alpha-2 (registry "spatial") -> alpha-3 (the EU country authority table's codes)
ISO3 = {"AT": "AUT", "AU": "AUS", "BE": "BEL", "BG": "BGR", "CA": "CAN", "CH": "CHE", "CN": "CHN", "CY": "CYP",
        "CZ": "CZE", "DE": "DEU", "DK": "DNK", "EE": "EST", "ES": "ESP", "FI": "FIN", "FR": "FRA", "GB": "GBR",
        "GR": "GRC", "HR": "HRV", "HU": "HUN", "IE": "IRL", "IN": "IND", "IS": "ISL", "IT": "ITA", "JP": "JPN",
        "LI": "LIE", "LT": "LTU", "LU": "LUX", "LV": "LVA", "MT": "MLT", "NL": "NLD", "NO": "NOR", "NZ": "NZL",
        "PL": "POL", "PT": "PRT", "RO": "ROU", "SE": "SWE", "SG": "SGP", "SI": "SVN", "SK": "SVK", "US": "USA"}
# ADMS licence type of the licences whose kind is plain (SPDX ids and the US public domain). Others get none.
LICENCE_TYPES = {
    "CC-BY-4.0": ["Attribution"], "CC-BY-3.0": ["Attribution"], "OGL-UK-2.0": ["Attribution"],
    "OGL-UK-3.0": ["Attribution"], "OGL-Canada-2.0": ["Attribution"], "etalab-2.0": ["Attribution"],
    "NLOD-1.0": ["Attribution"], "NLOD-2.0": ["Attribution"], "ODC-By-1.0": ["Attribution"],
    "CC-BY-SA-4.0": ["Attribution", "ViralEffect-ShareAlike"], "ODbL-1.0": ["Attribution", "ViralEffect-ShareAlike"],
    "CC0-1.0": ["PublicDomain"], "PDDL-1.0": ["PublicDomain"], "LicenseRef-airmid-us-public-domain": ["PublicDomain"],
}
# English preferred labels of the vocabulary terms this module can write (DCAT-AP 3.0.1: a Concept's skos:prefLabel
# and a Concept Scheme's dct:title are mandatory). EU authority tables: the Publications Office SPARQL endpoint
# (https://publications.europa.eu/webapi/rdf/sparql, skos:prefLabel / dct:title in English, read 2026-12-07).
# ADMS licence types: the ADMS controlled vocabulary that the DCAT-AP 3.0.1 SHACL imports load
# (https://github.com/SEMICeu/ADMS-AP/raw/master/purl.org/ADMS_SKOS_v1.00.rdf, read 2026-12-07).
LABELS = {
    **{EU + "country/" + k: v for k, v in {
        "AUS": "Australia", "AUT": "Austria", "BEL": "Belgium", "BGR": "Bulgaria", "CAN": "Canada",
        "CHE": "Switzerland", "CHN": "China", "CYP": "Cyprus", "CZE": "Czechia", "DEU": "Germany", "DNK": "Denmark",
        "ESP": "Spain", "EST": "Estonia", "FIN": "Finland", "FRA": "France", "GBR": "United Kingdom",
        "GRC": "Greece", "HRV": "Croatia", "HUN": "Hungary", "IND": "India", "IRL": "Ireland", "ISL": "Iceland",
        "ITA": "Italy", "JPN": "Japan", "LIE": "Liechtenstein", "LTU": "Lithuania", "LUX": "Luxembourg",
        "LVA": "Latvia", "MLT": "Malta", "NLD": "Netherlands", "NOR": "Norway", "NZL": "New Zealand",
        "POL": "Poland", "PRT": "Portugal", "ROU": "Romania", "SGP": "Singapore", "SVK": "Slovakia",
        "SVN": "Slovenia", "SWE": "Sweden", "USA": "United States"}.items()},
    EUROPE: "Europe",
    **{EU + "data-theme/" + k: v for k, v in {
        "AGRI": "Agriculture, fisheries, forestry and food", "ECON": "Economy and finance",
        "EDUC": "Education, culture and sport", "ENER": "Energy", "ENVI": "Environment",
        "GOVE": "Government and public sector", "HEAL": "Health", "INTR": "International issues",
        "JUST": "Justice, legal system and public safety", "OP_DATPRO": "Provisional data",
        "REGI": "Regions and cities", "SOCI": "Population and society", "TECH": "Science and technology",
        "TRAN": "Transport"}.items()},
    EU + "file-type/CSV": "CSV", EU + "file-type/JSON": "JSON", EU + "file-type/JSON_LD": "JSON-LD",
    **{EU + "frequency/" + k: k.lower() for k in ("WEEKLY", "DAILY", "MONTHLY", "QUARTERLY", "ANNUAL")},
    EU + "access-right/PUBLIC": "public",
    EU + "language/ENG": "English",
    ADMS_LICENCE_TYPE + "Attribution": "Attribution",
    ADMS_LICENCE_TYPE + "PublicDomain": "Public domain",
    ADMS_LICENCE_TYPE + "ViralEffect-ShareAlike": "Viral effect (a.k.a. Share-alike)",
}
SCHEME_TITLES = {EU + "data-theme": "Data theme"}  # the authority table's dct:title (same source, same day)
PUBLISHER = {"@id": "https://priyalifescience.com/#organization", "@type": "foaf:Agent",
             "foaf:name": "Priya Life Science", "foaf:homepage": {"@id": "https://priyalifescience.com"}}
CONTACT = {"@id": BASE + "dcat.jsonld#contact", "@type": ["vcard:Kind", "vcard:Organization"],
           "vcard:fn": "Priya Life Science", "vcard:hasEmail": {"@id": "mailto:info@priyalifescience.com"}}
CONTEXT = {"dcat": "http://www.w3.org/ns/dcat#", "dct": "http://purl.org/dc/terms/", "foaf": "http://xmlns.com/foaf/0.1/",
           "prov": "http://www.w3.org/ns/prov#", "vcard": "http://www.w3.org/2006/vcard/ns#",
           "xsd": "http://www.w3.org/2001/XMLSchema#", "spdx": "http://spdx.org/rdf/terms#",
           "rdfs": "http://www.w3.org/2000/01/rdf-schema#", "skos": "http://www.w3.org/2004/02/skos/core#"}
CATALOG_DESCRIPTION = ("Open datasets on medicines, clinical trials, approvals, shortages, safety, trade, spending and "
                       "research for Ireland and Europe, collected from official publishers with their source licences.")


def iri(url: str) -> str:
    """A URL from the registry as an IRI RDF accepts: an endpoint written as a template ("/{table}/...", "{a,b}.csv")
    is cut back to the path before the first "{" (the API's base), and characters that IRIs do not allow are
    percent-encoded."""
    url = str(url)
    if "{" in url:
        url = url[:url.index("{")]
        url = url[:url.rfind("/") + 1] if "/" in url[8:] else url
    return re.sub(r'[\x00-\x20<>"{}|^`\\]', lambda m: "%%%02X" % ord(m.group()), url)


def first_url(text: str, fallback: str) -> str:
    """Some source_endpoint values list several URLs or add a note; DCAT needs one clean URI."""
    for tok in (text or "").replace(";", " ").split():
        if tok.startswith(("https://", "http://")):
            return iri(tok.rstrip(",.)"))
    return iri(fallback)


def lit(v, lang="en"):
    return {"@value": v, "@language": lang}


def concept(uri: str, scheme: str, rdf_type, terms: dict = None) -> dict:
    """A term of a controlled vocabulary, typed as DCAT-AP expects, with its scheme and English label (LABELS).
    With `terms` (uri -> node, written once in the graph) the node is kept there and a reference is returned."""
    node = {"@id": uri, "@type": rdf_type, "skos:inScheme": {"@id": scheme}}
    if uri in LABELS:
        node["skos:prefLabel"] = lit(LABELS[uri])
    else:
        print(f"dcat: WARN no label for vocabulary term {uri}", file=sys.stderr)
    if terms is None:
        return node
    terms.setdefault(uri, node)
    return {"@id": uri}


def standard(uri: str, terms: dict = None) -> dict:
    """A dct:Standard that a file conforms to (a node once in the graph when `terms` is given)."""
    node = {"@id": iri(uri), "@type": "dct:Standard"}
    if terms is None:
        return node
    terms.setdefault(node["@id"], node)
    return {"@id": node["@id"]}


def when(value: str) -> dict:
    """A date literal typed as DCAT-AP accepts: xsd:gYear, xsd:gYearMonth, xsd:date or xsd:dateTime."""
    v = str(value)
    if re.fullmatch(r"[0-9]{4}", v):
        t = "xsd:gYear"
    elif re.fullmatch(r"[0-9]{4}-[0-9]{2}", v):
        t = "xsd:gYearMonth"
    elif re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", v):
        t = "xsd:date"
    else:
        t = "xsd:dateTime"
    return {"@value": v, "@type": t}


def own_page(d: dict) -> str:
    """The dataset's own web page (registry browse_url), or "" when it only has its card on /airmed."""
    browse = (d.get("browse_url") or "").rstrip("/")
    return d["browse_url"] if browse and browse != HOMEPAGE.rstrip("/") else ""


def spatial_uris(codes) -> list:
    out = []
    for c in codes or []:
        if c == "EU":
            uri = EUROPE
        elif c == "WORLD":
            uri = WORLD
        elif c in ISO3:
            uri = EU + "country/" + ISO3[c]
        else:
            print(f"dcat: WARN no authority URI for spatial value {c!r}; left out", file=sys.stderr)
            continue
        if uri not in out:
            out.append(uri)
    return out


def spatial_node(uri: str) -> dict:
    if uri == WORLD:
        return {"@id": uri, "@type": "dct:Location"}
    scheme = EU + ("continent" if uri == EUROPE else "country")
    return concept(uri, scheme, ["dct:Location", "skos:Concept"])


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60] or "publisher"


def licence_node(key: str, src: dict, refs: dict, terms: dict = None) -> dict:
    """The dct:LicenseDocument of a dataset's distributions (see the module docstring)."""
    tokens = licence_tokens(src.get("licence_id"))
    entries = [licence_entry(t, refs) for t in tokens]
    if len(tokens) == 1:
        entry = entries[0]
        nal = src.get("licence_nal") or ""
        node = {"@id": iri(nal or entry.get("path") or src["licence_url"]), "@type": "dct:LicenseDocument",
                "rdfs:label": lit(entry.get("title") or tokens[0])}
        if nal:
            node["skos:inScheme"] = {"@id": EU + "licence"}
            if entry.get("path"):
                node["rdfs:seeAlso"] = {"@id": iri(entry["path"])}
        types = LICENCE_TYPES.get(tokens[0])
        if types:
            node["dct:type"] = [concept(ADMS_LICENCE_TYPE + t, ADMS_LICENCE_TYPE + "1.0", "skos:Concept", terms)
                                for t in types]
        return node
    if not tokens:  # no licence_id (only a held source can get here): the source's licence statement
        return {"@id": iri(src["licence_url"]), "@type": "dct:LicenseDocument", "rdfs:label": lit(src["licence"])}
    return {"@id": BASE + key + "/#licence", "@type": "dct:LicenseDocument",
            "rdfs:label": lit(" AND ".join(f"{e.get('title') or t} ({t})" for t, e in zip(tokens, entries))),
            "rdfs:seeAlso": [{"@id": iri(e["path"])} for e in entries if e.get("path")]}


def rights_node(key: str, d: dict) -> dict:
    node = {"@id": BASE + key + "/#rights", "@type": "dct:RightsStatement", "rdfs:label": lit(d["licence"]),
            "rdfs:seeAlso": {"@id": iri(d["licence_url"])}}
    notes = list(d.get("licence_notes") or [])
    if d.get("attribution"):
        notes.insert(0, "Attribution: " + d["attribution"])
    if notes:
        node["rdfs:comment"] = [lit(n) for n in notes]
    return node


def distribution(d: dict, kind: str, url: str, licence_id: str, rights_id: str, sha256: str = "",
                 size=None, terms: dict = None) -> dict:
    code, media = FORMATS[kind]
    dsid = BASE + d["key"] + "/"
    title = {"csv": "CSV", "json": "JSON", "datapackage": "Data Package descriptor", "croissant": "Croissant"}[kind]
    description = {
        "csv": ("The records as CSV (UTF-8, comma-separated, header row). Column types, units, missing values and "
                "the key are in schema.json."),
        "json": JSON_COPY_DESCRIPTION,
        "datapackage": ("Frictionless Data Package (v2) descriptor of this dataset: its CSV and JSON files, "
                        "licences, source and typed schema."),
        "croissant": ("Croissant 1.1 metadata of this dataset, with the Responsible AI extension, for machine "
                      "learning tools; it carries this dataset's own licence."),
    }[kind]
    url = iri(url)
    dist = {"@id": url + "#distribution", "@type": "dcat:Distribution",
            "dct:title": lit(f"{d['title']} ({title})"), "dct:description": lit(description),
            "dcat:accessURL": {"@id": dsid}, "dcat:downloadURL": {"@id": url},
            "dcat:mediaType": {"@id": IANA + media, "@type": "dct:MediaType"},
            "dct:format": concept(EU + "file-type/" + code, EU + "file-type", ["dct:MediaTypeOrExtent", "skos:Concept"],
                                  terms),
            "dct:license": {"@id": licence_id}, "dct:rights": {"@id": rights_id}}
    if kind == "csv":  # the dataset's own schema: described here, not shared
        dist["dct:conformsTo"] = standard(d.get("schema_url") or dsid + "schema.json")
    elif kind in ("datapackage", "croissant"):
        dist["dct:conformsTo"] = standard(DATAPACKAGE_PROFILE if kind == "datapackage" else CROISSANT_1_1, terms)
    if d.get("retrieved"):
        dist["dct:modified"] = when(d["retrieved"])
    if size:
        dist["dcat:byteSize"] = {"@value": str(size), "@type": "xsd:nonNegativeInteger"}
    if sha256:
        dist["spdx:checksum"] = {"@type": "spdx:Checksum",
                                 "spdx:algorithm": {"@id": "spdx:checksumAlgorithm_sha256",
                                                    "@type": "spdx:ChecksumAlgorithm"},
                                 "spdx:checksumValue": {"@value": sha256, "@type": "xsd:hexBinary"}}
    return dist


def temporal_node(span) -> "dict | None":
    if not isinstance(span, dict):
        return None
    start, end = span.get("start") or span.get("startDate"), span.get("end") or span.get("endDate")
    if not (start or end):
        return None
    node = {"@type": "dct:PeriodOfTime"}
    if start:
        node["dcat:startDate"] = when(start)
    if end:
        node["dcat:endDate"] = when(end)
    return node


def build(catalog: dict, registry: dict = None, refs: dict = None, dist: Path = None) -> dict:
    """The DCAT-AP JSON-LD document for a release. `registry` (sources) and `refs` (licence_refs) are read from
    sources/registry.json when not given; `dist` (the release folder), when given, supplies the byte size of each
    <key>/croissant.json already written there."""
    registry = load_registry() if registry is None else registry
    refs = registry_licence_refs() if refs is None else refs
    dist = Path(dist) if dist is not None else None
    homepage = catalog.get("homepage", HOMEPAGE)
    agents, licences, rights, terms, datasets, issued, catalog_spatial = {}, {}, [], {}, [], [], []
    ads1 = {"@id": ADS1_URI, "@type": "dct:Standard", "rdfs:label": lit("Airmid Data Standard v1 (ADS-1)")}
    quality = {"@id": BASE + "quality.json", "@type": "foaf:Document",
               "dct:title": lit("Airmid Éireann quality report (quality.json, ADS-1 section 8)")}

    for d in catalog["datasets"]:
        key = d["key"]
        src = dict(registry.get(key) or {})
        for k in ("licence", "licence_url", "licence_id"):  # the catalog's copy wins: it is what was released
            if d.get(k):
                src[k] = d[k]
        dsid = BASE + key + "/"
        publisher = d.get("publisher") or src.get("publisher") or ""
        if publisher not in agents:
            slug, n = _slug(publisher), 2
            used = {a["@id"] for a in agents.values()}
            aid = BASE + "dcat.jsonld#publisher-" + slug
            while aid in used:
                aid, n = BASE + f"dcat.jsonld#publisher-{slug}-{n}", n + 1
            agents[publisher] = {"@id": aid, "@type": "foaf:Agent", "foaf:name": publisher}
        lic = licence_node(key, src, refs, terms)
        licences.setdefault(lic["@id"], lic)
        rts = rights_node(key, d)
        rights.append(rts)

        files = {f["format"]: f for f in d.get("files", [])}
        dists = []
        for kind in ("csv", "json", "datapackage"):
            f = files.get(kind)
            if f:
                dists.append(distribution(d, kind, f["url"], lic["@id"], rts["@id"], f.get("sha256", ""),
                                          f.get("bytes"), terms))
        path = dist / key / "croissant.json" if dist is not None else None
        dists.append(distribution(d, "croissant", d.get("croissant_url") or dsid + "croissant.json",
                                  lic["@id"], rts["@id"], size=path.stat().st_size if path and path.exists() else None,
                                  terms=terms))

        endpoint = first_url(d.get("source_endpoint") or src.get("endpoint"), d["licence_url"])
        description = (f"{d['title']}. {d.get('records', 0):,} records, collected {(d.get('retrieved') or '')[:10]} "
                       f"from {publisher}. {d.get('attribution', '')} Part of Airmid Éireann, Ireland's open pharma "
                       "data project.")
        ds = {"@id": dsid, "@type": "dcat:Dataset",
              "dct:identifier": key,
              "dct:title": lit(d["title"]),
              "dct:description": lit(" ".join(description.split())),
              "dct:publisher": {"@id": PUBLISHER["@id"]},
              "dct:rightsHolder": {"@id": agents[publisher]["@id"]},
              "prov:wasDerivedFrom": {"@id": endpoint}}
        version = d.get("version") or catalog.get("version")
        if version:
            ds["dcat:version"] = version
        first = d.get("first_released") or src.get("first_released")
        if first:
            ds["dct:issued"] = when(first)
            issued.append(first)
        ds["dct:modified"] = when(d.get("retrieved") or catalog["release"])
        span = temporal_node(d.get("temporal"))
        if span:
            ds["dct:temporal"] = span
        places = spatial_uris(d.get("spatial") or src.get("spatial"))
        if places:
            ds["dct:spatial"] = [{"@id": u} for u in places]
            for u in places:
                terms.setdefault(u, spatial_node(u))
                if u not in catalog_spatial:
                    catalog_spatial.append(u)
        frequency = FREQUENCY.get(src.get("cadence") or "P7D")
        if frequency:
            ds["dct:accrualPeriodicity"] = concept(EU + "frequency/" + frequency, EU + "frequency",
                                                   ["dct:Frequency", "skos:Concept"], terms)
        ds["dct:accessRights"] = concept(EU + "access-right/PUBLIC", EU + "access-right",
                                         ["dct:RightsStatement", "skos:Concept"], terms)
        themes = src.get("themes") or ["HEAL"]
        ds["dcat:theme"] = [concept(EU + "data-theme/" + t, EU + "data-theme", "skos:Concept", terms) for t in themes]
        keywords = d.get("keywords") or src.get("keywords") or []
        if keywords:
            ds["dcat:keyword"] = [lit(k) for k in keywords]
        page = own_page(d)
        if page:
            ds["dcat:landingPage"] = {"@id": iri(page), "@type": "foaf:Document"}
        ds["foaf:page"] = {"@id": quality["@id"]}
        ds["dct:conformsTo"] = {"@id": ADS1_URI}
        ds["dcat:contactPoint"] = {"@id": CONTACT["@id"]}
        ds["dcat:distribution"] = dists
        datasets.append(ds)

    cat = {"@id": BASE + "dcat.jsonld#catalog", "@type": "dcat:Catalog",
           "dct:title": lit(catalog["name"]),
           "dct:description": lit(CATALOG_DESCRIPTION),
           "dct:publisher": {"@id": PUBLISHER["@id"]},
           "foaf:homepage": {"@id": homepage, "@type": "foaf:Document"},
           "dct:modified": when(catalog["release"])}
    if issued:
        cat["dct:issued"] = when(min(issued))
    cat["dct:language"] = concept(EU + "language/ENG", EU + "language", ["dct:LinguisticSystem", "skos:Concept"],
                                  terms)
    if catalog_spatial:
        cat["dct:spatial"] = [{"@id": u} for u in catalog_spatial]
    cat["dcat:themeTaxonomy"] = {"@id": EU + "data-theme", "@type": "skos:ConceptScheme",
                                 "dct:title": lit(SCHEME_TITLES[EU + "data-theme"])}
    cat["dcat:dataset"] = [{"@id": x["@id"]} for x in datasets]
    graph = [PUBLISHER, CONTACT, ads1, quality, cat] + list(agents.values()) + list(licences.values()) + rights \
        + list(terms.values()) + datasets
    return {"@context": CONTEXT, "@graph": graph}


# ------------------------------------------------------------------------------------------------------- Turtle

def esc(s: str) -> str:
    return (s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r")
            .replace("\t", "\\t"))


def _iri(i: str, prefixes) -> str:
    if ":" in i and not i.startswith(("http://", "https://", "mailto:")) and i.split(":", 1)[0] in prefixes:
        return i  # a prefixed name such as dcat:Dataset
    return "<" + re.sub(r'[\x00-\x20<>"{}|^`\\]', lambda m: "%%%02X" % ord(m.group()), i) + ">"


def to_turtle(doc: dict) -> str:
    """Small JSON-LD (this module's shape only) to Turtle writer, so portals that want Turtle get it without extra
    libraries. Nodes with their own @id become subjects; nodes without one become blank nodes in place."""
    prefixes = doc["@context"]
    pre = "".join(f"@prefix {k}: <{v}> .\n" for k, v in prefixes.items()) + "\n"

    def val(v):
        if isinstance(v, dict):
            if "@value" in v:
                if "@language" in v:
                    return f'"{esc(v["@value"])}"@{v["@language"]}'
                if "@type" in v:
                    return f'"{esc(v["@value"])}"^^{v["@type"]}'
                return f'"{esc(v["@value"])}"'
            if set(v) == {"@id"}:
                return _iri(v["@id"], prefixes)
            return "[ " + " ; ".join(f"{p} {val(o)}" for p, o in props(v)) + " ]"
        if isinstance(v, list):
            return " , ".join(val(x) for x in v)
        return f'"{esc(str(v))}"'

    def props(node):
        items = []
        if "@type" in node:
            types = node["@type"] if isinstance(node["@type"], list) else [node["@type"]]
            items.append(("a", [{"@id": t} for t in types]))
        items += [(k, v) for k, v in node.items() if not k.startswith("@")]
        return items

    graph, seen = [], {}

    def lift(node):  # nested nodes that have their own @id become top-level subjects (as in JSON-LD)
        for k, v in list(node.items()):
            if k.startswith("@"):
                continue
            items = v if isinstance(v, list) else [v]
            new_items = []
            for it in items:
                if isinstance(it, dict) and "@id" in it and len(it) > 1:
                    lift(it)
                    add(it)
                    new_items.append({"@id": it["@id"]})
                else:
                    if isinstance(it, dict) and "@value" not in it:
                        lift(it)
                    new_items.append(it)
            node[k] = new_items if isinstance(v, list) else new_items[0]

    def add(node):
        if node["@id"] in seen:  # the same subject described twice: merge (identical nodes add nothing)
            old = seen[node["@id"]]
            for k, v in node.items():
                if k not in old:
                    old[k] = v
            return
        seen[node["@id"]] = node
        graph.append(node)

    for node in copy.deepcopy(doc["@graph"]):
        lift(node)
        add(node)
    out = [f"{_iri(n['@id'], prefixes)}\n    " + " ;\n    ".join(f"{p} {val(o)}" for p, o in props(n)) + " .\n"
           for n in graph]
    return pre + "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dist", default="dist/v1")
    a = ap.parse_args(argv)
    dist = Path(a.dist)
    catalog = json.loads((dist / "catalog.json").read_text(encoding="utf-8"))
    doc = build(catalog, dist=dist)
    (dist / "dcat.jsonld").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    (dist / "dcat.ttl").write_text(to_turtle(doc), encoding="utf-8")
    print(f"dcat: {len(catalog['datasets'])} datasets -> {dist / 'dcat.jsonld'}, {dist / 'dcat.ttl'}")


if __name__ == "__main__":
    main()
