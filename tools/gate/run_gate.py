"""Airmid release gate (ADS-1 section 10, checks G3 to G6 plus the link check and a re-check of the G2/G7/G8 reports).

Run it through tools/gate.sh, with the Python of the gate environment (frictionless, mlcroissant, pyshacl, pyld,
rdflib installed):

    tools/gate.sh <dist> <venv folder or python> <reports folder> [--jobs N] [--only G3,G4,...]
    <python> tools/gate/run_gate.py --dist <dist> --reports <reports folder> [--jobs N] [--only ...]

Checks (every one blocks: exit 0 only when all pass):

  G3     `frictionless validate` of the root datapackage.json: valid, 0 errors, one task per resource.
  G4     mlcroissant: the root croissant.json and every dataset's croissant.json load as a Dataset (the same call as
         `mlcroissant validate`), every dataset loads 5 records from its own file (fewer only when it has fewer rows),
         and every record set of the root file loads 2 records. The CSVs are read from the release folder (contentUrl
         mapped to the local file), never downloaded.
  G5     dcat.jsonld and dcat.ttl hold the same triples (rdflib, isomorphic), and dcat.ttl passes pySHACL against the
         vendored DCAT-AP 3.0.1 shapes (tools/gate/shacl/, SHA-256 checked against its README) group by group. Any
         top-level sh:Violation fails, in every group, except the known upstream defect on spdx:algorithm in the
         vocabulary group (SEMICeu/DCAT-AP issues 402 and 478, tools/gate/shacl/README.md point 2). sh:property links
         to shapes that the files do not define (5 in shacl_ranges.ttl, README point 1) are dropped before validating.
         Warnings and sh:Info never fail; they are counted in the report.
  G6     pyld expands every JSON-LD document (dcat.jsonld, the root and every dataset croissant.json, and every
         top-level .json with an @context, e.g. provenance.json) with no network access.
  links  Every release URL named in llms.txt, README.md, catalog.json (files, card, dictionary, croissant, schema) and
         dcat.jsonld (downloadURL, page) exists as a file in the release folder.
  reports  quality.json exists (tools/quality_audit.py ran) and records G2 and G7 as not refused and G8 with no
         blocking finding. G1, G2 and G7 refuse inside `python -m airmed release` and G8 stops the weekly run on the
         quality_audit exit code; this re-check makes sure a folder that skipped those steps cannot pass the gate.

Writes <reports>/gate_report.json (plus one detail file per check) and prints a short table. The reports folder must
be outside the release folder: it is never published. Exit codes: 0 pass, 1 a check failed, 2 the gate could not run
(bad arguments, missing release folder or validator).

The pass/fail logic is in plain functions (evaluate_frictionless, evaluate_g4, classify_shacl, check_links,
check_reports, shape_hashes_ok) that need no validator, so tests/test_gate.py checks them offline.
"""

import argparse
import concurrent.futures
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SHACL_DIR = HERE / "shacl"
GATE_VERSION = "1.0"
CHECKS = ("G3", "G4", "G5", "G6", "links", "reports")
VALIDATORS = ("frictionless", "mlcroissant", "pyshacl", "pyld", "rdflib")
# The versions the gate was built and checked with (also pinned in .github/workflows/ci.yml): others are reported
PINNED = {"frictionless": "5.21.0", "mlcroissant": "1.1.1", "pyshacl": "0.40.2", "pyld": "3.3.0", "rdflib": "7.6.0"}

G4_RECORDS = 5         # records loaded from each dataset's own croissant.json
G4_ROOT_RECORDS = 2    # records loaded per record set from the root croissant.json

SH = "http://www.w3.org/ns/shacl#"
SPDX = "http://spdx.org/rdf/terms#"
# G5 groups (tools/gate/shacl/README.md "How G5 uses them")
SHACL_GROUPS = {
    "core": ["html_shacl_shapes.ttl", "html_shacl_range.ttl"],
    "full": ["shacl_dcat-ap-SHACL.ttl", "shacl_ranges.ttl"],
    "vocab": ["html_shacl_mdr-vocabularies.shape.ttl"],
    "recommend": ["html_shacl_shapes_recommended.ttl"],
    "deprec": ["html_shacl_deprecateduris.ttl"],
}
KNOWN_DANGLING_LINKS = 5   # README point 1: sh:property links in shacl_ranges.ttl to shapes nobody defines


# ---------------------------------------------------------------------------------------------------------------------
# Pure logic (no validators needed)
# ---------------------------------------------------------------------------------------------------------------------

def release_base(catalog: dict) -> str:
    """The release URL prefix, e.g. https://priyalifescience.com/opendata/airmid/v1/ (from datapackage_url)."""
    url = catalog["datapackage_url"]
    if not url.endswith("datapackage.json"):
        raise ValueError(f"catalog datapackage_url does not end in datapackage.json: {url}")
    return url[: -len("datapackage.json")]


CELL_ERRORS = ("constraint-error", "type-error")


def _task_key(t: dict) -> str:
    """Dataset key of a frictionless task: the folder of its path (<key>/<key>.csv). The task name is the resource
    name, which uses hyphens (ch-specialities-list), so it is only the fallback."""
    place = str(t.get("place") or "").replace("\\", "/")
    if "/" in place:
        return place.split("/")[-2]
    return str(t.get("name") or "").replace("-", "_")


def _g2_accepts(key: str, field: str, count: int, g2: dict) -> bool:
    """True when G2 already reported at least `count` errors in this dataset's field and let the dataset through
    (result warn: below the 0.1% limit, or pattern misses, which ADS-1 section 7.2 reports only)."""
    s = (g2 or {}).get(key) or {}
    if s.get("result") not in ("pass", "warn"):
        return False
    e = (s.get("fields_with_errors") or {}).get(field) or {}
    return bool(field) and int(e.get("errors") or 0) >= count


def evaluate_frictionless(report: dict, resources: int, g2: dict = None) -> dict:
    """G3 result from `frictionless validate --json` output. Fails on valid false, any error (package or task), or a
    task count that differs from the number of resources in the root datapackage.json.

    Exception (ADS-1 section 7.2 and 10): cell errors (constraint-error, type-error) that G2 already reported for the
    same dataset and field, in no more cells than G2 counted, are listed under `accepted` and do not fail G3. G2 lets a
    dataset through with type errors in at most 0.1% of its rows and reports pattern misses only; without this, any such
    reported cell would also fail G3. Every other error still fails. `g2` is g2.json's "datasets" map."""
    problems, accepted = [], []
    if not isinstance(report, dict):
        return {"result": "fail", "problems": ["no JSON report from frictionless"]}
    stats = report.get("stats") or {}
    tasks = report.get("tasks") or []
    for e in report.get("errors") or []:
        problems.append(f"package: {e.get('type', '?')}: {str(e.get('note') or e.get('message') or '')[:200]}")
    for t in tasks:
        errs = t.get("errors") or []
        if t.get("valid") is True and not errs:
            continue
        key = _task_key(t)
        by_field, other = {}, []
        for e in errs:
            if e.get("type") in CELL_ERRORS and e.get("fieldName"):
                by_field.setdefault(e["fieldName"], []).append(e)
            else:
                other.append(e)
        for field, fe in sorted(by_field.items()):
            if _g2_accepts(key, field, len(fe), g2):
                accepted.append(f"{key}.{field}: {len(fe)} cell(s) already reported in g2.json, e.g. "
                                f"{str(fe[0].get('message') or fe[0].get('note') or '')[:200]}")
            else:
                other.extend(fe)
        if other or (not errs and t.get("valid") is not True):
            first = other[0] if other else {}
            problems.append(f"{t.get('place') or t.get('name')}: {len(other)} error(s), e.g. {first.get('type', '?')}: "
                            f"{str(first.get('message') or first.get('note') or '')[:200]}")
    if report.get("valid") is not True and not accepted and not problems:
        problems.append("frictionless: valid is not true")
    if len(tasks) != resources:
        problems.append(f"frictionless checked {len(tasks)} resources, the root datapackage.json has {resources}")
    return {"result": "fail" if problems else "pass", "tasks": len(tasks), "resources": resources,
            "errors": stats.get("errors"), "warnings": stats.get("warnings"), "seconds_validator": stats.get("seconds"),
            "accepted": accepted, "problems": problems}


def croissant_mapping(doc: dict, dist: Path, base: str) -> dict:
    """{FileObject id: local path} for every cr:FileObject whose contentUrl is in this release, so mlcroissant reads
    the release folder and never downloads. mlcroissant keys the mapping by the FileObject's @id (name if none)."""
    mapping = {}
    for d in doc.get("distribution") or []:
        url = d.get("contentUrl") or ""
        if url.startswith(base):
            mapping[d.get("@id") or d.get("name")] = str(Path(dist) / url[len(base):])
    return mapping


def evaluate_g4(results: list) -> dict:
    """G4 result from the worker results: each {"file", "error", "warnings", "loads": {rs: n}, "want": {rs: n}}.
    Fails on any file that does not load as a Dataset, any record set that raises, or fewer records than wanted.
    mlcroissant warnings are counted, not failed (`mlcroissant validate` exits 0 with warnings)."""
    problems, warnings, loads = [], 0, 0
    for r in results:
        warnings += r.get("warnings") or 0
        if r.get("error"):
            problems.append(f"{r['file']}: {r['error'][:300]}")
        for rs, want in (r.get("want") or {}).items():
            got = (r.get("loads") or {}).get(rs)
            if isinstance(got, str):
                problems.append(f"{r['file']} record set {rs}: {got[:300]}")
            elif got is None or got < want:
                problems.append(f"{r['file']} record set {rs}: loaded {got or 0} records, expected {want}")
            else:
                loads += 1
    files = len(results)
    return {"result": "fail" if problems else "pass", "files": files, "record_set_loads": loads,
            "warnings": warnings, "problems": problems}


def is_known_spdx_defect(r: dict) -> bool:
    """README point 2: the vocabulary shapes want the checksum algorithm IRI under https://spdx.org/rdf/terms, while
    DCAT-AP 3.0.1 itself uses the SPDX 2 IRI http://spdx.org/rdf/terms#checksumAlgorithm_<alg>. Only that result:
    vocabulary group, Violation, path spdx:algorithm, value an SPDX 2 checksumAlgorithm_ IRI."""
    return (r.get("group") == "vocab" and r.get("severity") == "Violation"
            and r.get("path") == SPDX + "algorithm"
            and str(r.get("value") or "").startswith(SPDX + "checksumAlgorithm_"))


def classify_shacl(results: list, isomorphic: bool = True, dropped: dict = None) -> dict:
    """G5 result from top-level SHACL results ({"group", "severity", "path", "value", "focus", "component",
    "message"}). Every Violation blocks except is_known_spdx_defect; Warning and Info are counted only. The JSON-LD
    and Turtle copies must hold the same triples, and only the documented dangling links may be dropped."""
    problems, ignored, counts = [], 0, {}
    for r in results:
        g = counts.setdefault(r["group"], {})
        g[r["severity"]] = g.get(r["severity"], 0) + 1
        if r["severity"] != "Violation":
            continue
        if is_known_spdx_defect(r):
            ignored += 1
            continue
        problems.append(f"{r['group']}: Violation on {r.get('path') or '-'} ({r.get('component') or '?'}) at "
                        f"{r.get('focus') or '?'}: {str(r.get('message') or '')[:200]}")
    if not isomorphic:
        problems.insert(0, "dcat.jsonld and dcat.ttl do not hold the same triples")
    total_dropped = sum((dropped or {}).values())
    if dropped is not None and total_dropped != KNOWN_DANGLING_LINKS:
        problems.append(f"{total_dropped} dangling sh:property links dropped, the README documents "
                        f"{KNOWN_DANGLING_LINKS}: the shapes changed")
    return {"result": "fail" if problems else "pass", "by_group": counts, "ignored_spdx_algorithm": ignored,
            "dropped_links": dropped or {}, "isomorphic": isomorphic, "problems": problems[:200],
            "blocking": len(problems)}


def shape_hashes(readme_text: str) -> dict:
    """{local file: sha256} from the table in tools/gate/shacl/README.md."""
    return dict(re.findall(r"^\|\s*`([^`]+\.ttl)`\s*\|.*\|\s*`([0-9a-f]{64})`\s*\|\s*$", readme_text, flags=re.M))


def shape_hashes_ok(shacl_dir: Path) -> list:
    """Problems (empty when fine): every shape file G5 loads must be in the README table with the same SHA-256."""
    shacl_dir = Path(shacl_dir)
    table = shape_hashes((shacl_dir / "README.md").read_text(encoding="utf-8"))
    problems = []
    for files in SHACL_GROUPS.values():
        for f in files:
            p = shacl_dir / f
            if f not in table:
                problems.append(f"{f}: not in the README hash table")
            elif not p.is_file():
                problems.append(f"{f}: missing")
            elif hashlib.sha256(p.read_bytes()).hexdigest() != table[f]:
                problems.append(f"{f}: SHA-256 differs from the README table (the vendored shapes were changed)")
    return problems


def jsonld_documents(dist: Path) -> list:
    """The documents G6 expands: dcat.jsonld, croissant.json, every <key>/croissant.json and every top-level .json
    with a top-level @context (provenance.json)."""
    dist = Path(dist)
    docs = [dist / "dcat.jsonld", dist / "croissant.json"] + sorted(dist.glob("*/croissant.json"))
    for p in sorted(dist.glob("*.json")):
        if p in docs:
            continue
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(doc, dict) and "@context" in doc:
            docs.append(p)
    return docs


def link_urls(dist: Path) -> tuple:
    """(base, set of release URLs) named in llms.txt, README.md (also the `- `file`:` list), catalog.json and
    dcat.jsonld (downloadURL and page)."""
    dist = Path(dist)
    cat = json.loads((dist / "catalog.json").read_text(encoding="utf-8"))
    base = release_base(cat)
    urls = set()
    for name in ("llms.txt", "README.md"):
        text = (dist / name).read_text(encoding="utf-8")
        for u in re.findall(re.escape(base) + r"[^\s)\]>`\"']+", text):
            if "<" not in u:
                urls.add(u.rstrip(".,;"))
    readme = (dist / "README.md").read_text(encoding="utf-8")
    for m in re.findall(r"^- `([^`<]+)`:", readme, flags=re.M):
        urls.add(base + m)
    for d in cat["datasets"]:
        for k in ("card_url", "dictionary_url", "croissant_url", "schema_url"):
            if d.get(k):
                urls.add(d[k])
        for f in d.get("files") or []:
            urls.add(f["url"])
    dcat = json.loads((dist / "dcat.jsonld").read_text(encoding="utf-8"))
    for node in dcat.get("@graph", []):
        for key in ("dcat:downloadURL", "foaf:page"):
            v = node.get(key)
            for x in (v if isinstance(v, list) else [v]):
                if isinstance(x, dict) and str(x.get("@id", "")).startswith(base):
                    urls.add(x["@id"])
    return base, urls


def check_links(dist: Path) -> dict:
    """links result: every release URL named in the docs and catalogues is a file in the release folder."""
    dist = Path(dist)
    try:
        base, urls = link_urls(dist)
    except (OSError, ValueError, KeyError) as e:
        return {"result": "fail", "checked": 0, "missing": [], "problems": [f"cannot read the release files: {e}"]}
    missing = sorted(u for u in urls if u.startswith(base) and not u.endswith("/")
                     and not (dist / u[len(base):]).is_file())
    return {"result": "fail" if missing else "pass", "checked": len(urls), "missing": missing[:200],
            "problems": [f"missing: {u}" for u in missing[:50]]}


def check_reports(dist: Path) -> dict:
    """reports result: quality.json exists and records G2 and G7 not refused and G8 with no blocking finding."""
    p = Path(dist) / "quality.json"
    if not p.is_file():
        return {"result": "fail", "problems": ["quality.json missing: tools/quality_audit.py (gate G8) has not run"]}
    try:
        q = json.loads(p.read_text(encoding="utf-8"))
    except ValueError as e:
        return {"result": "fail", "problems": [f"quality.json does not parse: {e}"]}
    gates = (q.get("summary") or {}).get("gates") or {}
    g8 = q.get("g8") or {}
    problems = []
    for g in ("G2", "G7", "G8"):
        if g not in gates:
            problems.append(f"quality.json has no {g} result")
        elif gates[g] == "refused":
            problems.append(f"{g} refused")
    if g8.get("blocking"):
        problems.append(f"G8 blocking: " + "; ".join(str(b) for b in g8["blocking"][:10]))
    if g8.get("result") == "refused":
        problems.append("G8 refused")
    return {"result": "fail" if problems else "pass", "gates": gates, "g8_warnings": len(g8.get("warnings") or []),
            "problems": problems}


def overall(results: dict) -> str:
    return "pass" if results and all(r.get("result") == "pass" for r in results.values()) else "fail"


def summary_line(name: str, r: dict) -> str:
    """One short detail per check for the table."""
    if name == "G3":
        return f"{r.get('tasks', 0)}/{r.get('resources', 0)} resources, {r.get('errors')} errors"
    if name == "G4":
        ex = f", {len(r['excluded'])} excluded" if r.get("excluded") else ""
        return (f"{r.get('files', 0)} files, {r.get('record_set_loads', 0)} record-set loads, "
                f"{r.get('warnings', 0)} warnings{ex}")
    if name == "G5":
        v = sum(g.get("Violation", 0) for g in r.get("by_group", {}).values())
        w = sum(g.get("Warning", 0) for g in r.get("by_group", {}).values())
        return (f"{r.get('blocking', 0)} blocking, {v} violations ({r.get('ignored_spdx_algorithm', 0)} known "
                f"spdx:algorithm), {w} warnings")
    if name == "G6":
        return f"{r.get('expanded', 0)}/{r.get('documents', 0)} documents expanded"
    if name == "links":
        return f"{r.get('checked', 0)} URLs, {len(r.get('missing', []))} missing"
    if name == "reports":
        return " ".join(f"{k} {v}" for k, v in sorted((r.get("gates") or {}).items())) or "-"
    return ""


def table(results: dict) -> str:
    lines = [f"{'check':8s} {'result':6s} {'seconds':>8s}  detail", "-" * 78]
    for name, r in results.items():
        lines.append(f"{name:8s} {r.get('result', '?'):6s} {r.get('seconds', 0):8.1f}  {summary_line(name, r)}")
        for p in (r.get("problems") or [])[:5]:
            lines.append(f"{'':24s}! {p[:150]}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------------------------------------------------
# Running the validators
# ---------------------------------------------------------------------------------------------------------------------

def run_g3(dist: Path, reports: Path) -> dict:
    root = json.loads((dist / "datapackage.json").read_text(encoding="utf-8"))
    resources = len(root.get("resources") or [])
    cmd = [sys.executable, "-m", "frictionless", "validate", str(dist / "datapackage.json"), "--json"]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=3600)
    (reports / "g3_frictionless.json").write_text(p.stdout, encoding="utf-8")
    try:
        report = json.loads(p.stdout[p.stdout.index("{"):])
    except ValueError:
        return {"result": "fail", "problems": [f"frictionless gave no JSON (exit {p.returncode}): "
                                               f"{(p.stderr or p.stdout)[-400:]}"]}
    g2_path = dist / "g2.json"
    g2 = json.loads(g2_path.read_text(encoding="utf-8")).get("datasets") if g2_path.exists() else None
    r = evaluate_frictionless(report, resources, g2)
    r["exit"] = p.returncode
    # frictionless exits 1 whenever the package is not valid; that is judged above (accepted G2 cells may remain)
    if p.returncode not in (0, 1) and r["result"] == "pass":
        r["result"] = "fail"
        r["problems"].append(f"frictionless exit {p.returncode}")
    return r


def _quiet_logging():
    import logging
    import warnings
    warnings.filterwarnings("ignore")   # pandas DtypeWarning on mixed columns: mlcroissant reads CSVs untyped first
    logging.disable(logging.WARNING)
    try:
        from absl import logging as absl_logging
        absl_logging.set_verbosity(absl_logging.ERROR)
    except ImportError:
        pass


def describe_error(e: BaseException) -> str:
    """The exception and its innermost cause: mlcroissant wraps load failures in a GenerationError that names only
    the operation, e.g. "Read(x.csv)", while the cause says what went wrong."""
    text = f"{type(e).__name__}: {e}"
    root, seen = e, set()
    while (root.__cause__ or root.__context__) is not None and id(root) not in seen:
        seen.add(id(root))
        root = root.__cause__ or root.__context__
    if root is not e:
        text += f" [cause: {type(root).__name__}: {root}]"
    return text


def g4_worker(task: dict) -> dict:
    """Load one croissant.json as an mlcroissant Dataset (validation) and pull records from the given record sets."""
    _quiet_logging()
    import mlcroissant as mlc
    out = {"file": task["file"], "error": "", "warnings": 0, "loads": {}, "want": task["want"]}
    try:
        ds = mlc.Dataset(jsonld=task["file"], mapping=task["mapping"])
    except Exception as e:  # noqa: BLE001  (mlc.ValidationError and anything else: the file does not validate)
        out["error"] = describe_error(e)
        return out
    try:
        out["warnings"] = len(ds.metadata.ctx.issues.warnings)
    except AttributeError:
        pass
    for rs, want in task["want"].items():
        got = 0
        try:
            for _ in ds.records(rs):
                got += 1
                if got >= task["n"]:
                    break
            out["loads"][rs] = got
        except Exception as e:  # noqa: BLE001
            out["loads"][rs] = describe_error(e)
    return out


def g4_tasks(dist: Path, exclude: frozenset = frozenset()) -> list:
    cat = json.loads((dist / "catalog.json").read_text(encoding="utf-8"))
    base = release_base(cat)
    records = {d["key"]: int(d.get("records") or 0) for d in cat["datasets"]}
    tasks = []
    root = json.loads((dist / "croissant.json").read_text(encoding="utf-8"))
    root_map = croissant_mapping(root, dist, base)
    root_sets = [rs["@id"] for rs in root.get("recordSet") or [] if rs["@id"] not in exclude]
    missing = [v for v in root_map.values() if not Path(v).is_file()]
    if missing:
        raise FileNotFoundError(f"croissant.json names {len(missing)} files not in the release, e.g. {missing[0]}")
    # the root file: one task validates it, the record sets are spread over several tasks (each loads the file again)
    tasks.append({"file": str(dist / "croissant.json"), "mapping": root_map, "want": {}, "n": G4_ROOT_RECORDS})
    chunk = 12
    for i in range(0, len(root_sets), chunk):
        part = root_sets[i:i + chunk]
        tasks.append({"file": str(dist / "croissant.json"), "mapping": root_map, "n": G4_ROOT_RECORDS,
                      "want": {rs: min(G4_ROOT_RECORDS, records.get(rs, 1)) for rs in part}})
    for key in records:
        if key in exclude:
            continue
        f = dist / key / "croissant.json"
        if not f.is_file():
            tasks.append({"file": str(f), "mapping": {}, "want": {}, "n": 0, "missing": True})
            continue
        doc = json.loads(f.read_text(encoding="utf-8"))
        tasks.append({"file": str(f), "mapping": croissant_mapping(doc, dist, base), "n": G4_RECORDS,
                      "want": {key: min(G4_RECORDS, records[key])}})
    return tasks


def run_g4(dist: Path, reports: Path, jobs: int, exclude: frozenset = frozenset()) -> dict:
    try:
        tasks = g4_tasks(dist, exclude)
    except (OSError, ValueError, KeyError) as e:
        return {"result": "fail", "problems": [f"cannot prepare G4: {e}"]}
    results = [{"file": t["file"], "error": "croissant.json missing", "want": {}} for t in tasks if t.get("missing")]
    todo = [t for t in tasks if not t.get("missing")]
    with concurrent.futures.ProcessPoolExecutor(max_workers=jobs) as ex:
        results += list(ex.map(g4_worker, todo))
    (reports / "g4_mlcroissant.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
    # one entry per file in the table count: the root file appears in several tasks
    r = evaluate_g4(results)
    r["files"] = len({x["file"] for x in results})
    r["excluded"] = sorted(exclude)
    return r


def _shacl_results(rdflib, rg, data, group: str) -> list:
    """Top-level results of one pySHACL report graph as plain dicts (sh:detail results only explain others)."""
    shn = rdflib.Namespace(SH)
    nested = set(rg.objects(None, shn.detail))
    out = []
    for r in rg.subjects(rdflib.RDF.type, shn.ValidationResult):
        if r in nested:
            continue
        path = rg.value(r, shn.resultPath)
        focus = rg.value(r, shn.focusNode)
        out.append({"group": group,
                    "severity": str(rg.value(r, shn.resultSeverity)).rsplit("#", 1)[-1],
                    "path": str(path) if path is not None else "",
                    "value": str(rg.value(r, shn.value) or ""),
                    "focus": str(focus or ""),
                    "focus_types": sorted(str(t) for t in data.objects(focus, rdflib.RDF.type)),
                    "component": str(rg.value(r, shn.sourceConstraintComponent) or "").rsplit("#", 1)[-1],
                    "message": str(rg.value(r, shn.resultMessage) or "")})
    return out


def run_g5(dist: Path, reports: Path) -> dict:
    problems = shape_hashes_ok(SHACL_DIR)
    if problems:
        return {"result": "fail", "problems": problems}
    import rdflib
    from pyshacl import validate
    from rdflib.compare import to_isomorphic
    g_ld = rdflib.Graph().parse(dist / "dcat.jsonld", format="json-ld")
    g_ttl = rdflib.Graph().parse(dist / "dcat.ttl", format="turtle")
    iso = to_isomorphic(g_ld) == to_isomorphic(g_ttl)
    shn = rdflib.Namespace(SH)
    results, dropped = [], {}
    for name, files in SHACL_GROUPS.items():
        sg = rdflib.Graph()
        for f in files:
            sg.parse(SHACL_DIR / f, format="turtle")
        n = 0
        for s, o in list(sg.subject_objects(shn.property)):
            if (o, shn.path, None) not in sg:
                sg.remove((s, shn.property, o))
                n += 1
        dropped[name] = n
        _, rg, _ = validate(g_ttl, shacl_graph=sg, inference="none", abort_on_first=False, allow_warnings=True,
                            meta_shacl=False, advanced=True)
        results += _shacl_results(rdflib, rg, g_ttl, name)
    r = classify_shacl(results, isomorphic=iso, dropped=dropped)
    r["triples"] = {"jsonld": len(g_ld), "ttl": len(g_ttl)}
    (reports / "g5_shacl.json").write_text(json.dumps({"summary": r, "results": results}, indent=1),
                                           encoding="utf-8")
    return r


def run_g6(dist: Path, reports: Path) -> dict:
    from pyld import jsonld

    def no_network(url, options=None):
        raise RuntimeError(f"remote context {url} not allowed")

    docs = jsonld_documents(dist)
    problems = []
    for p in docs:
        try:
            out = jsonld.expand(json.loads(p.read_text(encoding="utf-8")), {"documentLoader": no_network})
            if not out:
                raise RuntimeError("expanded to nothing")
        except Exception as e:  # noqa: BLE001
            problems.append(f"{p.relative_to(dist)}: {type(e).__name__}: {str(e)[:200]}")
    return {"result": "fail" if problems else "pass", "documents": len(docs), "expanded": len(docs) - len(problems),
            "problems": problems}


def validator_versions() -> dict:
    from importlib import metadata
    out = {}
    for name in VALIDATORS:
        try:
            out[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            out[name] = None
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Airmid release gate (ADS-1 section 10: G3-G6, links, G2/G7/G8 reports)")
    ap.add_argument("--dist", required=True, help="release folder (with catalog.json)")
    ap.add_argument("--reports", required=True, help="folder for gate_report.json (outside the release folder)")
    ap.add_argument("--jobs", type=int, default=min(8, os.cpu_count() or 2), help="parallel mlcroissant workers")
    ap.add_argument("--only", help="comma-separated subset of " + ",".join(CHECKS))
    ap.add_argument("--g4-exclude", default="",
                    help="comma-separated dataset keys G4 does not load (CI fixture release only; listed in the "
                         "report). Never use it on a release that will be published.")
    a = ap.parse_args(argv)
    dist, reports = Path(a.dist).resolve(), Path(a.reports).resolve()
    if not (dist / "catalog.json").is_file():
        print(f"gate: {dist} is not a release folder (no catalog.json)", file=sys.stderr)
        return 2
    if reports == dist or dist in reports.parents:
        print(f"gate: the reports folder {reports} is inside the release folder; it must stay unpublished",
              file=sys.stderr)
        return 2
    only = [c.strip() for c in a.only.split(",")] if a.only else list(CHECKS)
    unknown = [c for c in only if c not in CHECKS]
    if unknown:
        print(f"gate: unknown check(s) {unknown}; choose from {', '.join(CHECKS)}", file=sys.stderr)
        return 2
    g4_exclude = frozenset(k.strip() for k in a.g4_exclude.split(",") if k.strip())
    versions = validator_versions()
    need = {"G3": ["frictionless"], "G4": ["mlcroissant"], "G5": ["pyshacl", "rdflib"], "G6": ["pyld"]}
    absent = sorted({v for c in only for v in need.get(c, []) if not versions.get(v)})
    if absent:
        print(f"gate: {sys.executable} lacks {', '.join(absent)}: pass the gate environment's Python", file=sys.stderr)
        return 2
    reports.mkdir(parents=True, exist_ok=True)
    started = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()
    runners = {"G3": lambda: run_g3(dist, reports), "G4": lambda: run_g4(dist, reports, max(1, a.jobs), g4_exclude),
               "G5": lambda: run_g5(dist, reports), "G6": lambda: run_g6(dist, reports),
               "links": lambda: check_links(dist), "reports": lambda: check_reports(dist)}
    results = {}
    for name in CHECKS:
        if name not in only:
            continue
        t0 = time.monotonic()
        try:
            r = runners[name]()
        except Exception as e:  # noqa: BLE001  (a crash in a check is a failed check, never a pass)
            r = {"result": "fail", "problems": [f"{type(e).__name__}: {str(e)[:400]}"]}
        r["seconds"] = round(time.monotonic() - t0, 1)
        results[name] = r
        print(f"gate: {name} {r['result']} ({r['seconds']} s)", flush=True)
    result = overall(results)
    cat = json.loads((dist / "catalog.json").read_text(encoding="utf-8"))
    report = {"gate": "airmid-release-gate", "gate_version": GATE_VERSION, "standard": "ADS-1 section 10",
              "dist": str(dist), "release": cat.get("release"), "version": cat.get("version"),
              "datasets": len(cat.get("datasets") or []), "started": started,
              "finished": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
              "python": sys.version.split()[0], "validators": versions,
              "validators_not_pinned": {k: v for k, v in versions.items() if PINNED.get(k) and v != PINNED[k]},
              "g4_excluded": sorted(g4_exclude), "checks_run": list(results), "checks_skipped": [c for c in CHECKS if c not in results],
              "result": result, "checks": results}
    (reports / "gate_report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n",
                                              encoding="utf-8")
    print()
    print(table(results))
    print(f"\nGATE {result.upper()}: {report['version']} ({report['datasets']} datasets); report "
          f"{reports / 'gate_report.json'}")
    return 0 if result == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
