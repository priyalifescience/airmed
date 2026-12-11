"""provenance.json for a release (ADS-1 section 2.1): where each dataset came from, when, by which code, and what was
changed on the way. Plain JSON that people can read, with W3C PROV-O terms (prov:wasDerivedFrom, prov:wasGeneratedBy,
prov:generatedAtTime, prov:startedAtTime, prov:endedAtTime) where they fit.

    python tools/provenance.py --dist dist/v1      (writes provenance.json of an existing release folder)

release.py calls write() for every release. The facts come from:
  - the release folder: catalog.json (publisher, endpoint, attribution, retrieved time, record and duplicate counts)
    and each dataset's datapackage.json (the source file date in sources[].version, privacy-guard counts) and
    schema.json (whether the release added airmid_row_id);
  - the registry (sources/registry.json): what is never collected (fields_never) and the licence id; the changes
    Airmid made are the sentences of the attribution that state them ("Changed by Airmid Éireann: ...",
    "Modifications by ...", "Filtered to ... by Airmid Éireann.", "Repeated rows ... were summed":
    modifications_stated), next to the full attribution;
  - the code: the collector module of each dataset, the SHA-256 of its file and of the shared modules, and the git
    commit when the code runs from a git checkout, or from a REVISION file a deployed copy carries (null otherwise;
    the file hashes still identify the code).
The code facts describe the code that built the release; the weekly run collects and releases from the same folder.
The collectors do not keep HTTP status codes, so none are reported. Standard library only.
"""

import argparse
import datetime as dt
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from airmed import __version__  # noqa: E402
from airmed.collectors import ALL  # noqa: E402
from airmed.registry import load_registry  # noqa: E402
from airmed.schema import ROW_ID  # noqa: E402

STANDARD = "ADS-1"
PROV = "http://www.w3.org/ns/prov#"
# Shared code every dataset passes through (collection, privacy guard, writing, release).
SHARED_CODE = ("airmed/http.py", "airmed/privacy.py", "airmed/util.py", "airmed/output.py", "airmed/schema.py",
               "airmed/release.py")
# A deployed copy that is not a git checkout can carry the commit it was copied from in this file (one line, the
# 40-character commit id), written by the step that copies the code.
REVISION_FILE = "REVISION"
_SHA1_RE = re.compile(r"[0-9a-f]{40}")
# Sentences of an attribution that state the changes Airmid made (the registry writes them there where a source's
# terms ask for modifications to be stated): "Changed by Airmid Éireann: ...", "Modifications by Airmid Éireann: ...",
# "Data modified by ...", "Compiled into long format by ...".
# Most of them name Airmid as the one who made the change ("Filtered to health projects ... by Airmid Éireann.",
# "Reformatted by Airmid Éireann (...)", "Summed by BNF chemical substance ... by Airmid Éireann."); a few use the
# passive voice only ("Repeated rows in the source files were summed; nothing else was changed.").
_CHANGE_RE = re.compile(r"\b(?:changed by|changes by|modifications? by|modified by|compiled into|compiled by|"
                        r"reshaped|adapted by|by Airmid|(?:was|were) (?:summed|removed|merged|dropped|combined|"
                        r"converted|withheld|filtered|joined|split|changed))\b", re.I)
_SENTENCE_RE = re.compile(r"(?<=[.!?])(?<!U\.S\.)\s+(?=[A-Z\"(©])")  # "the U.S. Food and ..." is one sentence


def _read_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _sha256(path: Path) -> "str | None":
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def _revision_file(root: Path) -> "str | None":
    try:
        first = (Path(root) / REVISION_FILE).read_text(encoding="utf-8").strip().split()[0].lower()
    except (OSError, IndexError):
        return None
    return first if _SHA1_RE.fullmatch(first) else None


def git_state(root: Path = ROOT) -> dict:
    """{"commit", "dirty", "from"} of the code: from the git checkout it runs from ("git"; dirty = tracked files
    changed since the commit), else from a REVISION file at the root of a deployed copy ("REVISION file"; dirty
    unknown), else all None (the file hashes in code_sha256 still identify the code)."""
    def git(*args):
        r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=20)
        return r.stdout.strip() if r.returncode == 0 else None
    try:
        top = git("rev-parse", "--show-toplevel")
        if top and Path(top).resolve() == Path(root).resolve():  # a checkout of this folder itself
            status = git("status", "--porcelain", "--untracked-files=no")
            return {"commit": git("rev-parse", "HEAD"), "dirty": None if status is None else bool(status),
                    "from": "git"}
    except (OSError, subprocess.SubprocessError):
        pass
    rev = _revision_file(root)
    if rev:
        return {"commit": rev, "dirty": None, "from": f"{REVISION_FILE} file"}
    return {"commit": None, "dirty": None, "from": None}


def modification_notes(attribution: str) -> list:
    """The sentences of an attribution that state Airmid's changes to the data ([] when it states none)."""
    return [s.strip() for s in _SENTENCE_RE.split(attribution or "") if _CHANGE_RE.search(s)]


def _relative(path) -> str:
    p = Path(path).resolve()
    try:
        return p.relative_to(ROOT).as_posix()
    except ValueError:
        return p.as_posix()


def collector(key: str) -> dict:
    """The collector of a dataset: module name, file (relative to the repository) and the SHA-256 of that file."""
    mod = ALL.get(key)
    if mod is None:
        return {"module": None, "file": None, "sha256": None}
    return {"module": mod.__name__, "file": _relative(mod.__file__), "sha256": _sha256(mod.__file__)}


def dataset_record(dist: Path, entry: dict, source: dict) -> dict:
    """The provenance of one released dataset."""
    key = entry["key"]
    folder = Path(dist) / key
    pkg = _read_json(folder / "datapackage.json", {}) or {}
    schema = _read_json(folder / "schema.json", {}) or {}
    block = pkg.get("airmed") or {}
    source_updated = next((s.get("version") for s in pkg.get("sources", []) if s.get("version")), None)
    code = collector(key)
    attribution = entry.get("attribution", "")
    steps = [{"step": "collection", "by": code["module"],
              "attribution": attribution,
              "modifications_stated": modification_notes(attribution),
              "not_collected": list(source.get("fields_never") or [])},
             {"step": "privacy guard", "values_blanked": int(block.get("values_blanked_by_privacy_guard") or 0),
              "by_field": dict(block.get("blanked_by_field") or {})}]
    dropped = int(entry.get("exact_duplicates_dropped") or block.get("exact_duplicates_dropped") or 0)
    steps.append({"step": "release", "exact_duplicate_rows_dropped": dropped})
    if any(f.get("name") == ROW_ID for f in schema.get("fields", [])):
        steps.append({"step": "release", "column_added": ROW_ID,
                      "how": "first 16 hex characters of the SHA-256 of the canonical row (ADS-1 section 4.3)"})
    names = [f.get("name", "") for f in schema.get("fields", [])]
    for name in names:
        if name.endswith("_org_group") and name[:-len("_org_group")] in names:
            steps.append({"step": "release", "column_added": name,
                          "how": "organisation group of " + name[:-len("_org_group")] + ": exact match of the "
                                 "normalised name with an identifier-derived alias of the org_groups dataset "
                                 "(ADS-1 section 6); empty when unknown or withheld"})
    return {
        "title": entry.get("title", ""),
        "records": entry.get("records"),
        "prov:generatedAtTime": entry.get("retrieved", ""),
        "prov:wasDerivedFrom": {"publisher": entry.get("publisher", ""), "endpoint": entry.get("source_endpoint", ""),
                                "source_updated": source_updated,
                                "licence_id": entry.get("licence_id") or source.get("licence_id", "")},
        "prov:wasGeneratedBy": code,
        "transformations": steps,
    }


def build(dist, started: str = None, ended: str = None, registry: dict = None) -> dict:
    """provenance.json for a release folder (catalog.json and the dataset folders must be written already).
    started/ended = the release run's start and end (ISO 8601); ended defaults to now when started is given."""
    dist = Path(dist)
    catalog = _read_json(dist / "catalog.json")
    if not isinstance(catalog, dict):
        raise FileNotFoundError(f"{dist / 'catalog.json'} is missing or unreadable")
    registry = load_registry() if registry is None else registry
    release = catalog.get("release", "")
    if started and not ended:
        ended = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()
    git = git_state()
    activity = {"activity": "airmed release (python -m airmed release)", "software": f"airmed {__version__}",
                "git_commit": git["commit"], "git_dirty": git["dirty"], "git_commit_from": git["from"],
                "code_sha256": {p: _sha256(ROOT / p) for p in SHARED_CODE}}
    if started:
        activity["prov:startedAtTime"] = started
    if ended:
        activity["prov:endedAtTime"] = ended
    datasets = {}
    for entry in catalog.get("datasets", []):
        datasets[entry["key"]] = dataset_record(dist, entry, registry.get(entry["key"]) or {})
    times = sorted(d["prov:generatedAtTime"] for d in datasets.values() if d["prov:generatedAtTime"])
    return {
        "@context": {"prov": PROV},
        "standard": STANDARD,
        "_about": ("Provenance of this Airmid Éireann release. Per dataset: the source (publisher, endpoint, the "
                   "source file's own date where the data carries one), when it was collected "
                   "(prov:generatedAtTime), the collector code (module and SHA-256 of its file), and the changes "
                   "made on the way: the attribution as published with the data (where a source's terms ask for "
                   "changes to be stated, it states them), what is never collected, values blanked by the privacy "
                   "guard, and the release steps (exact duplicate rows dropped, airmid_row_id added). The code "
                   "facts describe the code that built the release."),
        "release": release,
        "version": catalog.get("version", ""),
        "run_id": f"airmid-release-{release}" if release else None,
        "prov:generatedAtTime": release,
        "prov:wasGeneratedBy": activity,
        "collection": {"datasets": len(datasets), "earliest_retrieved": times[0] if times else None,
                       "latest_retrieved": times[-1] if times else None},
        "datasets": datasets,
    }


def write(dist, started: str = None, ended: str = None, registry: dict = None) -> dict:
    """Write <dist>/provenance.json (UTF-8, indent 1) and return it."""
    doc = build(dist, started, ended, registry)
    (Path(dist) / "provenance.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n",
                                                encoding="utf-8")
    return doc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dist", required=True, help="release folder (e.g. dist/v1)")
    a = ap.parse_args(argv)
    try:
        doc = write(a.dist)
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"ok    provenance: {len(doc['datasets'])} datasets -> {Path(a.dist) / 'provenance.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
