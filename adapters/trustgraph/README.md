# Engram Ontology on TrustGraph

Reproduce loading the Engram Ontology into TrustGraph and querying the sample
agent-memory records. See [TrustGraph issue #1484](https://github.com/trustgraph-ai/trustgraph/issues/1484)
and [tracking issue #3](https://github.com/Kairose-master/engram-ontology/issues/3).

## Prerequisites

- TrustGraph 3.2.x running locally via the official Docker Compose deployment
  ([TrustGraph quickstart](https://docs.trustgraph.ai/quickstart/)).
- `trustgraph-cli` 3.2.5 installed, with its `tg-*` commands on `PATH`.
- `TRUSTGRAPH_TOKEN` set to a valid API token.
- Python 3 with `rdflib` and `pyshacl` (e.g. `pip install -e ".[test]"`).

## Run

From the repository root:

```sh
TRUSTGRAPH_TOKEN=... bash adapters/trustgraph/run-engram-e2e.sh
```

1. Register the ontology with `tg-put-ontology -i engram ontology/engram.ttl`,
   check its status with `tg-list-ontologies`, then retrieve the round-trip Turtle
   with `tg-get-ontology`.
2. Load the ontology and the coding and support agent examples with
   `tg-load-knowledge`, using document IDs `urn:doc:engram-ontology`,
   `urn:doc:engram-coding-agent`, and `urn:doc:engram-support-agent`, respectively.
3. Run each SPARQL query in `queries/`.
4. Export the graph with `tg-graph-to-turtle`. Use `rdflib` to check that the
   round trip is isomorphic to the source ontology and the export is isomorphic
   to the union of the three source files. Validate the export with `pyshacl`
   against `shapes/engram.shacl.ttl`, with inference set to `none` as in
   `tools/engram_ontology/validate.py`.

## Queries and expected results

Observed on 2027-01-01 with TrustGraph 3.2.5 and `trustgraph-cli` 3.2.5. The
ontology was listed as ready with 34 classes, 69 properties, and 103/103 embedded.
The ontology round trip and graph export were isomorphic to their respective
sources, and the export conformed to the SHACL shapes.

| Query | What it asks | Observed result |
| --- | --- | --- |
| q0 | Triple count | 573 + 121 + 265 = 959 triples loaded |
| q1 | Which memories were reconsolidated, which retrieval triggered each reconsolidation, and which engram version preserves the previous content? | 1 row: `support#recon-delivery` on `support#engram-delivery`, triggered by `support#retrieval-delivery`, with previous version `support#engram-delivery-v0` |
| q2 | Which archived memories were contradicted by feedback, and what were the strength and trust level? | 1 row: `coding#engram-old-style`, strength `0.08`, feedback `coding#feedback-review`, trust level `eng:reviewedData` |
| q3 | How do concepts map between scheme versions? | 5 rows: 2 `mergedInto`, 1 `same`, 2 `splitInto` |
| q4 | Which gist memories link to member memories and their source raw events? | 2 rows |
| q5 | How many `owl:Class` resources from the vocabulary are in the graph? | 34 |

## Notes

- Repeated loads are idempotent: the same triples do not increase the count.
  Writes can take a few seconds to become visible to SPARQL, so the script waits
  before querying. Run against an empty default collection for the expected
  counts and export comparison.
- Separate `-C` collections keep data apart (for example, ontology in one and
  records in another). Separate `-i` document IDs within one collection all
  land in the same default graph.
- TrustGraph does not run SHACL in this flow; validation runs offline on the
  export. The flow does not need an LLM. The local test used Ollama
  `qwen2.5:3b` only to confirm the LLM endpoint.
- The script is licensed under Apache-2.0 like the other code; the queries are
  documentation.
