# Engram Ontology

An open vocabulary for **LLM agent memory**, built on W3C standards: [PROV-O](https://www.w3.org/TR/prov-o/) for provenance and [SKOS](https://www.w3.org/TR/skos-reference/) for concepts, with [SHACL](https://www.w3.org/TR/shacl/) shapes for validation.

[한국어 README](README.ko.md)

## Motivation

Agent memory systems usually store text snippets or extracted facts. Fewer of them record, in a shared and machine-readable way, *where* a memory came from, *how strongly* it is supported, *how* it changed after being used, and *which version* of a concept scheme its labels belong to.

The Engram Ontology describes these things with a small extension of existing standards:

- **Raw events** are kept as immutable, append-only provenance entities.
- **Engrams** are memory units derived from raw events. An engram carries a strength, a lifecycle status, and links to its evidence.
- **Consolidation, retrieval and reconsolidation** are provenance activities, so changes to memory have a recorded history.
- **Concepts** live in **versioned concept schemes**. Splits and merges between versions are recorded as **concept mappings** that use SKOS mapping relations and keep their own provenance.
- **Lazy migration** moves an engram's concept binding to a newer scheme version only when needed, for example when the engram is retrieved, and keeps the old binding.
- **Feedback** carries a trust level, and writes can be acknowledged with a signed **receipt**.
- **Evaluation gates** record why a candidate engram was promoted to active memory.

### Biological analogy and its limits

The name *engram* comes from memory research, where it refers to the physical trace that an experience leaves in the nervous system (see Josselyn and Tonegawa, "Memory engrams: Recalling the past and imagining the future", *Science*, 2020, [doi:10.1126/science.aaw4325](https://doi.org/10.1126/science.aaw4325)). Ideas such as consolidation, reconsolidation after retrieval, and gist formation inspired parts of this design.

The analogy has clear limits:

- A biological engram is a physical substrate. An engram in this vocabulary is a **record** that points to evidence. The vocabulary does not claim that software memory works like the brain.
- Neuroscience findings come from specific experimental settings. They are a source of design ideas here, not evidence that a particular software rule is correct.
- Unlike the brain, this design keeps the raw events unchanged and records every concept change as a mapping that can be reviewed and reverted.

## Namespace

```
https://kairose-master.github.io/engram-ontology/ns#
```

Prefix: `eng:`.

The namespace IRI is the GitHub Pages URL of this repository, where the [namespace document](https://kairose-master.github.io/engram-ontology/ns/) is published with one anchor per term (Turtle: [ns.ttl](https://kairose-master.github.io/engram-ontology/ns.ttl)). It is **not** a registered persistent identifier (for example at w3id.org), so the host may change before 1.0.

## Files

| Path | Content | License |
|---|---|---|
| `ontology/engram.ttl` | The vocabulary (OWL/RDFS) | CC BY 4.0 |
| `shapes/engram.shacl.ttl` | SHACL shapes | CC BY 4.0 |
| `examples/` | Synthetic examples in Turtle | CC BY 4.0 |
| `tools/` | SHACL validation, evidence checking and SQLite-to-RDF export | Apache-2.0 |
| `tests/` | pytest tests | Apache-2.0 |

## Core model

```mermaid
flowchart LR
  EV[eng:RawEvent<br/>immutable] -->|capture-time labeling| LB[eng:EventLabel]
  EV -->|prov:wasDerivedFrom| EN[eng:Engram]
  LB --> C1[skos:Concept in scheme v1]
  EN --> B1[eng:ConceptBinding @ v1]
  R[eng:Retrieval] -->|triggers| LM[eng:LazyMigration]
  LM -->|follows| MP[eng:ConceptMapping<br/>v1 to v2]
  LM --> B2[eng:ConceptBinding @ v2<br/>supersedes old binding]
  FB[eng:Feedback<br/>trust level] --> RC[eng:Receipt<br/>signed]
  G[eng:EvalGate] -->|promotes| EN
```

## Terms

### Classes

| Term | Superclass | Meaning |
|---|---|---|
| `eng:RawEvent` | `prov:Entity` | Immutable, append-only record of something that happened. |
| `eng:Engram` | `prov:Entity` | Memory unit derived from raw events, retrieved in a trigger context. |
| `eng:GistEngram` | `eng:Engram` | Summary engram over member engrams, for example after a merge. |
| `eng:EngramVersion` | `prov:Entity` | Snapshot of an engram before a reconsolidation rewrote it. |
| `eng:EventLabel` | `prov:Entity` | Label of a raw event, naming a concept of one scheme version. |
| `eng:ConceptBinding` | `prov:Entity` | Link between an engram and a concept of one scheme version. |
| `eng:CaptureLabeling` | `prov:Activity` | Labeling an event at capture time with the current scheme version. |
| `eng:Consolidation` | `prov:Activity` | Offline batch that stabilises memory. |
| `eng:Retrieval` | `prov:Activity` | Selecting engrams for a cue or task. |
| `eng:Reconsolidation` | `prov:Activity` | Updating an engram after retrieval, keeping the previous version. |
| `eng:LazyMigration` | `prov:Activity` | Moving a binding or label to a newer scheme version when needed. |
| `eng:MigrationReversal` | `prov:Activity` | Undoing a recorded migration by adding an earlier binding. |
| `eng:DerivationCheck` | `prov:Activity` | Checking a migration or rewrite against the raw events for drift. |
| `eng:EvalGate` | `prov:Activity` | Deciding whether a candidate engram is promoted. |
| `eng:Evaluation` | `prov:Entity` | Recorded test of an engram with a pass or fail result. |
| `eng:ConceptSchemeVersion` | `skos:ConceptScheme` | One version of the concept scheme. |
| `eng:Concept` | `skos:Concept` | Concept belonging to one scheme version. |
| `eng:UnclassifiedConcept` | `eng:Concept` | Placeholder for events that match no concept. |
| `eng:ConceptMapping` | `prov:Entity` | Reified mapping between concepts of two scheme versions. |
| `eng:ConceptChangeProposal` | `prov:Entity` | Proposed split or merge, applied only after approval. |
| `eng:ConceptCandidate` | `prov:Entity` | Proposed new concept, for example mined from unclassified events. |
| `eng:Feedback` | `prov:Entity` | Statement about an engram, with a trust level. |
| `eng:Receipt` | `prov:Entity` | Signed record of how the service handled a request. |
| `eng:Tenant` | `prov:Agent` | Owner of memory records. |

### Properties for memory state

| Term | Kind | Meaning |
|---|---|---|
| `eng:strength` | datatype (decimal, 0..1) | How well the engram is supported by evidence. |
| `eng:activation` | datatype (decimal) | Retrieval likelihood from frequency and recency of use. |
| `eng:stabilityDays` | datatype (decimal) | Half-life in days used for strength decay. |
| `eng:lastRetrieved` | datatype (dateTime) | Last retrieval time. |
| `eng:reconsolidationWindowEnd` | datatype (dateTime) | End of the period in which an engram is open to modification. |
| `eng:status` | object | `eng:candidate`, `eng:active` or `eng:archived`. |
| `eng:tenant` | object | Owning tenant. |
| `eng:triggerContext` | datatype (string) | Cue in which the engram should be retrieved. |
| `eng:content` | datatype (string) | Text carried by an engram, engram version, rejected claim or raw event. |
| `eng:immutable` | datatype (boolean) | Marks an append-only record. |
| `eng:hasEvidence` | object (sub-property of `prov:wasDerivedFrom`) | Raw event grounding an engram. |
| `eng:promotedBy` | object | Evaluation gate that promoted the engram. |
| `eng:salience` | datatype (decimal) | Salience of a tag on a raw event. |

### Properties for labels, concepts and migration

| Term | Meaning |
|---|---|
| `eng:labelOf`, `eng:hasLabel`, `eng:labeledWith` | Link labels to events and concepts. |
| `eng:bindingOf`, `eng:boundConcept` | Link bindings to engrams and concepts. |
| `eng:inSchemeVersion` | Scheme version under which a label or binding was made. |
| `eng:supersedes` | Newer label, binding or engram points to the one it replaces. |
| `eng:mappingSource`, `eng:mappingTarget` | Concepts linked by a mapping. |
| `eng:sourceSchemeVersion`, `eng:targetSchemeVersion` | The two scheme versions a mapping links. |
| `eng:mappingKind` | `eng:same`, `eng:renamed`, `eng:splitInto`, `eng:mergedInto`, `eng:deprecated`. |
| `eng:skosMappingRelation` | SKOS mapping property that expresses the mapping. |
| `eng:fromProposal` | Approved proposal that produced a mapping or scheme version. |
| `eng:migrationTrigger`, `eng:migrationOutcome` | Cause and result of a lazy migration. |
| `eng:migratedBinding`, `eng:resultingBinding`, `eng:usedMapping` | Bindings and mappings involved in a migration. |
| `eng:triggeredBy` | Activity that caused another activity. |
| `eng:deprecatedIn` | Scheme version in which a concept was deprecated. |
| `eng:schemeStatus` | `current` or `superseded`. |

How mapping kinds relate to SKOS:

| Mapping kind | SKOS triple |
|---|---|
| `eng:same`, `eng:renamed` | source `skos:exactMatch` target |
| `eng:splitInto` | source `skos:narrowMatch` target (each part is narrower than the whole) |
| `eng:mergedInto` | source `skos:broadMatch` target (the gist is broader than each part) |
| `eng:deprecated` | no target |

### Properties for feedback, receipts and gates

| Term | Meaning |
|---|---|
| `eng:feedbackAbout`, `eng:feedbackVerdict` | Engram and verdict of feedback (`eng:confirm`, `eng:contradict`, `eng:refine`, `eng:retire`, `eng:reactivate`). |
| `eng:trustLevel` | `eng:untrustedData`, `eng:reviewedData` or `eng:operatorData`. |
| `eng:applied` | Whether feedback has been applied. |
| `eng:receiptFor`, `eng:requestDigest`, `eng:signatureAlgorithm`, `eng:signatureValue`, `eng:receiptOutcome` | Receipt contents. |
| `eng:evaluationOf`, `eng:evaluationPassed`, `eng:metric`, `eng:baselineValue`, `eng:treatmentValue` | Evaluation contents. |
| `eng:gateSubject`, `eng:usedEvaluation`, `eng:gateDecision`, `eng:promotionPath` | Evaluation gate contents. |
| `eng:driftDetected`, `eng:checkedSubject` | Derivation check contents. |

### Evidence and rejected claims

| Term | Meaning |
|---|---|
| `eng:EvidenceSegment` | A passage of a raw event, modeled as a `prov:Entity` and an `oa:SpecificResource`. |
| `eng:EvidenceCheck` | A `prov:Activity` that checks a quote against its source. |
| `eng:RejectedClaim` | A `prov:Entity` kept with a rejection reason, never retrieved as memory. |
| `eng:hasEvidenceSegment` | Passage supporting an engram. |
| `eng:citedSegment` | Passage cited by a rejected claim, if any. |
| `eng:checkedSegment` | Segment examined by an evidence check. |
| `eng:verificationStatus`, `eng:VerificationStatus` | `eng:verbatim`, `eng:normalizedMatch`, `eng:notFound` or `eng:unchecked`. |
| `eng:rejectionReason`, `eng:RejectionReason` | `eng:evidenceNotFound`, `eng:sourceMissing`, `eng:schemaViolation`, `eng:conflictingClaim`, `eng:unresolvedReference` or another typed reason. |
| `eng:page`, `eng:line` | Optional 1-based page and starting line in the source. |

With [PROV-O](https://www.w3.org/TR/prov-o/), the engram keeps `prov:wasDerivedFrom` links to raw events, while a segment can record its quotation source with `prov:wasQuotedFrom`. The [Web Annotation Data Model](https://www.w3.org/TR/annotation-model/) (`oa:` is `http://www.w3.org/ns/oa#`) supplies `oa:hasSource` and `oa:hasSelector`. A text quote selector records `oa:exact` and can include `oa:prefix` and `oa:suffix`; a text position selector records 0-based Unicode code-point offsets with an inclusive `oa:start` and exclusive `oa:end`. Matching a quote locates it in the source; it does not establish that the quote entails the claim.

Every term in `ontology/engram.ttl` has an `rdfs:comment`, and the test suite checks this.

## SHACL shapes

`shapes/engram.shacl.ttl` checks, among other things:

- raw events are marked `eng:immutable true` and belong to a tenant;
- every engram is derived from at least one raw event, has a strength between 0 and 1, and has a valid status;
- an active engram records the evaluation gate that promoted it;
- labels and bindings use a concept from their own scheme version (the unclassified concept is exempt);
- every concept mapping links two different scheme versions, the target version is a revision of the source version, the mapping has provenance, and the SKOS mapping relation matches the mapping kind;
- a completed lazy migration records the mapping used and a resulting binding that supersedes the old one;
- untrusted feedback is not marked as applied;
- receipts are signed and name their issuer;
- an evaluation gate promotes only when it used a passed evaluation of the same engram;
- evidence segments identify one raw event and have a quote or position selector; an engram may omit segments, but cannot cite a segment marked `eng:notFound` or one from outside its derivation events;
- rejected claims belong to a tenant, have one reason and identify what was claimed; they cannot also be engrams.

Immutability over time cannot be checked from one RDF snapshot. The shapes require the explicit marker, and the store must enforce append-only behaviour, for example with database triggers that reject updates and deletes.

## Examples

All examples are **synthetic**.

- [`examples/support-agent.ttl`](examples/support-agent.ttl): a generic customer-support agent. It shows capture-time labeling (including an unclassified event and a concept candidate), engrams derived from events, evaluation-gated promotion, a split of "refund request" into two concepts with mappings, lazy migration on retrieval (one clean migration and one ambiguous split sent for review), reconsolidation with a kept version, and client feedback marked as untrusted data with a signed receipt.
- [`examples/coding-agent.ttl`](examples/coding-agent.ttl): a generic coding agent. It shows a merge of two concepts into a gist concept, a gist engram with member engrams, a scheduled lazy migration, and an archived engram.
- [`examples/evidence-grounding.ttl`](examples/evidence-grounding.ttl): verbatim and normalized evidence, a recorded check and claims retained with rejection reasons. The [SPARQL queries](examples/queries/) list citations and rejected claims and flag citations for review.

## Tools

See [tools/README.md](tools/README.md).

```bash
pip install -e ".[test]"
python -m engram_ontology validate examples/*.ttl
python -m engram_ontology check-evidence examples/evidence-grounding.ttl
python -m engram_ontology export path/to/store.db -o export.ttl
python -m pytest -q
```

## Related work

| Work | What it does | Relation to this vocabulary |
|---|---|---|
| [PROV-O](https://www.w3.org/TR/prov-o/) (W3C Recommendation) | Provenance of entities, activities and agents. | Reused directly: events and engrams are `prov:Entity`, memory processes are `prov:Activity`, revisions use `prov:wasRevisionOf`. |
| [SKOS](https://www.w3.org/TR/skos-reference/) (W3C Recommendation) | Concept schemes and mapping relations. | Reused directly: concepts, scheme versions, `skos:exactMatch`, `skos:broadMatch`, `skos:narrowMatch`. |
| [SHACL](https://www.w3.org/TR/shacl/) (W3C Recommendation) | Constraint language for RDF. | Used for the shapes in this repository. |
| [Session Graph](https://ceur-ws.org/Vol-4293/paper34.pdf) (Shimizu, CEUR-WS Vol-4293, paper 34) | A provenance-aware semantic memory layer for AI-assisted development that composes established standards, including PROV-O and SKOS, and retrieves with SPARQL. | Shares the approach of composing standards for agent memory. This vocabulary adds memory dynamics and concept versioning. |
| [DORY SKOS thesaurus of memory definitions](https://arxiv.org/abs/2612.26458) | A SKOS thesaurus that brings together definitions of memory for humans, organisations and agents. | A terminology resource. Terms of this vocabulary could be mapped to it. |
| [AgentO](https://agentic-patterns.github.io/) | An OWL ontology for agentic AI systems built on PROV-O, P-Plan and others, with a `Memory` class described as "past information for reasoning support". | Models memory as one class. This vocabulary describes the internal structure and lifecycle of memory records. |
| [Graphiti](https://github.com/getzep/graphiti) | A framework for building temporal knowledge graphs. | Describes itself as a framework for building temporal knowledge graphs. |
| [TrustGraph](https://github.com/trustgraph-ai/trustgraph) | Ontology-native AI infrastructure. | A possible host for this vocabulary. |

As far as we know, none of these models **memory strength, consolidation and reconsolidation, retrieval-triggered lazy migration, and concept mappings between ontology versions together**. That combination is the gap this vocabulary aims to fill. This comparison is based on the public descriptions linked above.

## Integrations (planned)

The following adapters are future work and are not implemented yet:

- **Graphiti**: export and import between Graphiti graphs and this vocabulary.
- **TrustGraph**: load the vocabulary and shapes into TrustGraph.
- **DORY mapping**: align terms of this vocabulary with the DORY thesaurus.

Suggestions and contributions are welcome. Please open an issue in this repository.

## License

This repository uses two licenses:

- **Ontology, shapes and examples** (`ontology/`, `shapes/`, `examples/`): [Creative Commons Attribution 4.0 International (CC BY 4.0)](LICENSE-CC-BY-4.0.txt). You may share and adapt them, including commercially, with attribution.
- **Code** (`tools/`, `tests/`, `.github/`): [Apache License 2.0](LICENSE).

Documentation files are covered by CC BY 4.0.

## Citation

See [CITATION.cff](CITATION.cff). Author: Jinwoo Jang (장진우), GitHub [Kairose-master](https://github.com/Kairose-master).

## Status

Version 0.2.0, a draft. Terms may change before 1.0.

## Engine

A reference implementation (SQLite store, consolidation, concept drift handling, stdio MCP server) lives in [`engine/`](engine/). Licensed under Apache-2.0.
