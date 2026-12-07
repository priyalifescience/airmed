"""Build a tiny, offline Airmid release from tests/fixtures (ADS-1 section 7.2: the CI release gate builds one and
checks it; the release tests build one too).

    python tests/make_fixture_release.py --dist /tmp/fixture_dist/v1 [--out /tmp/fixture_out]
    python tests/make_fixture_release.py --refresh-from ~/airmid-stage/out     (maintainers: rewrite the sample)

tests/fixtures/release_sample.json holds a few real records of every approved dataset, copied from a full collection
(the source folder and its newest retrieved time are recorded in the file). collect() writes them with
output.write_dataset, exactly as `python -m airmed run` writes collected data, and build_fixture_release() runs
release.build on that folder. No network is used.

The sample rows are chosen to cover as many fields as possible with a value (so every typed column is exercised),
from the rows no longer than MAX_SAMPLE_CHARS when there are enough of them; exact duplicate rows are never chosen
twice. Refresh it after a schema or collector change that adds or retypes fields.
"""

import argparse
import copy
import datetime as dt
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from airmed.collectors import ALL  # noqa: E402
from airmed.output import write_dataset  # noqa: E402
from airmed.registry import approved_source, held_sources, load_registry  # noqa: E402
from airmed.schema import csv_value  # noqa: E402

SAMPLE = Path(__file__).resolve().parent / "fixtures" / "release_sample.json"
MAX_ROWS = 3
MAX_SAMPLE_CHARS = 2500


def load_sample(path: Path = SAMPLE) -> dict:
    """{key: [records]} from the sample file."""
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    return {k: v["records"] for k, v in doc["datasets"].items()}


def collect(out_dir: Path, override: dict = None, sources: dict = None, include_held: bool = False,
            sample: dict = None) -> Path:
    """Write every approved dataset's sample records to out_dir/<key>/ with output.write_dataset.

    override: {key: records} replaces a dataset's records; sources: {key: registry entry} replaces its registry
    entry (e.g. an older licence text). include_held also writes the held (status "pending") sources, with one
    placeholder record each, as an older copy left in the source folder would be: the release must skip them."""
    out_dir = Path(out_dir)
    sample = load_sample() if sample is None else sample
    held = held_sources()
    registry = load_registry()
    for key, mod in ALL.items():
        if key in held:
            if include_held:
                write_dataset(key, (sources or {}).get(key) or registry[key], mod.FIELDS,
                              [{f: "x" for f in mod.FIELDS}], out_dir, {})
            continue
        if override and key in override:
            records = override[key]
        elif key in sample:
            records = copy.deepcopy(sample[key])
        else:
            raise KeyError(f"{key}: no records in {SAMPLE.name}; run --refresh-from on a full collection")
        src = (sources or {}).get(key) or approved_source(key)
        write_dataset(key, src, mod.FIELDS, records, out_dir, {})
    return out_dir


def build_fixture_release(dist: Path, out: Path = None, **collect_args) -> dict:
    """collect() into `out` (a temporary folder when not given), then release.build into `dist`."""
    from airmed.release import build
    if out is not None:
        return build(collect(out, **collect_args), dist)
    with tempfile.TemporaryDirectory() as tmp:
        return build(collect(Path(tmp) / "out", **collect_args), dist)


def _choose(records: list, fields: list) -> list:
    """Up to MAX_ROWS distinct records that together give a value to as many fields as possible."""
    def filled(r):
        return frozenset(f for f in fields if csv_value(r.get(f)) != "")

    def size(r):
        return len(json.dumps(r, ensure_ascii=False))

    pool = [r for r in records if size(r) <= MAX_SAMPLE_CHARS]
    if len(pool) < min(MAX_ROWS, len(records)):
        pool = sorted(records, key=size)[:max(MAX_ROWS * 50, 1)]
    chosen, covered, seen = [], set(), set()
    cands = [(filled(r), size(r), i, r) for i, r in enumerate(pool)]
    while cands and len(chosen) < MAX_ROWS:
        best = max(cands, key=lambda c: (len(c[0] - covered), -c[1], -c[2]))
        cands.remove(best)
        row = tuple(csv_value(best[3].get(f)) for f in fields)
        if row in seen:
            continue
        if chosen and not (best[0] - covered) and len(chosen) >= 2:
            break
        seen.add(row)
        chosen.append(best)
        covered |= best[0]
    return [c[3] for c in sorted(chosen, key=lambda c: c[2])]


def refresh_sample(src: Path, path: Path = SAMPLE) -> dict:
    """Rewrite the sample from a full collection folder (src/<key>/<key>.json for every approved dataset)."""
    src = Path(src)
    held = held_sources()
    datasets, newest = {}, ""
    for key, mod in ALL.items():
        if key in held:
            continue
        payload = json.loads((src / key / f"{key}.json").read_text(encoding="utf-8"))
        newest = max(newest, payload.get("retrieved", ""))
        datasets[key] = {"records": _choose(payload["records"], list(mod.FIELDS))}
    doc = {"_about": ("A few real records of every approved Airmid dataset, copied unchanged from a full collection "
                      "(already through the privacy guard), for the offline fixture release "
                      "(tests/make_fixture_release.py). Not a release; do not cite."),
           "copied_from": {"folder": src.name, "newest_retrieved": newest,
                           "copied": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()},
           "datasets": datasets}
    Path(path).write_text(json.dumps(doc, ensure_ascii=False, indent=0) + "\n", encoding="utf-8")
    return doc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dist", help="release folder to build (e.g. /tmp/fixture_dist/v1)")
    ap.add_argument("--out", help="keep the collected folder here (default: a temporary folder)")
    ap.add_argument("--refresh-from", help="rewrite tests/fixtures/release_sample.json from this collection folder")
    a = ap.parse_args(argv)
    if a.refresh_from:
        doc = refresh_sample(Path(a.refresh_from).expanduser())
        n = sum(len(d["records"]) for d in doc["datasets"].values())
        print(f"sample: {len(doc['datasets'])} datasets, {n} records -> {SAMPLE}")
    if a.dist:
        res = build_fixture_release(Path(a.dist), Path(a.out) if a.out else None)
        print(f"fixture release: {res['datasets']} datasets, {res['records']} records, G2 {res['g2']} -> {res['dist']}")
    if not (a.refresh_from or a.dist):
        ap.error("give --dist and/or --refresh-from")
    return 0


if __name__ == "__main__":
    sys.exit(main())
