"""Organisation-crosswalk coverage report and hand-check queue (ADS-1 section 6.4 step 2). NOT published.

    python tools/org_report.py --data dist/v1 --out ~/ads1-work/org_report        (a release folder)
    python tools/org_report.py --data out --out scratch/org_report                  (collected datasets)

Reads every dataset in --data that has organisation columns (schema fields with "x_entity": "organisation"; the
dataset's schema.json when the folder has one, else sources/schemas/<key>.json), matches each name with the crosswalk
in sources/org_groups/ (airmed.orgs: exact normalised match only, withheld names never match) and writes to --out:

  org_report.json   per dataset and column: rows, rows with a name, rows whose names all/any got a group; totals;
                    the unmatched names by rows (normalised name, rows, datasets, one raw spelling)
  org_report.md     the same as tables: coverage per dataset, then the top unmatched names (the hand-check queue)

Counting is by rows: a row counts once per column, however many list items it has. A name that looks like a person's
is counted as withheld and never listed. --out must not be inside a release folder (a folder with catalog.json): the
queue is a working file, not part of the release. Standard library only.
"""

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from airmed.orgs import ORG_KEY, Matcher, load_aliases, norm_org, org_columns, withheld  # noqa: E402
from airmed.schema import LIST_DELIMITER, read_schema_file  # noqa: E402

TOP = 300  # the hand-check queue length (ADS-1 section 6.4: top 300 groups)


def _schema(data: Path, key: str, schema_dir=None) -> dict:
    p = data / key / "schema.json"
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    try:
        return read_schema_file(key, schema_dir)
    except FileNotFoundError:
        return {}


def dataset_keys(data: Path) -> list:
    """The datasets in a release folder (catalog.json order) or a collected folder (sub-folders with <key>.csv)."""
    cat = data / "catalog.json"
    if cat.exists():
        return [d["key"] for d in json.loads(cat.read_text(encoding="utf-8")).get("datasets", [])]
    return sorted(p.name for p in data.iterdir() if p.is_dir() and (p / f"{p.name}.csv").exists())


def scan(data, matcher: Matcher = None, schema_dir=None, keys=None, progress=None) -> dict:
    """{"datasets": {key: {"rows", "columns": {col: {...}}, "rows_named", "rows_grouped"}}, "unmatched": {norm:
    {"rows", "datasets": {key: rows}, "example"}}}. The org_groups dataset itself is skipped."""
    data = Path(data)
    matcher = matcher or Matcher(load_aliases())
    out, unmatched = {}, {}
    limit = csv.field_size_limit()
    csv.field_size_limit(max(limit, 2 ** 31 - 1))
    try:
        for key in keys or dataset_keys(data):
            if key == ORG_KEY:
                continue
            cols = org_columns(_schema(data, key, schema_dir))
            path = data / key / f"{key}.csv"
            if not cols or not path.exists():
                continue
            if progress:
                progress(key)
            stats = {c: {"list": is_list, "named": 0, "withheld_names": 0, "grouped_any": 0, "grouped_all": 0}
                     for c, is_list in cols.items()}
            rows = rows_named = rows_grouped = 0
            with open(path, encoding="utf-8", newline="") as f:
                reader = csv.reader(f)
                header = next(reader, [])
                pos = [(c, header.index(c)) for c in cols if c in header]
                for row in reader:
                    rows += 1
                    any_named = any_grouped = False
                    for c, i in pos:
                        v = row[i] if i < len(row) else ""
                        items = [x for x in (v.split(LIST_DELIMITER) if cols[c] else [v]) if x.strip()]
                        if not items:
                            continue
                        s = stats[c]
                        s["named"] += 1
                        any_named = True
                        hits = 0
                        for item in items:
                            if withheld(item):
                                s["withheld_names"] += 1
                                continue
                            if matcher.group(item):
                                hits += 1
                                continue
                            n = norm_org(item)
                            u = unmatched.get(n)
                            if u is None:
                                u = unmatched[n] = {"rows": 0, "datasets": Counter(), "example": item}
                            u["rows"] += 1
                            u["datasets"][key] += 1
                        if hits:
                            s["grouped_any"] += 1
                            any_grouped = True
                            if hits == len(items):
                                s["grouped_all"] += 1
                    rows_named += any_named
                    rows_grouped += any_grouped
            for s in stats.values():
                s["coverage"] = round(s["grouped_any"] / s["named"], 4) if s["named"] else None
            out[key] = {"rows": rows, "rows_named": rows_named, "rows_grouped": rows_grouped,
                        "coverage": round(rows_grouped / rows_named, 4) if rows_named else None, "columns": stats}
    finally:
        csv.field_size_limit(limit)
    return {"datasets": out, "unmatched": unmatched}


def report(result: dict, top: int = TOP) -> dict:
    ds = result["datasets"]
    named = sum(d["rows_named"] for d in ds.values())
    grouped = sum(d["rows_grouped"] for d in ds.values())
    queue = sorted(result["unmatched"].items(), key=lambda kv: (-kv[1]["rows"], kv[0]))[:top]
    return {
        "_about": "Organisation-crosswalk coverage and hand-check queue (ADS-1 section 6.4). Working file, never "
                  "published.",
        "totals": {"datasets": len(ds), "rows": sum(d["rows"] for d in ds.values()), "rows_named": named,
                   "rows_grouped": grouped, "coverage": round(grouped / named, 4) if named else None,
                   "distinct_unmatched_names": len(result["unmatched"])},
        "datasets": ds,
        "unmatched_top": [{"alias_norm": n, "rows": u["rows"], "example_raw": u["example"],
                           "datasets": dict(u["datasets"].most_common())} for n, u in queue],
    }


def _pct(x) -> str:
    return "n/a" if x is None else f"{x * 100:.1f}%"


def markdown(rep: dict, title: str = "Organisation crosswalk coverage") -> str:
    t = rep["totals"]
    L = [f"# {title}", "",
         f"{t['datasets']} datasets with organisation columns; {t['rows']:,} rows, {t['rows_named']:,} with a name, "
         f"{t['rows_grouped']:,} with at least one group ({_pct(t['coverage'])}). "
         f"{t['distinct_unmatched_names']:,} distinct unmatched normalised names.", "",
         "## Rows covered per dataset", "",
         "| Dataset | Rows | Rows with a name | Rows with a group | Coverage | Columns (cells with a group / with a name) |",
         "|---|---:|---:|---:|---:|---|"]
    for key, d in sorted(rep["datasets"].items(), key=lambda kv: (-(kv[1]["coverage"] or 0), kv[0])):
        cols = "; ".join(f"`{c}` {s['grouped_any']:,}/{s['named']:,}" for c, s in d["columns"].items())
        L.append(f"| `{key}` | {d['rows']:,} | {d['rows_named']:,} | {d['rows_grouped']:,} | {_pct(d['coverage'])} | {cols} |")
    L += ["", f"## Top {len(rep['unmatched_top'])} unmatched names (hand-check queue)", "",
          "| # | Normalised name | Rows | Example spelling | Datasets |", "|---:|---|---:|---|---|"]
    for i, u in enumerate(rep["unmatched_top"], 1):
        where = ", ".join(f"{k} {n:,}" for k, n in list(u["datasets"].items())[:4])
        L.append(f"| {i} | {u['alias_norm'].replace('|', '/')} | {u['rows']:,} | {u['example_raw'].replace('|', '/')} | {where} |")
    return "\n".join(L) + "\n"


def _inside_release(path: Path) -> bool:
    p = path.resolve()
    return any((q / "catalog.json").exists() for q in [p, *p.parents])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--data", required=True, help="a release folder (catalog.json) or a collected folder (out/)")
    ap.add_argument("--out", required=True, help="folder for org_report.json and org_report.md (never in a release)")
    ap.add_argument("--top", type=int, default=TOP)
    a = ap.parse_args(argv)
    out = Path(a.out).expanduser()
    if _inside_release(out):
        print(f"refused: {out} is inside a release folder; the report is never published")
        return 2
    res = scan(Path(a.data).expanduser(), progress=lambda k: print(f"scan  {k}", flush=True))
    rep = report(res, a.top)
    out.mkdir(parents=True, exist_ok=True)
    (out / "org_report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    (out / "org_report.md").write_text(markdown(rep), encoding="utf-8")
    t = rep["totals"]
    print(f"ok    {t['datasets']} datasets, {t['rows_named']:,} rows with a name, {t['rows_grouped']:,} grouped "
          f"({_pct(t['coverage'])}) -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
