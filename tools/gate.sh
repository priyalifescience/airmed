#!/usr/bin/env bash
# Airmid release gate (ADS-1 section 10): G3 frictionless, G4 mlcroissant, G5 DCAT-AP SHACL, G6 JSON-LD, the release
# link check and a re-check of the G2/G7/G8 results in quality.json. Every check blocks: exit 0 only when all pass.
#
#   tools/gate.sh <dist> <venv folder or its python> <reports folder> [--jobs N] [--only G3,G4,G5,G6,links,reports]
#
#   <dist>     the release folder to check (catalog.json, croissant.json, dcat.jsonld ... already written)
#   <venv>     the gate environment with frictionless 5.21.0, mlcroissant 1.1.1, pyshacl 0.40.2, pyld 3.3.0 and
#              rdflib 7.6.0 (a venv folder, or the path of its python)
#   <reports>  where gate_report.json and the detail files go; must be outside <dist> (never published)
#
# Exit codes: 0 pass, 1 a check failed, 2 the gate could not run. Logic and details: tools/gate/run_gate.py.
set -euo pipefail
if [ "$#" -lt 3 ]; then
  sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//' >&2
  exit 2
fi
DIST=$1; VENV=$2; REPORTS=$3; shift 3
if [ -d "$VENV" ]; then PY="$VENV/bin/python"; else PY="$VENV"; fi
if [ ! -x "$PY" ]; then echo "gate: no python at $PY" >&2; exit 2; fi
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec "$PY" "$HERE/gate/run_gate.py" --dist "$DIST" --reports "$REPORTS" "$@"
