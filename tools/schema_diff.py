"""Gate G7 (ADS-1 section 7.2): compare the table schemas of two releases and write the CHANGELOG lines.

    python tools/schema_diff.py --old <previous release folder> --new <release folder> [--check-old-values] [--json F]

Per dataset the schema is read from <key>/schema.json (ADS-1 releases), else from the Table Schema inside
<key>/datapackage.json (releases up to 1.8.x: every field a string, no key), else from the field names in catalog.json.
release.py runs diff() against the release it replaces and appends changelog_lines() to CHANGELOG.md.

Refused (exit code 2; the release raises ReleaseRefused) unless the MAJOR version went up (ADS-1 section 4.5):
  - a field removed or renamed; existing columns reordered, or a new column placed before them (column order is
    frozen: new source columns only at the end, followed by the release-time columns airmid_row_id and
    <column>_org_group);
  - an incompatible type change: a typed field loosened (date -> string), changed to an unrelated type (date ->
    integer), or tightened (string -> date) when not every value parses as the new type;
  - a primary-key change (a key that existed before and is now different).
Allowed, and listed for the CHANGELOG: new datasets; new fields at the end; a primary key declared where there was
none; compatible type changes: a plain string (or list of strings) becoming typed when every value parses, integer ->
number, a format added when every value conforms, a format dropped. "Every value parses" = G2 of the new release found
no type, format, minimum or maximum error in that field (the CSV text is written as before); with --check-old-values
the previous release's values must parse as the new type too.
A release from before ADS-1 (no schema.json) is the baseline: its fields becoming typed are listed, not refused, as
long as every value parses. A dataset that left the release is refused too (ADS-1 section 4.5: a dataset key removed
or renamed is a MAJOR change; a rename shows as one dataset removed and one new), unless its source is on hold
(registry status "pending": release.py leaves it out until its licence is confirmed); held ones are listed only.
Standard library only.
"""

import argparse
import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from airmed.registry import held_sources  # noqa: E402
from airmed.schema import ROW_ID, compile_field  # noqa: E402

ORG_SUFFIX = "_org_group"
TYPE_REASONS = ("type", "format", "minimum", "maximum")
WIDENINGS = {("integer", "number")}  # every value of the old type is a value of the new one, unchanged


# ---------------------------------------------------------------------------------------------- reading a release

def _read_json(path: Path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _dataset_schema(dist: Path, entry: dict) -> tuple:
    """(schema, source, typed) of one dataset of a release folder; (None, None, False) when nothing describes it."""
    key = entry["key"]
    s = _read_json(dist / key / "schema.json")
    if isinstance(s, dict) and s.get("fields"):
        return s, "schema.json", True
    pkg = _read_json(dist / key / "datapackage.json") or {}
    for res in pkg.get("resources", []):
        s = res.get("schema")
        if isinstance(s, dict) and s.get("fields"):  # up to 1.8.x: every field a string, no key
            typed = bool(s.get("primaryKey")) or any((f.get("type") or "string") != "string" for f in s["fields"])
            return s, "datapackage.json", typed
    if entry.get("fields"):  # catalog.json: names (and descriptions) only up to 1.8.x; ADS-1 catalogs add the type
        fields = [f if isinstance(f, dict) else {"name": str(f)} for f in entry["fields"]]
        s = {"fields": fields, "primaryKey": entry.get("primary_key") or []}
        return s, "catalog.json", any("type" in f for f in fields)
    return None, None, False


def load_release(dist) -> dict:
    """{"exists", "version", "release", "datasets": {key: {"fields", "missing_values", "primary_key", "typed",
    "source"}}} for a release folder. typed = False for a schema from before ADS-1 (every field a string, no key):
    the baseline."""
    dist = Path(dist)
    catalog = _read_json(dist / "catalog.json")
    out = {"exists": isinstance(catalog, dict), "version": "", "release": "", "datasets": {}}
    if not out["exists"]:
        return out
    out["release"] = catalog.get("release", "")
    out["version"] = catalog.get("version") or ""
    if not out["version"]:  # a catalog from before ADS-1 names the software version in "generator"
        m = re.search(r"(\d+\.\d+\.\d+)", str(catalog.get("generator", "")))
        out["version"] = m[1] if m else ""
    for entry in catalog.get("datasets", []):
        if not entry.get("key"):
            continue
        schema, source, typed = _dataset_schema(dist, entry)
        if schema is None:
            continue
        pk = schema.get("primaryKey") or []
        out["datasets"][entry["key"]] = {
            "fields": [dict(f) for f in schema["fields"]], "missing_values": schema.get("missingValues", [""]),
            "primary_key": [pk] if isinstance(pk, str) else list(pk), "typed": typed, "source": source}
    return out


def g2_field_errors(g2) -> dict:
    """{key: {field: errors}} from g2.json (the whole document or its "datasets") or release.py's g2 dict: the type,
    format, minimum and maximum errors per field (pattern misses are not type errors), plus, for a list field, the
    cells whose items contain the delimiter (list_delimiter_unsafe: the CSV cell does not split back into the JSON
    copy's items). A dataset with no error is {key: {}}; a dataset G2 did not check is absent."""
    if not g2:
        return {}
    sets = g2.get("datasets", g2) if isinstance(g2, dict) and "gate" in g2 else g2
    out = {}
    for key, s in (sets or {}).items():
        if not isinstance(s, dict):
            continue
        errors = {name: sum((e.get("by_reason") or {}).get(r, 0) for r in TYPE_REASONS)
                  for name, e in (s.get("fields_with_errors") or {}).items()}
        for name, e in (s.get("list_delimiter_unsafe") or {}).items():
            errors[name] = errors.get(name, 0) + int((e or {}).get("cells") or 0)
        out[key] = errors
    return out


def old_value_errors(old_dist, key: str, fields: list, root_missing=("",), max_examples: int = 3) -> dict:
    """{name: {"errors", "examples"}}: values of the previous release's CSV (<old_dist>/<key>/<key>.csv) that do not
    parse as the given new field definitions (missing values as the new schema declares them: the field's own
    missingValues, else `root_missing`). {} when the CSV is not there."""
    path = Path(old_dist) / key / f"{key}.csv"
    if not path.exists() or not fields:
        return {}
    limit = csv.field_size_limit()
    csv.field_size_limit(max(limit, 2 ** 31 - 1))
    try:
        with open(path, encoding="utf-8", newline="") as f:
            reader = csv.reader(f)
            header = next(reader, [])
            pos = {h: i for i, h in reversed(list(enumerate(header)))}
            checks = []
            for fd in fields:
                if fd["name"] in pos:
                    missing, _, checker = compile_field(fd, tuple(root_missing))
                    if checker is not None:
                        checks.append((fd["name"], pos[fd["name"]], missing, checker))
            out = {name: {"errors": 0, "examples": []} for name, _, _, _ in checks}
            for row in reader:
                for name, i, missing, checker in checks:
                    v = row[i] if i < len(row) else ""
                    if v in missing:
                        continue
                    reason = checker(v)
                    if reason is not None and reason != "pattern":
                        e = out[name]
                        e["errors"] += 1
                        if len(e["examples"]) < max_examples and v not in e["examples"]:
                            e["examples"].append(v[:60])
    finally:
        csv.field_size_limit(limit)
    return {k: v for k, v in out.items() if v["errors"]}


# ---------------------------------------------------------------------------------------------- comparing

def _major(version: str):
    m = re.match(r"\s*(\d+)\.\d+\.\d+", str(version or ""))
    return int(m[1]) if m else None


def _release_columns(names) -> set:
    present = set(names)
    return {n for n in names if n == ROW_ID or (n.endswith(ORG_SUFFIX) and n[:-len(ORG_SUFFIX)] in present)}


def _parts(f: dict) -> tuple:
    """(type, itemType or None, format or None): what makes a field's type."""
    t = f.get("type") or "string"
    fmt = f.get("format") if f.get("format") not in (None, "", "default") else None
    return t, (f.get("itemType") or "string") if t == "list" else None, fmt


def _sig(f: dict) -> str:
    t, item, fmt = _parts(f)
    return t + (f"<{item}>" if item else "") + (f" ({fmt})" if fmt else "")


def _retype(old: dict, new: dict) -> "str | None":
    """None (same type), "tightened" (compatible only when every value parses as the new type), "compatible" or
    "incompatible"."""
    (ot, oi, of), (nt, ni, nf) = _parts(old), _parts(new)
    if (ot, oi, of) == (nt, ni, nf):
        return None
    if ot == "string" and not of:
        return "tightened"  # a plain string becoming typed (or a list, or a uri): the values decide
    if ot == nt == "list" and oi == "string" and not of and not nf:
        return "tightened"  # list items becoming typed
    if (ot, oi) == (nt, ni):  # only the format differs
        if of and not nf:
            return "compatible"  # format dropped: the values stay as they are
        return "tightened" if not of else "incompatible"
    if (ot, nt) in WIDENINGS:
        return "compatible"
    return "incompatible"


def diff_dataset(key: str, old: dict, new: dict, errors: "dict | None", old_errors: dict = None) -> dict:
    """The changes of one dataset. errors = {field: G2 type errors} of the new release (None = G2 did not check it);
    old_errors = old_value_errors() for its tightened fields."""
    old_names = [f["name"] for f in old["fields"]]
    new_names = [f["name"] for f in new["fields"]]
    old_rel, new_rel = _release_columns(old_names), _release_columns(new_names)
    old_src = [n for n in old_names if n not in old_rel]
    new_src = [n for n in new_names if n not in new_rel]
    ch = {"added": [], "removed": [], "renamed": [], "typed": [], "retyped": [], "incompatible": [],
          "primary_key": None, "baseline": not old["typed"]}
    gone = [n for n in old_src if n not in new_src]
    added = [n for n in new_src if n not in old_src]
    for i, name in enumerate(old_src):  # a rename: a field gone and a new name in its place
        if name in gone and i < len(new_src) and new_src[i] in added:
            ch["renamed"].append([name, new_src[i]])
            ch["incompatible"].append(f"`{key}`: field `{name}` renamed to `{new_src[i]}`")
    renamed_from = {a for a, _ in ch["renamed"]}
    renamed_to = {b for _, b in ch["renamed"]}
    for name in gone:
        if name not in renamed_from:
            ch["removed"].append(name)
            ch["incompatible"].append(f"`{key}`: field `{name}` removed")
    kept_old = [n for n in old_src if n in new_src]
    kept_new = [n for n in new_src if n in old_src]
    if kept_old != kept_new:
        ch["incompatible"].append(f"`{key}`: existing columns reordered ({', '.join(kept_new)})")
    elif kept_new:
        last = new_src.index(kept_new[-1])
        early = [n for n in new_src[:last] if n in added and n not in renamed_to]
        if early:
            ch["incompatible"].append(f"`{key}`: new column(s) {', '.join(f'`{n}`' for n in early)} placed before "
                                      f"existing columns (new columns go at the end)")
    for name in sorted(old_rel - new_rel):
        ch["removed"].append(name)
        ch["incompatible"].append(f"`{key}`: release-time column `{name}` removed")
    new_by = {f["name"]: f for f in new["fields"]}
    ch["added"] = [new_by[n] for n in new_names if n not in old_names and n not in renamed_to]

    old_by = {f["name"]: f for f in old["fields"]}
    for name in new_names:
        if name not in old_by:
            continue
        o, n = old_by[name], new_by[name]
        kind = _retype(o, n)
        if kind is None:
            continue
        change = {"field": name, "old": _sig(o), "new": _sig(n)}
        what = f"`{key}`: `{name}` {change['old']} -> {change['new']}"
        if kind == "tightened":
            bad = None if errors is None else errors.get(name, 0)
            before = (old_errors or {}).get(name)
            if bad is None:
                ch["incompatible"].append(f"{what}: no G2 result shows that every value parses")
            elif bad:
                ch["incompatible"].append(f"{what}: {bad:,} values do not parse (G2)")
            elif before:
                ch["incompatible"].append(f"{what}: {before['errors']:,} values of the previous release do not "
                                          f"parse, e.g. {before['examples']}")
            else:
                ch["typed" if _parts(o) == ("string", None, None) else "retyped"].append(change)
        elif kind == "compatible":
            ch["retyped"].append(change)
        else:
            ch["incompatible"].append(f"{what}: incompatible type change")

    opk, npk = old["primary_key"], new["primary_key"]
    if opk != npk:
        if opk:
            ch["primary_key"] = {"old": opk, "new": npk, "change": "changed"}
            ch["incompatible"].append(f"`{key}`: primary key changed from {opk} to {npk}")
        else:
            ch["primary_key"] = {"old": opk, "new": npk, "change": "declared"}
    return ch


def diff(old: dict, new: dict, g2=None, old_dist=None, held=None) -> dict:
    """Compare two releases (load_release). g2 = the new release's G2 results (g2.json or release.py's dict);
    old_dist = the previous release folder, to check its values for tightened fields (--check-old-values);
    held = the dataset keys on hold, which may leave the release (default: the registry's held sources).

    {"old", "new", "major_bump", "baseline" (datasets whose previous schema was untyped), "datasets" {key: changes},
    "new_datasets", "removed_datasets", "incompatible" [...], "result": "pass" | "allowed" (incompatible changes
    with a MAJOR bump) | "refused" | "no previous release"}."""
    errors = g2_field_errors(g2)
    om, nm = _major(old.get("version")), _major(new.get("version"))
    out = {"old": {"version": old.get("version", ""), "release": old.get("release", "")},
           "new": {"version": new.get("version", ""), "release": new.get("release", "")},
           "major_bump": om is not None and nm is not None and nm > om,
           "baseline": [], "datasets": {}, "new_datasets": [], "removed_datasets": [], "incompatible": []}
    if not old.get("exists"):
        out["result"] = "no previous release"
        return out
    for key, n in new["datasets"].items():
        o = old["datasets"].get(key)
        if o is None:
            out["new_datasets"].append({"key": key, "fields": len(n["fields"])})
            continue
        old_errors = None
        if old_dist is not None:
            olds = {f["name"]: f for f in o["fields"]}
            tight = [f for f in n["fields"] if f["name"] in olds and _retype(olds[f["name"]], f) == "tightened"]
            if tight:
                old_errors = old_value_errors(old_dist, key, tight, n.get("missing_values", [""]))
        ch = diff_dataset(key, o, n, errors.get(key) if key in errors else None, old_errors)
        if ch["baseline"]:
            out["baseline"].append(key)
        if any(ch[k] for k in ("added", "removed", "renamed", "typed", "retyped", "incompatible", "primary_key")):
            out["datasets"][key] = ch
        out["incompatible"] += ch["incompatible"]
    out["removed_datasets"] = sorted(k for k in old["datasets"] if k not in new["datasets"])
    held = set(held_sources()) if held is None else set(held)
    for key in out["removed_datasets"]:
        if key not in held:
            out["incompatible"].append(f"{key}: dataset no longer in the release (a dataset key removed or renamed; "
                                       "only a source on hold may leave without a MAJOR version change)")
    if not out["incompatible"]:
        out["result"] = "pass"
    else:
        out["result"] = "allowed" if out["major_bump"] else "refused"
    return out


# ---------------------------------------------------------------------------------------------- CHANGELOG

def _fields_text(fields) -> str:
    return ", ".join(f"`{f['name']}` ({_sig(f)})" for f in fields)


def changelog_lines(result: dict) -> list:
    """The "Schema changes" section of CHANGELOG.md (markdown lines)."""
    lines = ["## Schema changes", ""]
    if result["result"] == "no previous release":
        return lines + ["No previous release to compare with: the schemas of this release are the baseline.", ""]
    o = result["old"]
    lines += [f"Compared with the previous release ({o['release'] or 'date unknown'}, version "
              f"{o['version'] or 'unknown'}). Gate G7: {result['result']}.", ""]
    if result["baseline"]:
        lines += [f"The previous release had no typed schema for {len(result['baseline'])} dataset(s) (releases "
                  "before ADS-1: every field a string, no primary key). Those schemas are the baseline: fields typed "
                  "in this release are listed below, and every value parses as the new type (G2).", ""]
    sets = result["datasets"]
    sections = [
        ("New datasets", [f"- `{d['key']}` ({d['fields']} fields)" for d in result["new_datasets"]]),
        ("New fields (at the end of the table)",
         [f"- `{k}`: {_fields_text(c['added'])}" for k, c in sets.items() if c["added"]]),
        ("Primary keys declared",
         [f"- `{k}`: {', '.join(c['primary_key']['new'])}" for k, c in sets.items()
          if c["primary_key"] and c["primary_key"]["change"] == "declared"]),
        ("Fields typed (text before; every value parses as the new type)",
         [f"- `{k}`: " + ", ".join(f"`{t['field']}` {t['new']}" for t in c["typed"]) for k, c in sets.items()
          if c["typed"]]),
        ("Other compatible type changes",
         [f"- `{k}`: " + ", ".join(f"`{t['field']}` {t['old']} -> {t['new']}" for t in c["retyped"])
          for k, c in sets.items() if c["retyped"]]),
        ("Datasets no longer in the release", [f"- `{k}`" for k in result["removed_datasets"]]),
    ]
    if result["incompatible"]:
        title = ("Incompatible changes (allowed by the MAJOR version change)" if result["result"] == "allowed"
                 else "Incompatible changes (refused: they need a MAJOR version change)")
        sections.append((title, [f"- {x}" for x in result["incompatible"]]))
    any_change = False
    for title, items in sections:
        if items:
            any_change = True
            lines += [f"### {title}", ""] + items + [""]
    if not any_change:
        lines += ["No schema changes.", ""]
    return lines


def compare(old_dist, new_dist, check_old_values: bool = False, held=None) -> dict:
    """diff() of two release folders, with the new release's g2.json as the G2 evidence."""
    old, new = load_release(old_dist), load_release(new_dist)
    return diff(old, new, g2=_read_json(Path(new_dist) / "g2.json"),
                old_dist=Path(old_dist) if check_old_values else None, held=held)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--old", required=True, help="previous release folder")
    ap.add_argument("--new", required=True, help="new release folder")
    ap.add_argument("--check-old-values", action="store_true",
                    help="also check the previous release's CSV values of fields that became typed")
    ap.add_argument("--json", help="write the full result to this file")
    a = ap.parse_args(argv)
    if not (Path(a.new) / "catalog.json").exists():
        print(f"error: {a.new}/catalog.json not found", file=sys.stderr)
        return 1
    r = compare(a.old, a.new, a.check_old_values)
    if a.json:
        Path(a.json).write_text(json.dumps(r, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print("\n".join(changelog_lines(r)))
    print(f"G7 {r['result']}: {len(r['incompatible'])} incompatible change(s), {len(r['datasets'])} dataset(s) "
          f"changed, {len(r['new_datasets'])} new, {len(r['removed_datasets'])} left", file=sys.stderr)
    return 2 if r["result"] == "refused" else 0


if __name__ == "__main__":
    sys.exit(main())
