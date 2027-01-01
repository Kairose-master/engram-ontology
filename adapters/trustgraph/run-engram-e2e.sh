#!/usr/bin/env bash
# Reproduce the Engram Ontology end-to-end run on a local TrustGraph.
# Assumes a running TrustGraph (Docker Compose) reachable at $TRUSTGRAPH_URL
# (default http://localhost:8888/) and TRUSTGRAPH_TOKEN set to a valid API token.
# Requires: trustgraph-cli (tested with 3.2.5), python3 with rdflib and pyshacl.
#
# Usage: TRUSTGRAPH_TOKEN=... ./run-engram-e2e.sh [path-to-engram-ontology-checkout]
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
SRC="${1:-$ROOT}"
OUT="${OUT:-$HERE/out}"
mkdir -p "$OUT"
PY="${PY:-python3}"

echo "== 1. Register the vocabulary in ontology management"
tg-put-ontology -i engram "$SRC/ontology/engram.ttl"
sleep 5
tg-list-ontologies
tg-get-ontology -i engram -f turtle > "$OUT/engram.roundtrip.ttl"

echo "== 2. Load the vocabulary and the sample memory records into the knowledge graph"
tg-load-knowledge -i urn:doc:engram-ontology "$SRC/ontology/engram.ttl"
tg-load-knowledge -i urn:doc:engram-coding-agent "$SRC/examples/coding-agent.ttl"
tg-load-knowledge -i urn:doc:engram-support-agent "$SRC/examples/support-agent.ttl"
sleep 20   # writes become visible to queries asynchronously

echo "== 3. Run the example queries"
for q in "$HERE"/queries/*.rq; do
  echo "----- $(basename "$q")"
  tg-invoke-sparql-query -i "$q" | tee "$OUT/$(basename "$q" .rq).txt"
done

echo "== 4. Export the graph and compare it with the source files"
tg-graph-to-turtle -l 20000 > "$OUT/export-default.ttl"

echo "== 5. Check the round trip, the export and the SHACL shapes"
"$PY" - "$SRC" "$OUT" <<'PYEOF'
import sys
from rdflib import Graph
from rdflib.compare import to_isomorphic
from pyshacl import validate

src, out = sys.argv[1], sys.argv[2]
orig = Graph().parse(f"{src}/ontology/engram.ttl")
rt = Graph().parse(f"{out}/engram.roundtrip.ttl")
print("ontology round trip isomorphic:", to_isomorphic(orig) == to_isomorphic(rt),
      f"({len(orig)} vs {len(rt)} triples)")

local = Graph()
for f in ["ontology/engram.ttl", "examples/coding-agent.ttl", "examples/support-agent.ttl"]:
    local.parse(f"{src}/{f}")
exp = Graph().parse(f"{out}/export-default.ttl")
print("exported graph isomorphic to source files:", to_isomorphic(local) == to_isomorphic(exp),
      f"({len(local)} vs {len(exp)} triples)")

# Same settings as tools/engram_ontology/validate.py (inference none).
ok, _, text = validate(exp, shacl_graph=f"{src}/shapes/engram.shacl.ttl",
                       ont_graph=f"{src}/ontology/engram.ttl", inference="none", advanced=True)
print("SHACL conforms (exported graph):", ok)
if not ok:
    print(text)
PYEOF
