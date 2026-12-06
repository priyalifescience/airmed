"""The source registry (sources/registry.json): the only list of sources Airmed may collect from."""

import json
from pathlib import Path

REGISTRY_PATH = Path(__file__).resolve().parent.parent / "sources" / "registry.json"


class SourceNotApproved(Exception):
    pass


def load_registry_document(path: Path = None) -> dict:
    """The whole registry file: "sources" plus the release-level blocks (e.g. "licence_refs")."""
    with open(path or REGISTRY_PATH, encoding="utf-8") as f:
        return json.load(f)


def load_registry(path: Path = None) -> dict:
    return load_registry_document(path)["sources"]


def licence_refs(path: Path = None) -> dict:
    """{LicenseRef-airmid-* id: entry} from the registry "licence_refs" block ({} when there is none).

    The block may map ids to entries, or list entries that carry their id under "id" or "licence_id"."""
    block = load_registry_document(path).get("licence_refs") or {}
    if isinstance(block, dict):
        return dict(block)
    out = {}
    for entry in block if isinstance(block, list) else ():
        if isinstance(entry, dict) and (entry.get("id") or entry.get("licence_id")):
            out[entry.get("id") or entry.get("licence_id")] = entry
    return out


REQUIRED_KEYS = ("endpoint", "licence", "licence_url", "licence_id", "attribution", "fields_kept")


def approved_source(key: str, path: Path = None, schema_dir=None, ads1_checks: bool = True) -> dict:
    """Return the registry entry for `key`, or raise if the source is unknown or not approved.

    Approved means status "approved", every REQUIRED_KEYS value present (licence_id since ADS-1) and a schema file
    sources/schemas/<key>.json (ADS-1 section 11), so nothing is collected or released without one. `python -m airmed
    check` (G1) passes ads1_checks=False because it reports the licence_id and schema problems itself, one line each,
    with more detail (a valid licence_id, a schema that agrees with the collector)."""
    sources = load_registry(path)
    src = sources.get(key)
    if src is None:
        raise SourceNotApproved(f"{key}: not in the source registry")
    if src.get("status") != "approved":
        raise SourceNotApproved(f"{key}: status is {src.get('status')!r} ({src.get('reason', 'no reason given')})")
    for field in REQUIRED_KEYS:
        if field == "licence_id" and not ads1_checks:
            continue
        if not src.get(field):
            raise SourceNotApproved(f"{key}: registry entry is missing {field!r}")
    if ads1_checks:
        from .schema import schema_exists  # imported here: airmed.schema reads the registry too
        if not schema_exists(key, schema_dir):
            raise SourceNotApproved(f"{key}: no schema file sources/schemas/{key}.json")
    return src


def load_schema(key: str, schema_dir=None, path: Path = None) -> dict:
    """sources/schemas/<key>.json with field descriptions merged from this registry's field_docs (see airmed.schema)."""
    from .schema import load_schema as _load_schema  # imported here: airmed.schema reads the registry too
    return _load_schema(key, schema_dir=schema_dir, sources=load_registry(path))


# "pending": a source with a working collector whose licence is awaiting the publisher's confirmation. It is never
# collected or released (approved_source refuses it), but `run all`, `check` and the release skip it quietly
# instead of failing, so a hold never breaks the weekly refresh. The entry's "reason" says why it is held.
HELD = "pending"


def held_sources(path: Path = None) -> dict:
    """{key: reason} for every source on hold (status 'pending')."""
    return {k: s.get("reason", "") for k, s in load_registry(path).items() if s.get("status") == HELD}


def render(text: str, retrieved: str) -> str:
    """Fill the collection date into registry text ({retrieved_date}), e.g. ClinicalTrials.gov's processing date."""
    return text.replace("{retrieved_date}", (retrieved or "")[:10] or "the collection date in this file's metadata")
