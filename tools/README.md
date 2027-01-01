# Tools

Command-line tools written in Python on top of [RDFLib](https://rdflib.readthedocs.io/) and [pySHACL](https://github.com/RDFLib/pySHACL).

## Install

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[test]"
```

## Validate

```bash
python -m engram_ontology validate examples/*.ttl
# or, without installing:
PYTHONPATH=tools python -m engram_ontology validate examples/support-agent.ttl
```

The validator loads `shapes/engram.shacl.ttl` and `ontology/engram.ttl` from the repository root. Exit code 0 means the data conforms.

## Check evidence

```bash
python -m engram_ontology check-evidence examples/evidence-grounding.ttl
```

The checker reads the RDF files as one graph. It compares each quote against its raw event's `eng:summary`, or `eng:content` if there is no summary. If a literal match fails, it tries Unicode NFC normalization, case folding and whitespace collapsing. A position selector paired with a quote must select the exact, unnormalized quote at its 0-based, end-exclusive offsets. A segment with only a position selector has no quote to check.

Run `validate` for structural constraints. `check-evidence` reports status or position mismatches and engrams citing a quote that was not found. These exit 1. A recorded `eng:unchecked` is reported without a status mismatch. Missing source text is reported without failing unless you pass `--strict-missing`. Neither command changes the data.

## Export SQLite to RDF

```bash
python -m engram_ontology export path/to/store.db -o export.ttl
python -m engram_ontology validate export.ttl
```

The database is opened read-only (`mode=ro`) and is never modified. By default, free-text columns (event summaries, engram content, trigger contexts, feedback notes, mapping notes) are **not** exported, so that an export of a real store does not leak private text. Pass `--include-text` to include them. `--base` sets the base IRI of exported resources.

### Generic input schema

The exporter reads the tables below when they exist. Missing tables and missing columns are skipped, so a store that implements only part of the schema can still be exported.

| Table | Columns used | Exported as |
|---|---|---|
| `tenants` | `tenant_id`, `name` | `eng:Tenant` |
| `events` | `event_id`, `tenant_id`, `activity`, `ts`, `summary` | `eng:RawEvent` with `eng:immutable true` |
| `event_labels` | `label_id`, `event_id`, `concept_id`, `ontology_version`, `facet`, `labeler`, `confidence`, `supersedes` | `eng:EventLabel` |
| `engrams` | `engram_id`, `tenant_id`, `strength`, `status`, `rule_content`, `trigger_context`, `activation`, `stability_days`, `last_reactivated`, `labile_until`, `promoted_by`, `supersedes` | `eng:Engram` |
| `engram_evidence` | `engram_id`, `event_id` | `prov:wasDerivedFrom`, `eng:hasEvidence` |
| `engram_members` | `gist_engram_id`, `member_engram_id` | `eng:GistEngram`, `eng:hasMemberEngram` |
| `evaluations` | `evaluation_id`, `engram_id`, `metric`, `baseline_value`, `treatment_value`, `passed` | `eng:Evaluation` |
| `engrams.promoted_by` + `evaluations` | | `eng:EvalGate` with decision `eng:promoted` |
| `ontology_versions` | `version`, `created_at`, `status` | `eng:ConceptSchemeVersion`; each version is linked to the previous one (by `created_at`) with `prov:wasRevisionOf` |
| `ontology_nodes` | `node_id`, `label`, `ontology_version`, `deprecated_in` | `eng:Concept`; `node_id = 'unclassified'` becomes `eng:unclassified` |
| `ontology_migrations` | `migration_id`, `from_version`, `to_version`, `old_concept`, `new_concept`, `mapping`, `note` | `eng:ConceptMapping` plus the SKOS mapping triple |
| `engram_concepts` | `binding_id`, `engram_id`, `concept_id`, `ontology_version`, `supersedes` | `eng:ConceptBinding` |
| `migration_log` | `migration_log_id`, `ts`, `trigger`, `target_kind`, `target_id`, `mapping_ids`, `outcome`, `old_binding_id`, `new_binding_id` | `eng:LazyMigration` (or `eng:MigrationReversal`) for `target_kind = 'engram'` |
| `feedback` | `feedback_id`, `tenant_id`, `engram_id`, `source`, `verdict`, `note`, `ts`, `applied` | `eng:Feedback`; sources `client_company`, `mcp_agent`, `external` get `eng:untrustedData` |
| `receipts` (optional) | `receipt_id`, `feedback_id`, `request_digest`, `signature_algorithm`, `signature`, `outcome`, `issuer` | `eng:Receipt` |

Status mapping: `candidate` and `active` are kept; `suppressed`, `retired` and `archived` become `eng:archived`.

Mapping kinds: `same` and `renamed` use `skos:exactMatch`, `split_into` uses `skos:narrowMatch` (the old concept has the new one as a narrower match), `merged_into` uses `skos:broadMatch`, and `deprecated` has no target.

Limits: the migration log does not record which retrieval triggered a migration, so exported migrations carry the trigger kind but no `eng:triggeredBy` link. The mapping table records no author, so exported mappings are attributed to the store itself. Concept scheme revisions are inferred from creation order.

## Tests

```bash
python -m pytest -q
```

The tests build a small synthetic SQLite store (`tests/synthetic_store.py`).
