"""Package a release as one zip for a citable DATA deposit (Zenodo "dataset"), separate from the software DOI.

    python tools/data_archive.py --dist dist/v1 --out archives

Writes archives/airmid-eireann-data-<YYYY-MM-DD>.zip containing, per dataset, the CSV and its ADS-1 metadata
(datapackage.json, schema.json, croissant.json, the dataset card README.md and dictionary.csv), plus the release-level
files in DOCS (catalog, root Data Package, Croissant, data dictionaries, quality report, provenance, release check,
changelog, release card, llms.txt, citation files, DCAT metadata and the medicine cross-reference) and SHA256SUMS.txt;
and archives/zenodo-data-metadata-<date>.json: the deposit description to paste (or send through the Zenodo API) by
the account owner. This tool never uploads anything. JSON copies and the search index are left out: they are derived
from the CSVs. Files a release does not have are skipped.
The Croissant files in the zip are the FROZEN ones (ADS-1 section 4.5: "Zenodo and Kaggle copies are frozen:
isLiveDataset: false, with checksums"), written for the archive by tools/croissant.py frozen_docs(): the sha256 of
every CSV, and contentUrl pointing at the CSV inside the zip (relative), never at the website file that the next
weekly refresh replaces. The live croissant.json files of the release folder are not copied.
"""

import argparse
import hashlib
import json
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from croissant import frozen_docs  # noqa: E402
from zenodo_meta import collected_dates, related_identifiers, subjects  # noqa: E402

REGISTRY = Path(__file__).resolve().parent.parent / "sources" / "registry.json"

# Release-level files (ADS-1 section 2.1), in this order in the zip.
DOCS = ["catalog.json", "datapackage.json", "croissant.json", "README.md", "llms.txt", "DATA_DICTIONARY.md",
        "data_dictionary.csv", "quality.json", "quality.md", "provenance.json", "g2.json", "CHANGELOG.md",
        "citation.bib", "citation.ris", "dcat.jsonld", "dcat.ttl",
        "links/medicine_links.csv", "links/medicine_links.json", "links/schema.json"]
# Per-dataset files (ADS-1 section 2.2) other than the JSON copy; "{key}" is the dataset key.
DATASET_FILES = ["{key}.csv", "datapackage.json", "schema.json", "croissant.json", "README.md", "dictionary.csv"]


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def deposit_metadata(catalog: dict, sources: dict = None) -> dict:
    """The Zenodo deposit metadata for the data archive of this catalog's release."""
    day = catalog["release"][:10]
    total = sum(int(d.get("records", 0)) for d in catalog["datasets"])
    names = sorted({d["publisher"].split(",")[0].split(" (")[0] for d in catalog["datasets"]})
    meta = {
        "upload_type": "dataset",
        "title": f"Airmid Éireann open pharma data, release of {day}",
        "creators": [{"name": "Prasannan, Sreepriya", "affiliation": "Priya Life Science"}, {"name": "Priya Life Science"}],
        "description": (
            f"<p>{len(catalog['datasets'])} open datasets ({total:,} records) on medicines, clinical trials, approvals, "
            "shortages, safety, trade, spending and research for Ireland and Europe, collected from official publishers "
            "and released with their source licences, typed schemas (Table Schema v2), Frictionless Data Packages, "
            "Croissant metadata, dataset cards, a data dictionary, a quality report, checksums and DCAT-AP metadata, "
            "following the Airmid Data Standard ADS-1.</p>"
            "<p>Multiple licences, per file: each dataset keeps the licence of its source (see each datapackage.json "
            "and catalog.json); there is no single licence for the deposit. Not all are CC BY 4.0: for example NIH "
            "RePORTER is ODbL 1.0 (share-alike), and ClinicalTrials.gov, OECD and NTPF data are under their publishers' "
            "own terms. Conditions and disclaimers that publishers require to be passed on are listed in README.md, "
            "DATA_DICTIONARY.md and each dataset's README.md. Priya Life Science's own medicine cross-reference is "
            "CC BY 4.0. No personal names or contact details are included.</p><p>Sources: " + "; ".join(names) + ".</p>"
            "<p>Live, weekly-updated copy: https://priyalifescience.com/opendata/airmid/v1/ . "
            "Code (software DOI 10.5281/zenodo.23336432): https://github.com/priyalifescience/airmed</p>"),
        "license": "other-open",
        "notes": "Multiple licences, per file; see each datapackage.json. Each dataset's own source licence applies to "
                 "its records (listed in catalog.json); the medicine cross-reference (links/) is CC BY 4.0. Not medical advice.",
        "keywords": ["open data", "pharmaceuticals", "medicines", "clinical trials", "Ireland", "Europe",
                     "drug shortages", "regulatory approvals"],
        "related_identifiers": related_identifiers([
            {"identifier": "10.5281/zenodo.23336432", "relation": "isSupplementedBy", "scheme": "doi"},
            {"identifier": "https://priyalifescience.com/airmed", "relation": "isDocumentedBy", "scheme": "url"}]),
        "publication_date": day,
        "version": catalog.get("version") or day,
        "language": "eng",
    }
    subj = subjects(catalog, sources or {})
    if subj:
        meta["subjects"] = subj
    dates = collected_dates(catalog)
    if dates:
        meta["dates"] = dates
    return {"metadata": meta}


def build_archive(dist: Path, out: Path, sources: dict = None) -> tuple:
    """Write the zip and the deposit metadata; returns (zip path, metadata path, [(name, sha256)])."""
    dist, out = Path(dist), Path(out)
    out.mkdir(parents=True, exist_ok=True)
    catalog = json.loads((dist / "catalog.json").read_text(encoding="utf-8"))
    if sources is None:
        sources = json.loads(REGISTRY.read_text(encoding="utf-8")).get("sources", {}) if REGISTRY.exists() else {}
    day = catalog["release"][:10]
    zpath = out / f"airmid-eireann-data-{day}.zip"
    manifest = []
    frozen = {rel: (json.dumps(doc, ensure_ascii=False, indent=1) + "\n").encode("utf-8")
              for rel, doc in frozen_docs(dist, registry=sources).items()}

    def add(p: Path, rel: str):
        if rel in frozen:  # a Croissant file: the frozen copy, not the live file
            z.writestr(rel, frozen[rel])
            manifest.append((rel, hashlib.sha256(frozen[rel]).hexdigest()))
        elif p.exists():
            z.write(p, rel)
            manifest.append((rel, _sha(p)))

    with zipfile.ZipFile(zpath, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for d in catalog["datasets"]:
            for name in (n.format(key=d["key"]) for n in DATASET_FILES):
                add(dist / d["key"] / name, f"{d['key']}/{name}")
        for rel in DOCS:
            add(dist / rel, rel)
        z.writestr("SHA256SUMS.txt", "".join(f"{h}  {n}\n" for n, h in manifest))
    mpath = out / f"zenodo-data-metadata-{day}.json"
    mpath.write_text(json.dumps(deposit_metadata(catalog, sources), ensure_ascii=False, indent=1), encoding="utf-8")
    return zpath, mpath, manifest


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dist", default="dist/v1")
    ap.add_argument("--out", default="archives")
    a = ap.parse_args(argv)
    zpath, mpath, manifest = build_archive(Path(a.dist), Path(a.out))
    print(f"archive: {zpath} ({zpath.stat().st_size / 1e6:.1f} MB, {len(manifest)} files); metadata: {mpath}")


if __name__ == "__main__":
    main()
