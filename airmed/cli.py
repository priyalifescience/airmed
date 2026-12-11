"""Command line: python -m airmed list | run <source|all> [--out DIR] | check | freshness [--out DIR]"""

import argparse
import sys
from pathlib import Path

from .collectors import ALL
from .output import write_dataset
from .privacy import check_fields, clean_record
from .registry import SourceNotApproved, approved_source, held_sources, licence_refs, load_registry


def run_one(key: str, out_dir: Path) -> dict:
    src = approved_source(key)  # refuses blocked or unknown sources
    mod = ALL[key]
    if list(mod.FIELDS) != list(src["fields_kept"]):
        raise SourceNotApproved(f"{key}: collector fields differ from the registry's fields_kept")
    check_fields(mod.FIELDS)
    stats = {}
    records = [clean_record(r, stats) for r in mod.parse(mod.fetch_raw())]
    return write_dataset(key, src, mod.FIELDS, records, out_dir, stats)


def check(registry_path: Path = None, schema_dir: Path = None, collectors: dict = None) -> int:
    """Offline consistency check (ADS-1 gate G1): every collector has an approved registry entry with matching
    fields, a schema file sources/schemas/<key>.json that agrees with its FIELDS (names and order, allowed types,
    patterns that compile, primary key fields that exist) and a licence_id that is an allowed SPDX id or a
    LicenseRef-airmid-* id listed in the registry "licence_refs" block. Every problem gets its own FAIL line.

    A collector whose source is on hold (status "pending") is reported as held, not as a failure, as long as its
    registry entry still matches its fields; its schema file is checked when there is one, but it needs none until
    it is approved. A schema file with no collector is a failure (it would never be used). The arguments are for
    tests."""
    from .schema import licence_id_problem, schema_exists, schema_keys, schema_problems
    collectors = ALL if collectors is None else collectors
    bad = 0
    held = held_sources(registry_path)
    sources = load_registry(registry_path)
    refs = licence_refs(registry_path)
    for key, mod in collectors.items():
        try:
            if key in held:
                src = sources[key]
                check_fields(mod.FIELDS)
                if list(mod.FIELDS) != list(src.get("fields_kept", [])):
                    raise SourceNotApproved("fields differ from registry")
                problems = [licence_id_problem(src["licence_id"], refs)] if src.get("licence_id") else []
                if schema_exists(key, schema_dir):
                    problems += schema_problems(key, mod.FIELDS, schema_dir)
                problems = [p for p in problems if p]
                if problems:
                    bad += 1
                    for p in problems:
                        print(f"FAIL  {key}: {p}")
                else:
                    print(f"held  {key}: {held[key]}")
                continue
            src = approved_source(key, registry_path, ads1_checks=False)  # licence_id and schema: reported below
            check_fields(mod.FIELDS)
            if list(mod.FIELDS) != list(src["fields_kept"]):
                raise SourceNotApproved("fields differ from registry")
        except Exception as e:  # report every problem, not just the first
            bad += 1
            print(f"FAIL  {key}: {e}")
            continue
        problems = schema_problems(key, mod.FIELDS, schema_dir)
        lic = licence_id_problem(src.get("licence_id"), refs)
        if lic:
            problems.append(lic)
        if problems:
            bad += 1
            for p in problems:
                print(f"FAIL  {key}: {p}")
        else:
            print(f"ok    {key}")
    for key, src in sources.items():  # an approved source nothing collects would be missing from every release
        if src.get("status") == "approved" and key not in collectors:
            bad += 1
            print(f"FAIL  {key}: approved in the registry but there is no collector")
    for key in schema_keys(schema_dir):
        if key not in collectors:
            src = sources.get(key) or {}
            if src.get("status") == "derived":  # built by the release from repository files (org_groups), no collector
                problems = schema_problems(key, src.get("fields_kept") or [], schema_dir)
                lic = licence_id_problem(src.get("licence_id"), refs)
                problems += [lic] if lic else []
                if problems:
                    bad += 1
                    for p in problems:
                        print(f"FAIL  {key}: {p}")
                else:
                    print(f"ok    {key} (derived)")
                continue
            bad += 1
            print(f"FAIL  {key}: schema file sources/schemas/{key}.json has no collector")
    return 1 if bad else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="airmed")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    sub.add_parser("check")
    r = sub.add_parser("run")
    r.add_argument("source")
    r.add_argument("--out", default="out")
    fr = sub.add_parser("freshness")
    fr.add_argument("--out", default="out")
    rel = sub.add_parser("release")
    rel.add_argument("--src", default="out")
    rel.add_argument("--dist", default="dist/v1")
    rel.add_argument("--org-groups", action="store_true",
                     help="add <column>_org_group columns and the org_groups dataset (ADS-1 section 6; owner's go)")
    a = ap.parse_args(argv)
    if a.cmd == "list":
        for key, s in load_registry().items():
            print(f"{s.get('status', '?'):9} {key:16} {s.get('name', '')}")
        return 0
    if a.cmd == "check":
        return check()
    if a.cmd == "freshness":   # v1.7: report only; exit code 0 so it never stops a run
        from .freshness import report
        held = held_sources()
        report(Path(a.out), [k for k in ALL if k not in held])
        return 0
    if a.cmd == "release":
        from .release import ReleaseRefused, build
        try:
            res = build(Path(a.src), Path(a.dist), org_groups=a.org_groups)
        except ReleaseRefused as e:
            print(f"REFUSED  {e}")
            return 1
        print(f"ok    release: {res['datasets']} datasets, {res['records']:,} records -> {res['dist']}"
              + (f" (held, not released: {', '.join(res['held'])})" if res.get("held") else ""))
        print(f"ok    data version {res['version']}; G2 {res['g2']}: {res['exact_duplicates_dropped']} exact duplicate "
              f"rows dropped, {len(res['g2_warnings'])} warnings (g2.json)")
        if res.get("org_groups"):
            o = res["org_groups"]
            print(f"ok    org groups: {o['cells_grouped']:,} of {o['cells_named']:,} organisation cells got a group "
                  f"({(o['coverage'] or 0) * 100:.1f}%)")
        if res.get("g7"):
            print(f"ok    G7 schema diff: {res['g7']} (CHANGELOG.md)")
        for w in res["g2_warnings"]:
            print(f"warn  {w}")
        return 0
    held = held_sources()
    keys = list(ALL) if a.source == "all" else [a.source]
    rc = 0
    for key in keys:
        if a.source == "all" and key in held:  # on hold: skipped, not a failure (naming it alone still refuses)
            print(f"skip  {key}: held ({held[key]})")
            continue
        if key not in ALL:
            print(f"FAIL  {key}: no collector")
            rc = 1
            continue
        try:
            res = run_one(key, Path(a.out))
            print(f"ok    {key}: {res['records']} records -> {res['dir']} ({res['blanked']} values blanked by privacy guard"
                  + (f": {res['by_field']}" if res['by_field'] else "") + ")")
        except Exception as e:
            print(f"FAIL  {key}: {e}")
            rc = 1
    if a.source == "all":   # v1.7: say which datasets are now older than their expected cadence
        from .freshness import report
        report(Path(a.out), [k for k in ALL if k not in held])
    return rc


if __name__ == "__main__":
    sys.exit(main())
