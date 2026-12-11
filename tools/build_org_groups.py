"""Build the auto layer of the organisation crosswalk (ADS-1 section 6.4 step 1) from the pharma_company_ids dataset.

    python tools/build_org_groups.py --src out                    writes sources/org_groups/groups.csv + aliases.csv
    python tools/build_org_groups.py --src out --scan out         ... and fills aliases.seen_in from the datasets

Input: <src>/pharma_company_ids/pharma_company_ids.csv (Wikidata items, GLEIF LEI records and CRO companies; legal
entities only, never persons; see that collector's docstring) and its JSON copy (for the collection time).

Groups (identifier links only, never names):
  - the same entity: rows that share a Wikidata QID or an LEI (Wikidata items that state the same LEI are one entity);
  - its group: an entity belongs with its GLEIF ultimate accounting-consolidating parent (gleif_ultimate_parent_lei)
    and its Wikidata parent organisation (parent_qids, P749); followed to the top, so a subsidiary of a subsidiary
    joins the top group;
  - one group per connected set of entities. Its top entity is the one with no parent of its own (if several, the one
    most rows name as parent, then a Wikidata item before an LEI only, then the smallest identifier). parent_lei and
    parent_qid are the top entity's identifiers; label its English Wikidata label (else the GLEIF legal name, else the
    CRO name); kind comes from the Wikidata sector classes in the dataset's sector_basis (top entity first, else any
    member): contract research organisation -> cro, contract manufacturing organisation -> cdmo, pharmaceutical /
    biopharmaceutical company or pharmaceutical industry -> pharma, biotechnology -> biotech, medical device / medical
    technology -> medtech, else other. hq_iso2 and ror are left empty (not in the dataset as codes). status "auto";
    verified_by and verified_date empty (the hand layer fills them).
  - org_group_id: "og:" + the normalised label as a slug (ASCII, a-z 0-9 and "-", at most 40 characters after "og:"),
    the top entity's identifier appended when that slug is taken. Ids already in groups.csv are kept for the same top
    identifier (stable from build to build) and never reused: a group that is no longer found stays as "retired".
    Rows with another status (verified, merged_into:..., a manual group) are kept as they are.

Aliases (identifier-derived only, ADS-1 section 6.2 "basis"):
  - qid          English Wikidata label of an item (label) or of a parent item (parent_labels)
  - lei          GLEIF legal name of a Wikidata item's LEI
  - gleif_child  GLEIF legal name of an Irish entity that GLEIF lists as an ultimate child (record_basis
                 gleif_irish_group_entity)
  - cro          the CRO company name of a CRO number linked by identifier (cro_match_method gleif_registered_as,
                 wikidata_P9679 or wikidata_opencorporates_ie); a CRO match by exact name is not used, nor an LEI
                 found through such a CRO number (identifier_rows)
  Every name is normalised with airmed.orgs.norm_org. A name that looks like a person's (privacy.looks_personal) is
  dropped; a normalised name that two groups claim is dropped for both and listed (no guess). Aliases with basis
  exact_name_verified or manual (the hand layer) are kept as they are. verified = False for auto aliases.
  seen_in = the datasets whose organisation columns hold that normalised name (--scan; empty without it).

Also writes sources/org_groups/build.json: when and from which collection the auto layer was built, counts, and the
conflicting names. Standard library only; nothing here fetches anything.
"""

import argparse
import csv
import datetime as dt
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from airmed.orgs import (ALIAS_FIELDS, GROUP_FIELDS, GROUP_ID_RE, ORG_DIR, norm_org, org_columns,  # noqa: E402
                         withheld)
from airmed.schema import LIST_DELIMITER  # noqa: E402

SOURCE_KEY = "pharma_company_ids"
AUTO_BASES = ("qid", "lei", "gleif_child", "cro")
KIND_RULES = (  # (kind, Wikidata sector classes as sector_basis writes them), in priority order
    ("cro", ("contract research organisation",)),
    ("cdmo", ("contract manufacturing organisation",)),
    ("pharma", ("pharmaceutical company", "biopharmaceutical company", "pharmaceutical industry",
                "pharmaceutical manufacturing")),
    ("biotech", ("biotechnology company", "biotechnology", "biotechnology industry")),
    ("medtech", ("medical device company", "medical technology", "medical technology industry")),
)
BASIS_ORDER = {b: i for i, b in enumerate(("lei", "qid", "gleif_child", "cro"))}  # which entity ids an alias keeps
# pharma_company_ids links a CRO number by identifier (these methods) or by an exact NAME match (exact_name_*); only
# the identifier links may give aliases or LEIs (ADS-1 section 6.4: identifier-derived aliases only)
CRO_ID_METHODS = ("gleif_registered_as", "wikidata_P9679", "wikidata_opencorporates_ie")
GLEIF_COLUMNS = ("lei", "lei_source", "gleif_legal_name", "gleif_jurisdiction", "gleif_entity_status",
                 "gleif_registration_status", "gleif_legal_city", "gleif_legal_country", "gleif_registered_at",
                 "gleif_registered_as", "gleif_direct_parent_lei", "gleif_ultimate_parent_lei")
CRO_COLUMNS = ("cro_company_number", "cro_company_name", "cro_company_status", "cro_company_type",
               "cro_registration_date", "cro_match_method")


def _list(v: str) -> list:
    return [x for x in (v or "").split(LIST_DELIMITER) if x]


def identifier_rows(rows: list) -> list:
    """The rows with every link that rests on a name match blanked (copies; the input is not changed): a CRO match
    by exact name (cro_match_method exact_name_*) loses its CRO columns, and an LEI found through such a CRO number
    (lei_source gleif_by_cro_number) loses its GLEIF columns too. What is left are Wikidata, GLEIF and CRO
    identifiers only."""
    out = []
    for r in rows:
        r = dict(r)
        method = r.get("cro_match_method") or ""
        if method and method not in CRO_ID_METHODS:
            if r.get("lei_source") == "gleif_by_cro_number":
                r.update({c: "" for c in GLEIF_COLUMNS})
            r.update({c: "" for c in CRO_COLUMNS})
        out.append(r)
    return out


def read_rows(src: Path) -> tuple:
    """(rows of pharma_company_ids.csv as dicts, retrieved time from its JSON copy)."""
    folder = Path(src) / SOURCE_KEY
    with open(folder / f"{SOURCE_KEY}.csv", encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    retrieved = ""
    jp = folder / f"{SOURCE_KEY}.json"
    if jp.exists():
        retrieved = json.loads(jp.read_text(encoding="utf-8")).get("retrieved", "")
    return rows, retrieved


class _UF:
    def __init__(self):
        self.p = {}

    def add(self, x):
        self.p.setdefault(x, x)

    def find(self, x):
        self.add(x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            if rb < ra:
                ra, rb = rb, ra
            self.p[rb] = ra


def _qnum(q: str) -> int:
    return int(q[1:]) if re.fullmatch(r"Q\d+", q) else 1 << 62


def slug(text: str, limit: int = 40) -> str:
    """a-z, 0-9 and "-" from a name (accents folded, other scripts dropped), cut at a word end within `limit`."""
    s = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    if len(s) > limit:
        cut = s[:limit + 1]
        s = cut[:cut.rfind("-")] if "-" in cut else s[:limit]
    return s.strip("-")


def kind_of(sectors) -> str:
    have = set(sectors)
    for kind, classes in KIND_RULES:
        if have & set(classes):
            return kind
    return "other"


def build_groups(rows: list) -> tuple:
    """(groups, entity_of_row, group_of_entity): groups = {top entity: {...facts...}} keyed by the top entity's
    canonical id (entity ids are "Q..." for Wikidata items, "L:<lei>" for LEIs)."""
    same = _UF()  # same legal entity / item
    for r in rows:
        ids = ([r["wikidata_qid"]] if r["wikidata_qid"] else []) + ([f"L:{r['lei']}"] if r["lei"] else [])
        for i in ids:
            same.add(i)
        for a, b in zip(ids, ids[1:]):
            same.union(a, b)
    parent_edges = []  # (entity of the row, parent entity id)
    for r in rows:
        own = r["wikidata_qid"] or (f"L:{r['lei']}" if r["lei"] else "")
        if not own:
            continue
        ups = []
        if r["gleif_ultimate_parent_lei"] and r["gleif_ultimate_parent_lei"] != r["lei"]:
            ups.append(f"L:{r['gleif_ultimate_parent_lei']}")
        ups += _list(r["parent_qids"])
        for up in ups:
            same.add(up)
            parent_edges.append((same.find(own), same.find(up)))
    group = _UF()
    for x in list(same.p):
        group.add(same.find(x))
    has_parent, incoming = set(), Counter()
    for child, parent in parent_edges:
        if child != parent:
            group.union(child, parent)
            has_parent.add(child)
            incoming[parent] += 1
    members = defaultdict(set)
    for x in list(same.p):
        members[same.find(x)].add(x)  # entity -> its ids
    comps = defaultdict(list)
    for e in members:
        comps[group.find(e)].append(e)
    labels, sectors = {}, defaultdict(list)
    for r in rows:
        if r["wikidata_qid"] and r["label"]:
            labels.setdefault(r["wikidata_qid"], r["label"])
        for q, lab in zip(_list(r["parent_qids"]), _list(r["parent_labels"])):
            labels.setdefault(q, lab)
        e = same.find(r["wikidata_qid"] or f"L:{r['lei']}") if (r["wikidata_qid"] or r["lei"]) else None
        if e:
            sectors[e] += [s for s in _list(r["sector_basis"]) if not s.startswith(("group of ", "subsidiary of "))]
    lei_names, cro_names = {}, {}
    for r in rows:
        if r["lei"] and r["gleif_legal_name"]:
            lei_names.setdefault(r["lei"], r["gleif_legal_name"])
    ult_refs = Counter(r["gleif_ultimate_parent_lei"] for r in rows
                       if r["gleif_ultimate_parent_lei"] and r["gleif_ultimate_parent_lei"] != r["lei"])
    lei_cro = {}
    for r in rows:
        if r["lei"] and r["cro_company_number"]:
            lei_cro.setdefault(r["lei"], r["cro_company_number"])
            cro_names.setdefault(r["cro_company_number"], r["cro_company_name"])

    groups = {}
    for comp, ents in comps.items():
        tops = [e for e in ents if e not in has_parent] or ents
        top = sorted(tops, key=lambda e: (-incoming[e], not any(i.startswith("Q") for i in members[e]), e))[0]
        ids = members[top]
        leis = sorted(i[2:] for i in ids if i.startswith("L:"))
        qids = sorted((i for i in ids if i.startswith("Q")), key=_qnum)
        parent_lei = ""
        if len(leis) == 1:
            parent_lei = leis[0]
        elif leis:
            parent_lei = sorted(leis, key=lambda x: (-ult_refs[x], x))[0]
        parent_qid = ""
        if qids:
            q_leis = {q: {r["lei"] for r in rows if r["wikidata_qid"] == q and r["lei"]} for q in qids}
            pref = [q for q in qids if parent_lei in q_leis[q]] or qids
            parent_qid = sorted(pref, key=lambda q: (len(q_leis[q]), _qnum(q)))[0]
        label = (labels.get(parent_qid) or lei_names.get(parent_lei)
                 or cro_names.get(lei_cro.get(parent_lei, ""), "") or parent_qid or parent_lei)
        kind = kind_of(sectors.get(top) or [s for e in ents for s in sectors.get(e, [])])
        groups[top] = {"label": label, "parent_lei": parent_lei, "parent_qid": parent_qid, "kind": kind,
                       "entities": ents}
    entity_group = {e: top for top, g in groups.items() for e in g["entities"]}
    return groups, same, entity_group


def anchor(g: dict) -> str:
    """The stable identity of a group across builds: its top entity's QID, else its LEI."""
    return g.get("parent_qid") or (f"L:{g['parent_lei']}" if g.get("parent_lei") else "")


def assign_ids(groups: dict, old_groups: list) -> dict:
    """{top entity: org_group_id}: kept from groups.csv for the same anchor; new ones from the label, made unique."""
    by_anchor = {anchor(g): g["org_group_id"] for g in old_groups if anchor(g)}
    taken = {g["org_group_id"] for g in old_groups}
    out = {}
    for top in sorted(groups, key=lambda t: (anchor(groups[t]), t)):
        a = anchor(groups[top])
        if a in by_anchor:
            out[top] = by_anchor[a]
            continue
        base = slug(norm_org(groups[top]["label"])) or slug(a.replace("L:", "lei-"))
        if len(base) < 2:
            base = slug(a.replace("L:", "lei-"))
        gid = f"og:{base}"
        if gid in taken or not GROUP_ID_RE.fullmatch(gid):
            tail = slug(a.replace("L:", "")) [-12:]
            gid = f"og:{base[:40 - len(tail) - 1].rstrip('-')}-{tail}"
        n = 2
        while gid in taken:
            gid = f"og:{base[:36].rstrip('-')}-{n}"
            n += 1
        taken.add(gid)
        out[top] = gid
    return out


def build_aliases(rows: list, same, entity_group: dict, ids: dict) -> tuple:
    """(aliases {alias_norm: row}, conflicts {alias_norm: [org_group_id, ...]}, dropped_personal count)."""
    cand = defaultdict(list)  # norm -> [(basis, gid, raw, entity ids)]
    dropped = 0

    def add(raw, basis, entity_key, lei="", qid="", cro=""):
        nonlocal dropped
        if not raw:
            return
        if withheld(raw):
            dropped += 1
            return
        n = norm_org(raw)
        gid = ids.get(entity_group.get(same.find(entity_key)))
        if n and gid:
            cand[n].append((basis, gid, raw, lei, qid, cro))

    for r in rows:
        q, lei = r["wikidata_qid"], r["lei"]
        own = q or (f"L:{lei}" if lei else "")
        if not own:
            continue
        if q:
            add(r["label"], "qid", q, qid=q)
        if lei:
            basis = "gleif_child" if r["record_basis"] == "gleif_irish_group_entity" else "lei"
            add(r["gleif_legal_name"], basis, own, lei=lei)
        if r["cro_company_number"]:
            add(r["cro_company_name"], "cro", own, lei=lei, cro=r["cro_company_number"])
        for pq, pl in zip(_list(r["parent_qids"]), _list(r["parent_labels"])):
            add(pl, "qid", pq, qid=pq)
    aliases, conflicts = {}, {}
    for n, cs in sorted(cand.items()):
        gids = sorted({c[1] for c in cs})
        if len(gids) > 1:
            conflicts[n] = gids
            continue
        cs.sort(key=lambda c: (BASIS_ORDER[c[0]], c[2]))
        basis, gid, raw, lei, qid, cro = cs[0]
        aliases[n] = {"alias_norm": n, "org_group_id": gid,
                      "entity_lei": next((c[3] for c in cs if c[3]), ""),
                      "entity_qid": next((c[4] for c in cs if c[4]), ""),
                      "entity_cro": next((c[5] for c in cs if c[5]), ""),
                      "basis": basis, "example_raw": raw, "seen_in": "", "verified": "False"}
    return aliases, conflicts, dropped


def seen_in(data: Path, norms, schema_dir=None, progress=None) -> dict:
    """{alias_norm: [dataset keys]} for the normalised names that occur in the organisation columns of the datasets in
    `data` (a collected folder or a release folder)."""
    from tools.org_report import _schema, dataset_keys  # same folder logic as the report
    want, found = set(norms), defaultdict(set)
    limit = csv.field_size_limit()
    csv.field_size_limit(max(limit, 2 ** 31 - 1))
    try:
        for key in dataset_keys(Path(data)):
            cols = org_columns(_schema(Path(data), key, schema_dir))
            path = Path(data) / key / f"{key}.csv"
            if not cols or not path.exists() or key == "org_groups":
                continue
            if progress:
                progress(key)
            seen = {}
            with open(path, encoding="utf-8", newline="") as f:
                reader = csv.reader(f)
                header = next(reader, [])
                pos = [(header.index(c), is_list) for c, is_list in cols.items() if c in header]
                for row in reader:
                    for i, is_list in pos:
                        v = row[i] if i < len(row) else ""
                        for item in (v.split(LIST_DELIMITER) if is_list else [v]):
                            if item and item not in seen:
                                seen[item] = norm_org(item)
            for n in set(seen.values()) & want:
                found[n].add(key)
    finally:
        csv.field_size_limit(limit)
    return {n: sorted(k) for n, k in found.items()}


def _read_csv(path: Path) -> list:
    if not path.exists():
        return []
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _write_csv(path: Path, fields: list, rows: list) -> None:
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in fields})


def build(src, out=None, scan=None, today: str = None, progress=None) -> dict:
    out = Path(out or ORG_DIR)
    out.mkdir(parents=True, exist_ok=True)
    rows, retrieved = read_rows(Path(src))
    rows = [r for r in identifier_rows(rows) if r.get("wikidata_qid") or r.get("lei")]
    old_groups = _read_csv(out / "groups.csv")
    old_aliases = _read_csv(out / "aliases.csv")
    groups, same, entity_group = build_groups(rows)
    ids = assign_ids(groups, old_groups)

    new_rows = {}
    for top, g in groups.items():
        gid = ids[top]
        new_rows[gid] = {"org_group_id": gid, "label": g["label"], "parent_lei": g["parent_lei"],
                         "parent_qid": g["parent_qid"], "ror": "", "hq_iso2": "", "kind": g["kind"],
                         "status": "auto", "verified_by": "", "verified_date": "", "notes": ""}
    final = []
    for g in old_groups:  # hand-layer rows are kept as they are; auto rows no longer found are retired
        gid = g["org_group_id"]
        if g.get("status") not in ("auto", "retired"):
            final.append(g)
            new_rows.pop(gid, None)
        elif gid in new_rows:
            final.append(new_rows.pop(gid))
        else:
            final.append(dict(g, status="retired"))
    final += [new_rows[k] for k in sorted(new_rows)]
    final.sort(key=lambda g: g["org_group_id"])

    aliases, conflicts, dropped = build_aliases(rows, same, entity_group, ids)
    hand = [a for a in old_aliases if a.get("basis") not in AUTO_BASES]
    for a in hand:  # a hand-checked alias wins over an auto one for the same name
        aliases.pop(a.get("alias_norm"), None)
    if scan:
        where = seen_in(Path(scan), list(aliases) + [a["alias_norm"] for a in hand], progress=progress)
        for n, a in aliases.items():
            a["seen_in"] = LIST_DELIMITER.join(where.get(n, []))
        for a in hand:
            a["seen_in"] = LIST_DELIMITER.join(where.get(a["alias_norm"], [])) or a.get("seen_in", "")
    alias_rows = sorted(list(aliases.values()) + hand, key=lambda a: a["alias_norm"])

    _write_csv(out / "groups.csv", GROUP_FIELDS, final)
    _write_csv(out / "aliases.csv", ALIAS_FIELDS, alias_rows)
    meta = {
        "_about": "How the auto layer of sources/org_groups/ was built (tools/build_org_groups.py).",
        "built": today or dt.date.today().isoformat(),
        "from": {"dataset": SOURCE_KEY, "retrieved": retrieved, "rows": len(rows)},
        "groups": {"total": len(final), "auto": sum(g["status"] == "auto" for g in final),
                   "retired": sum(g["status"] == "retired" for g in final)},
        "aliases": {"total": len(alias_rows), "by_basis": dict(Counter(a["basis"] for a in alias_rows)),
                    "with_seen_in": sum(1 for a in alias_rows if a.get("seen_in"))},
        "dropped_names_looking_personal": dropped,
        "conflicts": conflicts,
    }
    (out / "build.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return meta


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--src", required=True, help="collected folder holding pharma_company_ids/")
    ap.add_argument("--out", default=str(ORG_DIR), help="crosswalk folder (default sources/org_groups)")
    ap.add_argument("--scan", help="folder of datasets to fill aliases.seen_in from (collected or release)")
    ap.add_argument("--today", help="build date to record (default today)")
    a = ap.parse_args(argv)
    meta = build(Path(a.src).expanduser(), Path(a.out).expanduser(), Path(a.scan).expanduser() if a.scan else None,
                 a.today, progress=lambda k: print(f"scan  {k}", flush=True))
    print(f"ok    {meta['groups']['total']} groups ({meta['groups']['auto']} auto), {meta['aliases']['total']} "
          f"aliases {meta['aliases']['by_basis']}; {len(meta['conflicts'])} conflicting names dropped; "
          f"{meta['dropped_names_looking_personal']} names looking personal dropped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
