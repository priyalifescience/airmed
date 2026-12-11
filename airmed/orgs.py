"""Organisation crosswalk (ADS-1 section 6): which corporate group an organisation name in a dataset belongs to.

The crosswalk is curated in the repository (sources/org_groups/, built by tools/build_org_groups.py):
  groups.csv   one row per group: org_group_id (og:<slug>, never reused), label, parent_lei, parent_qid, ror, hq_iso2,
               kind, status (verified, auto, merged_into:<id>, retired), verified_by, verified_date, notes
  aliases.csv  one row per normalised name: alias_norm (norm_org of a name), org_group_id, entity_lei / entity_qid /
               entity_cro (the legal entity the name belongs to), basis (lei, qid, cro, gleif_child,
               exact_name_verified, manual), example_raw, seen_in, verified

Rules (section 6.1): the source name is never changed; a name gets a group only by an exact match of its normalised
form with an alias (aliases are identifier-derived or checked by hand; no fuzzy matching); unknown names stay empty;
withheld names (blank cells, "[... withheld]" markers, names that look like a person's) never get a group.

The release (airmed/release.py, option org_groups) appends <column>_org_group after each organisation column (schema
fields with "x_entity": "organisation"); a list column gets a list of the groups its items match. Standard library only.
"""

import csv
import re
import unicodedata
from pathlib import Path

from .privacy import looks_personal

ORG_DIR = Path(__file__).resolve().parent.parent / "sources" / "org_groups"
ORG_KEY = "org_groups"          # the released dataset
DERIVED_STATUS = "derived"      # its registry status: built by the release from sources/org_groups/, no collector
SUFFIX = "_org_group"           # <column>_org_group
GROUP_FIELDS = ["org_group_id", "label", "parent_lei", "parent_qid", "ror", "hq_iso2", "kind", "status",
                "verified_by", "verified_date", "notes"]
ALIAS_FIELDS = ["alias_norm", "org_group_id", "entity_lei", "entity_qid", "entity_cro", "basis", "example_raw",
                "seen_in", "verified"]
GROUP_ID_RE = re.compile(r"og:[a-z0-9-]{2,40}")
STATUSES = ("verified", "auto", "retired")  # or merged_into:<org_group_id>
BASES = ("lei", "qid", "cro", "gleif_child", "exact_name_verified", "manual")
KINDS = ("pharma", "biotech", "medtech", "cro", "cdmo", "distributor", "generic", "public_body", "university", "other")

# Section 6.2: the closed list of legal-form tokens; ONE of them is stripped from the end of a name. Multi-word forms
# are what punctuation removal makes of "S.p.A.", "B.V." and "A/S".
LEGAL_FORMS = ("LTD", "LIMITED", "PLC", "DAC", "INC", "INCORPORATED", "CORP", "CORPORATION", "CO", "COMPANY", "LLC",
               "LLP", "LP", "GMBH", "AG", "KG", "SE", "SA", "SAS", "SRL", "SPA", "S P A", "BV", "B V", "NV", "AB", "AS",
               "A S", "OY", "OYJ", "APS", "KK", "PTE", "PVT", "PTY", "ULC", "UC")
_FORMS = sorted((tuple(f.split()) for f in LEGAL_FORMS), key=len, reverse=True)  # longest first: "A S" before "S"
_WITHHELD_RE = re.compile(r"\bwithheld\b", re.I)


def _clean(name) -> str:
    """norm_org without the legal-form step: NFKC, upper case, "&" -> "AND", punctuation to spaces, collapsed."""
    if not isinstance(name, str):
        return ""
    s = unicodedata.normalize("NFKC", name).upper().replace("&", " AND ")
    s = "".join(ch if ch.isalnum() or ch.isspace() or unicodedata.category(ch).startswith("M") else " " for ch in s)
    return " ".join(s.split())


def is_normal(alias) -> bool:
    """True when `alias` can be an output of norm_org: non-empty and unchanged by its character steps. (norm_org is
    not idempotent by design: it strips ONE legal form, so "PERRIGO COMPANY PLC" -> "PERRIGO COMPANY" is an alias
    although norm_org("PERRIGO COMPANY") is "PERRIGO".)"""
    return bool(alias) and _clean(alias) == alias


def norm_org(name) -> str:
    """The normalised form of an organisation name (ADS-1 section 6.2): NFKC; upper case; "&" -> "AND"; every
    character that is not a letter, digit or combining mark becomes a space; whitespace collapsed; then ONE trailing
    legal-form token from LEGAL_FORMS is stripped (never the whole name). Words such as PHARMACEUTICALS are kept, so
    "PFIZER" and "PFIZER PHARMACEUTICALS" stay different. "" for a missing or empty name."""
    tokens = _clean(name).split()
    for form in _FORMS:
        n = len(form)
        if len(tokens) > n and tuple(tokens[-n:]) == form:
            tokens = tokens[:-n]
            break
    return " ".join(tokens)


def withheld(name) -> bool:
    """True when a name must never get a group: empty, a "[... withheld]" marker, or a name that looks like a
    person's (privacy.looks_personal, the rule the collectors use to withhold sole traders)."""
    if not isinstance(name, str) or not name.strip():
        return True
    return bool(_WITHHELD_RE.search(name)) or looks_personal(name)


def _read(path: Path) -> list:
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def load_groups(org_dir=None) -> list:
    """The rows of groups.csv (dicts, as stored)."""
    return _read(Path(org_dir or ORG_DIR) / "groups.csv")


def load_alias_rows(org_dir=None) -> list:
    """The rows of aliases.csv (dicts, as stored)."""
    return _read(Path(org_dir or ORG_DIR) / "aliases.csv")


def resolve_groups(groups) -> dict:
    """{org_group_id: the id a name of that group gets}: a merged group (status merged_into:<id>) resolves to the group
    it was merged into (followed to the end); a retired group, or a chain that loops or ends in an unknown or retired
    group, resolves to "" (no group)."""
    status = {g["org_group_id"]: (g.get("status") or "") for g in groups}
    out = {}
    for gid in status:
        seen, cur = set(), gid
        while cur in status and status[cur].startswith("merged_into:") and cur not in seen:
            seen.add(cur)
            cur = status[cur][len("merged_into:"):]
        out[gid] = cur if status.get(cur) in ("auto", "verified") else ""
    return out


def load_aliases(org_dir=None) -> dict:
    """{alias_norm: org_group_id} from aliases.csv, with merged groups resolved and retired groups left out. An alias
    that is not a normalised name (is_normal), or whose group is unknown, is left out too (a curation slip must not
    give a wrong group)."""
    target = resolve_groups(load_groups(org_dir))
    out = {}
    for a in load_alias_rows(org_dir):
        norm, gid = a.get("alias_norm") or "", target.get(a.get("org_group_id") or "", "")
        if gid and is_normal(norm):
            out[norm] = gid
    return out


def org_columns(schema: dict) -> dict:
    """{column: is_list} for the schema fields that hold organisation names ("x_entity": "organisation")."""
    return {f["name"]: f.get("type") == "list" for f in schema.get("fields", []) if f.get("x_entity") == "organisation"}


class Matcher:
    """Name -> group lookup with a cache (a dataset repeats the same names on many rows)."""

    def __init__(self, aliases: dict):
        self.aliases = aliases
        self._cache = {}

    def group(self, name) -> str:
        if not isinstance(name, str):
            return ""
        hit = self._cache.get(name)
        if hit is None:
            hit = "" if withheld(name) else self.aliases.get(norm_org(name), "")
            self._cache[name] = hit
        return hit

    def groups(self, items) -> list:
        """The groups of a list of names: each group once, in the order of the first item that has it."""
        out = []
        for item in items:
            g = self.group(item)
            if g and g not in out:
                out.append(g)
        return out


def _items(value, delimiter: str = "; ") -> list:
    if value is None or value == "":
        return []
    if isinstance(value, list):
        return value
    return str(value).split(delimiter)


def apply(records, columns, aliases: dict = None, matcher: Matcher = None) -> list:
    """The new <column>_org_group values of each record, as [{"<column>_org_group": value, ...}, ...] in record order.

    `columns` = {column: is_list} (org_columns of the schema) or a list of column names (a column is then a list
    column when its values are JSON lists). A string column gets one group id or ""; a list column a list of group
    ids (each once; [] when none). `aliases` = load_aliases() (read from sources/org_groups/ when not given)."""
    if matcher is None:
        matcher = Matcher(load_aliases() if aliases is None else aliases)
    spec = dict(columns) if isinstance(columns, dict) else {c: None for c in columns}
    out = []
    for r in records:
        row = {}
        for col, is_list in spec.items():
            v = r.get(col)
            if is_list or (is_list is None and isinstance(v, list)):
                row[col + SUFFIX] = matcher.groups(_items(v))
            else:
                row[col + SUFFIX] = matcher.group(v)
        out.append(row)
    return out


IDENTIFIER_OF_BASIS = {"lei": "entity_lei", "gleif_child": "entity_lei", "qid": "entity_qid", "cro": "entity_cro"}
_INITIALS_RE = re.compile(r"[A-Z]{2,4}")


def crosswalk_problems(org_dir=None) -> list:
    """What is wrong with sources/org_groups/ (an empty list when nothing is). The release refuses to apply a
    crosswalk with problems: a wrong group is worse than no group (ADS-1 section 6.1).

    Checked: both files exist with the expected columns; group ids match og:[a-z0-9-]{2,40} and are unique; status,
    kind and basis are known values; a merged group points at a known group; verified_by holds initials, never a
    name; every alias is in its own normalised form, unique, and points at a known group; an identifier-derived alias
    (basis lei, gleif_child, qid, cro) names the identifier it comes from; no alias spelling looks like a person's."""
    org_dir = Path(org_dir or ORG_DIR)
    out = []
    for name, fields in (("groups.csv", GROUP_FIELDS), ("aliases.csv", ALIAS_FIELDS)):
        path = org_dir / name
        if not path.exists():
            out.append(f"{name} not found in {org_dir}")
            continue
        with open(path, encoding="utf-8", newline="") as f:
            header = next(csv.reader(f), [])
        if header != fields:
            out.append(f"{name}: columns {header} differ from {fields}")
    if out:
        return out
    groups, aliases = load_groups(org_dir), load_alias_rows(org_dir)
    ids = [g["org_group_id"] for g in groups]
    known = set(ids)
    if len(known) != len(ids):
        out.append("groups.csv: repeated org_group_id " + ", ".join(sorted({i for i in ids if ids.count(i) > 1})))
    for g in groups:
        gid, status = g["org_group_id"], g.get("status") or ""
        if not GROUP_ID_RE.fullmatch(gid):
            out.append(f"groups.csv: org_group_id {gid!r} does not match {GROUP_ID_RE.pattern}")
        if status.startswith("merged_into:"):
            if status[len("merged_into:"):] not in known:
                out.append(f"groups.csv: {gid} is merged into an unknown group ({status})")
        elif status not in STATUSES:
            out.append(f"groups.csv: {gid} has status {status!r}")
        if g.get("kind") not in KINDS:
            out.append(f"groups.csv: {gid} has kind {g.get('kind')!r}")
        if g.get("verified_by") and not _INITIALS_RE.fullmatch(g["verified_by"]):
            out.append(f"groups.csv: {gid} verified_by must be initials (2-4 capitals), never a name")
        if not (g.get("label") or "").strip():
            out.append(f"groups.csv: {gid} has no label")
    seen = set()
    for a in aliases:
        norm, gid, basis = a.get("alias_norm") or "", a.get("org_group_id") or "", a.get("basis") or ""
        where = f"aliases.csv: {norm!r}"
        if not is_normal(norm):
            out.append(f"{where} is not a normalised name (upper case, letters and digits, single spaces)")
        if norm in seen:
            out.append(f"{where} is listed twice (one name, one group)")
        seen.add(norm)
        if gid not in known:
            out.append(f"{where} points at an unknown group {gid!r}")
        if basis not in BASES:
            out.append(f"{where} has basis {basis!r}")
        elif basis in IDENTIFIER_OF_BASIS and not a.get(IDENTIFIER_OF_BASIS[basis]):
            out.append(f"{where} has basis {basis} but no {IDENTIFIER_OF_BASIS[basis]}")
        elif a.get("example_raw") and norm_org(a["example_raw"]) != norm:
            out.append(f"{where}: its example_raw {a['example_raw']!r} normalises to {norm_org(a['example_raw'])!r}")
        if a.get("verified") not in ("True", "False"):
            out.append(f"{where} verified must be True or False")
        if withheld(a.get("example_raw") or norm):
            out.append(f"{where} looks like a person's name or a withheld marker")
    return out


# The published schema of aliases.csv (org_groups/aliases.csv in a release, ADS-1 section 6.2).
ALIAS_SCHEMA = {
    "$schema": "https://datapackage.org/profiles/2.0/tableschema.json",
    "fields": [
        {"name": "alias_norm", "type": "string", "constraints": {"required": True},
         "description": "A normalised organisation name (airmed.orgs.norm_org: NFKC, upper case, & -> AND, "
                        "punctuation to spaces, one trailing legal-form token removed). A name in a dataset gets the "
                        "group of the alias equal to its normalised form; nothing else is matched."},
        {"name": "org_group_id", "type": "string", "constraints": {"required": True, "pattern": GROUP_ID_RE.pattern},
         "description": "The group the name belongs to (org_groups.org_group_id)."},
        {"name": "entity_lei", "type": "string", "constraints": {"pattern": "[A-Z0-9]{18}\\d{2}"},
         "x_vocabulary": "GLEIF LEI", "description": "LEI of the legal entity the name belongs to, when known."},
        {"name": "entity_qid", "type": "string", "constraints": {"pattern": "Q[1-9]\\d*"},
         "x_vocabulary": "Wikidata QID", "description": "Wikidata item of the entity the name belongs to, when known."},
        {"name": "entity_cro", "type": "string", "constraints": {"pattern": "\\d{1,6}"},
         "x_vocabulary": "CRO company number",
         "description": "Irish CRO company number of the entity, when known (matched by identifier only)."},
        {"name": "basis", "type": "string",
         "constraints": {"required": True, "pattern": "|".join(BASES)},
         "description": "Where the alias comes from: lei (GLEIF legal name of the entity's LEI), gleif_child (GLEIF "
                        "legal name of an Irish entity GLEIF lists under the group's ultimate parent), qid (English "
                        "Wikidata label), cro (CRO company name of a CRO number linked by identifier), "
                        "exact_name_verified or manual (added and checked by hand)."},
        {"name": "example_raw", "type": "string", "x_entity": "organisation",
         "description": "One spelling of the name as a source writes it."},
        {"name": "seen_in", "type": "list", "delimiter": "; ", "itemType": "string",
         "description": "Datasets whose organisation columns hold this normalised name (when the crosswalk was "
                        "built)."},
        {"name": "verified", "type": "boolean", "trueValues": ["True"], "falseValues": ["False"],
         "description": "True when the alias was checked by hand."},
    ],
    "missingValues": [""],
    "primaryKey": ["alias_norm"],
}


def foreign_keys(fields) -> list:
    """Table Schema foreignKeys of a dataset's string <column>_org_group fields to org_groups.org_group_id, for the
    root datapackage.json (resource "org-groups"). List columns get none: a Table Schema foreign key compares whole
    cells, and a list cell holds several ids."""
    return [{"fields": [f["name"]], "reference": {"resource": "org-groups", "fields": ["org_group_id"]}}
            for f in fields if f["name"].endswith(SUFFIX) and f.get("type") == "string"]


def group_field(column: str, is_list: bool) -> dict:
    """The published schema field of <column>_org_group (the release appends it; it is not in sources/schemas/)."""
    f = {"name": column + SUFFIX}
    if is_list:
        f.update(type="list", delimiter="; ", itemType="string")
    else:
        f["type"] = "string"
    f["description"] = (f"Organisation group (org_groups.org_group_id) of {column}, added by Airmid Éireann: "
                        + ("one id per group that the listed names belong to" if is_list else "the group the name belongs to")
                        + ", by an exact match of the normalised name with an identifier-derived alias in org_groups/"
                          "aliases.csv (no fuzzy matching). Empty when the name is unknown or withheld. The source "
                          f"name in {column} is unchanged.")
    if not is_list:
        f["constraints"] = {"pattern": GROUP_ID_RE.pattern}
    return f
