"""Eurostat (Comext): annual imports of pharmaceutical products at CN8 level (active ingredients, antibiotics, hormones,
medicinal alkaloids, named medicines and key starting materials, biologics, finished medicines, medical devices of
chapter 30) by reporting EU member state and partner country, value in euro and quantity in kg, 2015 on.
Dataset DS-045409 "EU trade since 1988 by HS2-4-6 and CN8".

Pharma only (owner decision 11 Dec 2026): the CN8 list is hand-checked and versioned in sources/pharma_cn8_codes.json
(class, tier, flags, label per code). Tier A_pharma = pharmaceutical by the definition of the code itself; A2_mostly_pharma
= named medicine lines that also hold a few non-medicine substances; B_device = medical devices in chapter 30.
Excluded on purpose: vitamins (2936, mostly feed and food), caffeine, nicotine, micro-organism and non-therapy cell
cultures, diagnostics, waste pharmaceuticals and the chapter 29 'other compound' baskets (pharma intermediates mixed
with industrial chemicals that trade data cannot separate).

Imports only (flow 1). Reporters are EU member states only: Eurostat's reuse notice excludes data declared by
non-EU/EFTA/candidate countries for commercial reuse. Partners include Eurostat's groupings (WORLD, EXT_EU27_2020,
INT_EU27_2020 ...); partner_is_group marks them so country rows can be summed without double counting.
Quantity is converted from Eurostat's 100 kg unit to kg. Eurostat suppresses some cells for confidentiality: a missing
value is left empty, never zero. Companion of eurostat_pharma_trade (SITC 54 totals, no product detail).

The latest year is the last calendar year when Comext already has it, else the year before (probed with one small
request, so a run early in the year does not fail on a year Eurostat has not published yet).

Count check: every requested reporter and code batch must answer with data, and the rows must cover at least
MIN_REPORTERS reporters and the latest year requested.
"""

import datetime as dt
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
from pathlib import Path

from ..http import fetch
from .eurostat_pharma_trade import decode_jsonstat

KEY = "eurostat_pharma_products_cn8"
FIELDS = ["year", "reporter_code", "reporter", "partner_code", "partner", "partner_is_group", "cn8", "cn8_label",
          "product_class", "tier", "flags", "value_eur", "quantity_kg"]
API = "https://ec.europa.eu/eurostat/api/comext/dissemination/statistics/1.0/data/DS-045409"
CODES_FILE = Path(__file__).resolve().parent.parent.parent / "sources" / "pharma_cn8_codes.json"
REPORTERS = ["AT", "BE", "BG", "CY", "CZ", "DE", "DK", "EE", "ES", "FI", "FR", "GR", "HR", "HU", "IE", "IT", "LT", "LU",
             "LV", "MT", "NL", "PL", "PT", "RO", "SE", "SI", "SK"]
DIMENSIONS = ["freq", "reporter", "partner", "product", "flow", "indicators", "time"]
INDICATORS = ("VALUE_IN_EUROS", "QUANTITY_IN_100KG")
FIRST_YEAR = 2015
BATCH = 40          # CN8 codes per request (URL length and server time)
PAUSE = 1.5         # seconds between requests
ATTEMPTS = 3        # tries per request when Comext answers without data (it also times out with 504 under load)
PROBE = ("IE", "30049000")   # reporter and code that always have imports: used to see whether a year is published
MIN_REPORTERS = 27
LIST_DELIMITER = "; "
PARTS_ENV = "AIRMED_CN8_PARTS_DIR"   # optional folder for resumable answers (see fetch_raw)


def codes() -> dict:
    """{cn8: {"class", "tier", "flags", "label"}} from sources/pharma_cn8_codes.json."""
    return json.loads(CODES_FILE.read_text(encoding="utf-8"))


def _url(reporter: str, batch: list, years: list) -> str:
    q = [("format", "JSON"), ("lang", "en"), ("freq", "A"), ("reporter", reporter), ("flow", "1")]
    q += [("indicators", i) for i in INDICATORS]
    q += [("time", str(y)) for y in years] + [("product", c) for c in batch]
    return API + "?" + urllib.parse.urlencode(q)


def _get(url: str) -> dict:
    """One Comext answer with data; retried when it comes back without a value block."""
    for attempt in range(1, ATTEMPTS + 1):
        js = json.loads(fetch(url, timeout=300, retries=5, backoff=15))
        if js.get("value"):
            return js
        if attempt < ATTEMPTS:
            time.sleep(30 * attempt)
    raise RuntimeError(f"Eurostat CN8: no data in the answer to {url[:200]}: {str(js)[:200]}")


def latest_year(today: dt.date = None) -> int:
    """Last calendar year if Comext already publishes it (probe: Ireland, retail medicaments 30049000), else the one
    before."""
    year = (today or dt.date.today()).year - 1
    try:
        js = json.loads(fetch(_url(PROBE[0], [PROBE[1]], [year]), timeout=120, retries=5, backoff=15))
    except urllib.error.HTTPError as e:
        if e.code >= 500:
            raise
        return year - 1   # 4xx: the year is not in the dataset yet
    return year if js.get("value") else year - 1


def _part_file(parts_dir: Path, rep: str, i: int, url: str) -> Path:
    """Where one answer is kept: reporter, batch number and a hash of the full URL (years and codes), so an answer is
    reused only for exactly the same request."""
    return parts_dir / f"{rep}_{i:02d}_{hashlib.sha256(url.encode('utf-8')).hexdigest()[:16]}.json"


def _cached(path: Path):
    """A kept answer, or None when there is none or it is not a usable Comext answer with data."""
    try:
        js = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return js if isinstance(js, dict) and js.get("value") else None


def fetch_raw(last_year: int = None, parts_dir=None) -> bytes:
    """One request per reporter and batch of 40 codes, all years at once (27 x 6 requests).

    Resume (1.9.0, 14 Dec 2026): Comext can be very slow, and a run that stops part way used to lose every answer.
    With `parts_dir`, or the environment variable PARTS_ENV, each answer is written there as soon as it arrives
    (atomically) and a later run reuses it instead of asking again. Without either, nothing is written (as before)."""
    parts_dir = parts_dir or os.environ.get(PARTS_ENV) or None
    if parts_dir:
        parts_dir = Path(parts_dir)
        parts_dir.mkdir(parents=True, exist_ok=True)
    last_year = last_year or latest_year()
    years = list(range(FIRST_YEAR, last_year + 1))
    cl = sorted(codes())
    batches = [cl[i:i + BATCH] for i in range(0, len(cl), BATCH)]
    parts = []
    for rep in REPORTERS:
        for i, b in enumerate(batches):
            url = _url(rep, b, years)
            path = _part_file(parts_dir, rep, i, url) if parts_dir else None
            js = _cached(path) if path else None
            if js is None:
                time.sleep(PAUSE)
                js = _get(url)
                if path:
                    tmp = path.with_suffix(".tmp")
                    tmp.write_text(json.dumps(js), encoding="utf-8")
                    os.replace(tmp, path)
                    print(f"{KEY}: {rep} batch {i + 1}/{len(batches)} fetched ({len(js['value'])} cells)",
                          file=sys.stderr, flush=True)
            parts.append(js)
    return json.dumps({"last_year": last_year, "parts": parts}).encode("utf-8")


def _number(v):
    """A JSON number as written by Eurostat; whole floats become int (100 kg values have at most 2 decimals)."""
    if v is None:
        return None
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return v


def _kg(q):
    """Eurostat QUANTITY_IN_100KG to kg, without float noise (0.07 x 100 = 7, not 7.000000000000001)."""
    if q is None:
        return None
    kg = round(q * 100, 3)
    return int(kg) if float(kg).is_integer() else kg


def parse(raw: bytes, min_reporters: int = MIN_REPORTERS) -> list:
    d = json.loads(raw)
    meta = codes()
    cells, labels = {}, {"reporter": {}, "partner": {}}
    for js in d["parts"]:
        if not js.get("value"):
            raise RuntimeError(f"Eurostat CN8: a batch came back without data: {str(js)[:200]}")
        if js.get("id") != DIMENSIONS:
            raise RuntimeError(f"Eurostat CN8: unexpected Comext dimensions {js.get('id')}")
        for c, lab, v, _status in decode_jsonstat(js):
            if c["freq"] != "A" or c["flow"] != "1" or c["indicators"] not in INDICATORS:
                raise RuntimeError(f"Eurostat CN8: unexpected cell {c}")
            if c["product"] not in meta:
                raise RuntimeError(f"Eurostat CN8: code {c['product']} not in sources/pharma_cn8_codes.json")
            if c["reporter"] not in REPORTERS:
                continue  # never publish reporters outside the EU (see module docstring)
            if v is None:
                continue
            labels["reporter"][c["reporter"]] = lab["reporter"]
            labels["partner"][c["partner"]] = lab["partner"]
            key = (c["time"], c["reporter"], c["partner"], c["product"])
            if c["indicators"] in cells.setdefault(key, {}):
                raise RuntimeError(f"Eurostat CN8: duplicate cell {key} {c['indicators']}")
            cells[key][c["indicators"]] = v
    out = []
    for (yr, rep, par, prod), v in cells.items():
        m = meta[prod]
        flags = list(m.get("flags") or [])
        if any(LIST_DELIMITER.strip() in f for f in flags):
            raise RuntimeError(f"Eurostat CN8: a flag of {prod} contains ';' (the CSV list delimiter)")
        out.append({
            "year": yr, "reporter_code": rep, "reporter": labels["reporter"][rep],
            "partner_code": par, "partner": labels["partner"][par],
            "partner_is_group": "false" if (len(par) == 2 and par.isalpha()) else "true",
            "cn8": prod, "cn8_label": m["label"], "product_class": m["class"], "tier": m["tier"],
            "flags": flags,
            "value_eur": _number(v.get("VALUE_IN_EUROS")), "quantity_kg": _kg(v.get("QUANTITY_IN_100KG")),
        })
    reps = {r["reporter_code"] for r in out}
    if len(reps) < min_reporters:
        raise RuntimeError(f"Eurostat CN8: rows for only {len(reps)} reporters (expected {min_reporters})")
    if min_reporters and str(d["last_year"]) not in {r["year"] for r in out}:
        raise RuntimeError(f"Eurostat CN8: no rows for {d['last_year']}")
    out.sort(key=lambda x: (x["year"], x["reporter_code"], x["cn8"], x["partner_code"]))
    return out
