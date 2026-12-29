"""Export an engram SQLite store to RDF using the Engram Ontology.

The exporter opens the database read-only and never writes to it. It accepts any
SQLite database whose tables are a subset or superset of the generic schema
described in tools/README.md; missing tables and columns are skipped.

Only structural memory data is exported. Free-text columns that may hold
private content (event summaries, feedback notes, source references) are left
out unless --include-text is given.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from decimal import Decimal
from pathlib import Path
from urllib.parse import quote

from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import OWL, PROV, RDF, RDFS, SKOS, XSD

from . import ENG

E = Namespace(ENG)
DEFAULT_BASE = "https://kairose-master.github.io/engram-ontology/data/"

STATUS_MAP = {
    "candidate": E.candidate,
    "active": E.active,
    "archived": E.archived,
    "suppressed": E.archived,
    "retired": E.archived,
}
MAPPING_KIND = {
    "same": (E.same, SKOS.exactMatch),
    "renamed": (E.renamed, SKOS.exactMatch),
    "split_into": (E.splitInto, SKOS.narrowMatch),
    "merged_into": (E.mergedInto, SKOS.broadMatch),
    "deprecated": (E.deprecated, None),
}
VERDICTS = {"confirm", "contradict", "refine", "retire", "reactivate"}
TRIGGERS = {
    "retrieval": E.triggerRetrieval,
    "cron": E.triggerScheduled,
    "scheduled": E.triggerScheduled,
    "split": E.triggerSplit,
    "merge": E.triggerMerge,
    "revert": E.triggerReversal,
}
OUTCOMES = {"migrated": E.migrated, "review": E.review, "unchanged": E.unchanged}
EXTERNAL_SOURCES = {"client_company", "mcp_agent", "external"}


class Store:
    def __init__(self, path):
        uri = Path(path).resolve().as_uri() + "?mode=ro"
        self.con = sqlite3.connect(uri, uri=True)
        self.con.row_factory = sqlite3.Row
        self.tables = {
            r[0] for r in self.con.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }

    def columns(self, table):
        return {r[1] for r in self.con.execute(f"PRAGMA table_info({table})")}

    def rows(self, table):
        if table not in self.tables:
            return []
        return [dict(r) for r in self.con.execute(f"SELECT * FROM {table}")]


def _iri(base, kind, *parts):
    return URIRef(base + kind + "/" + "/".join(quote(str(p), safe="") for p in parts))


def _dt(value):
    if value in (None, ""):
        return None
    return Literal(str(value), datatype=XSD.dateTime)


def _dec(value):
    if value is None:
        return None
    return Literal(Decimal(str(value)), datatype=XSD.decimal)


def export(db_path, base=DEFAULT_BASE, include_text=False) -> Graph:
    st = Store(db_path)
    g = Graph()
    g.bind("eng", E)
    g.bind("prov", PROV)
    g.bind("skos", SKOS)
    # The shared unclassified concept lives in the vocabulary; declare its types
    # so exported data can be validated on its own.
    g.add((E.unclassified, RDF.type, E.UnclassifiedConcept))
    g.add((E.unclassified, RDF.type, SKOS.Concept))
    g.add((E.unclassified, SKOS.prefLabel, Literal("unclassified", lang="en")))

    def tenant(tid):
        t = _iri(base, "tenant", tid)
        g.add((t, RDF.type, E.Tenant))
        return t

    for r in st.rows("tenants"):
        t = tenant(r["tenant_id"])
        if r.get("name"):
            g.add((t, RDFS.label, Literal(r["name"])))

    # Concept scheme versions
    versions = st.rows("ontology_versions")
    versions.sort(key=lambda r: (r.get("created_at") or "", r["version"]))
    prev = None
    for r in versions:
        v = _iri(base, "scheme", r["version"])
        g.add((v, RDF.type, E.ConceptSchemeVersion))
        g.add((v, OWL.versionInfo, Literal(r["version"])))
        if r.get("status"):
            g.add((v, E.schemeStatus, Literal(r["status"])))
        if prev is not None:
            g.add((v, PROV.wasRevisionOf, prev))
        prev = v

    def scheme(ver):
        return _iri(base, "scheme", ver)

    def concept(cid, ver):
        if cid == "unclassified":
            return E.unclassified
        return _iri(base, "concept", ver or "unversioned", cid)

    # Concepts
    for r in st.rows("ontology_nodes"):
        cid = r["node_id"]
        ver = r.get("ontology_version")
        c = concept(cid, ver)
        if cid == "unclassified":
            g.add((c, RDF.type, E.UnclassifiedConcept))
        else:
            g.add((c, RDF.type, E.Concept))
        g.add((c, SKOS.prefLabel, Literal(r.get("label") or cid)))
        if ver:
            g.add((c, SKOS.inScheme, scheme(ver)))
        if r.get("deprecated_in"):
            g.add((c, E.deprecatedIn, scheme(r["deprecated_in"])))

    # Raw events
    for r in st.rows("events"):
        ev = _iri(base, "event", r["event_id"])
        g.add((ev, RDF.type, E.RawEvent))
        g.add((ev, E.immutable, Literal(True)))
        if r.get("tenant_id"):
            g.add((ev, E.tenant, tenant(r["tenant_id"])))
        if r.get("activity"):
            g.add((ev, E.activityType, Literal(r["activity"])))
        ts = _dt(r.get("ts"))
        if ts is not None:
            g.add((ev, PROV.generatedAtTime, ts))
        if include_text and r.get("summary"):
            g.add((ev, E.summary, Literal(r["summary"])))

    # Event labels (capture-time labeling, relabeling history)
    for r in st.rows("event_labels"):
        lab = _iri(base, "label", r["label_id"])
        g.add((lab, RDF.type, E.EventLabel))
        g.add((lab, E.labelOf, _iri(base, "event", r["event_id"])))
        g.add((lab, E.labeledWith, concept(r["concept_id"], r.get("ontology_version"))))
        if r.get("ontology_version"):
            g.add((lab, E.inSchemeVersion, scheme(r["ontology_version"])))
        for col, prop in (("facet", E.facet), ("labeler", E.labeler)):
            if r.get(col):
                g.add((lab, prop, Literal(r[col])))
        conf = _dec(r.get("confidence"))
        if conf is not None:
            g.add((lab, E.confidence, conf))
        if r.get("supersedes") is not None:
            g.add((lab, E.supersedes, _iri(base, "label", r["supersedes"])))

    # Engrams
    evidence = {}
    for r in st.rows("engram_evidence"):
        evidence.setdefault(r["engram_id"], set()).add(r["event_id"])
    gates = {}
    for r in st.rows("engrams"):
        en = _iri(base, "engram", r["engram_id"])
        g.add((en, RDF.type, E.Engram))
        if r.get("tenant_id"):
            g.add((en, E.tenant, tenant(r["tenant_id"])))
        s = _dec(r.get("strength"))
        if s is not None:
            g.add((en, E.strength, s))
        status = STATUS_MAP.get(r.get("status"))
        if status is not None:
            g.add((en, E.status, status))
        if include_text:
            if r.get("rule_content"):
                g.add((en, E.content, Literal(r["rule_content"])))
            if r.get("trigger_context"):
                g.add((en, E.triggerContext, Literal(r["trigger_context"])))
        for col, prop in (("activation", E.activation), ("stability_days", E.stabilityDays)):
            d = _dec(r.get(col))
            if d is not None:
                g.add((en, prop, d))
        lr = _dt(r.get("last_reactivated"))
        if lr is not None:
            g.add((en, E.lastRetrieved, lr))
        lw = _dt(r.get("labile_until"))
        if lw is not None:
            g.add((en, E.reconsolidationWindowEnd, lw))
        if r.get("supersedes"):
            g.add((en, E.supersedes, _iri(base, "engram", r["supersedes"])))
        for evid in sorted(evidence.get(r["engram_id"], ())):
            g.add((en, PROV.wasDerivedFrom, _iri(base, "event", evid)))
            g.add((en, E.hasEvidence, _iri(base, "event", evid)))
        if r.get("promoted_by"):
            gates[r["engram_id"]] = r["promoted_by"]

    for r in st.rows("engram_members"):
        gist = _iri(base, "engram", r["gist_engram_id"])
        g.add((gist, RDF.type, E.GistEngram))
        g.add((gist, E.hasMemberEngram, _iri(base, "engram", r["member_engram_id"])))

    # Evaluations and evaluation gates
    evals = {}
    for r in st.rows("evaluations"):
        ev = _iri(base, "evaluation", r["evaluation_id"])
        evals[r["evaluation_id"]] = ev
        g.add((ev, RDF.type, E.Evaluation))
        g.add((ev, E.evaluationOf, _iri(base, "engram", r["engram_id"])))
        g.add((ev, E.evaluationPassed, Literal(bool(r.get("passed")))))
        if r.get("metric"):
            g.add((ev, E.metric, Literal(r["metric"])))
        for col, prop in (("baseline_value", E.baselineValue), ("treatment_value", E.treatmentValue)):
            d = _dec(r.get(col))
            if d is not None:
                g.add((ev, prop, d))
    for engram_id, evaluation_id in gates.items():
        gate = _iri(base, "gate", engram_id, evaluation_id)
        en = _iri(base, "engram", engram_id)
        g.add((gate, RDF.type, E.EvalGate))
        g.add((gate, E.gateSubject, en))
        g.add((gate, E.gateDecision, E.promoted))
        if evaluation_id in evals:
            g.add((gate, E.usedEvaluation, evals[evaluation_id]))
        g.add((en, E.promotedBy, gate))

    # Concept bindings
    for r in st.rows("engram_concepts"):
        b = _iri(base, "binding", r["binding_id"])
        g.add((b, RDF.type, E.ConceptBinding))
        g.add((b, E.bindingOf, _iri(base, "engram", r["engram_id"])))
        g.add((b, E.boundConcept, concept(r["concept_id"], r.get("ontology_version"))))
        if r.get("ontology_version"):
            g.add((b, E.inSchemeVersion, scheme(r["ontology_version"])))
        if r.get("supersedes") is not None:
            g.add((b, E.supersedes, _iri(base, "binding", r["supersedes"])))

    # Concept mappings between scheme versions
    for r in st.rows("ontology_migrations"):
        m = _iri(base, "mapping", r["migration_id"])
        kind, rel = MAPPING_KIND.get(r.get("mapping"), (None, None))
        src = concept(r["old_concept"], r["from_version"])
        g.add((m, RDF.type, E.ConceptMapping))
        # The mapping table records no author; attribute mappings to the store
        # that holds them, and keep any note as provenance text.
        g.add((m, PROV.wasAttributedTo, _iri(base, "agent", "store")))
        g.add((_iri(base, "agent", "store"), RDF.type, PROV.SoftwareAgent))
        if include_text and r.get("note"):
            g.add((m, RDFS.comment, Literal(r["note"])))
        g.add((m, E.mappingSource, src))
        g.add((m, E.sourceSchemeVersion, scheme(r["from_version"])))
        g.add((m, E.targetSchemeVersion, scheme(r["to_version"])))
        if kind is not None:
            g.add((m, E.mappingKind, kind))
        if r.get("new_concept") and r.get("mapping") != "deprecated":
            tgt = concept(r["new_concept"], r["to_version"])
            g.add((m, E.mappingTarget, tgt))
            if rel is not None:
                g.add((m, E.skosMappingRelation, rel))
                g.add((src, rel, tgt))

    # Migrations (lazy migration log)
    for r in st.rows("migration_log"):
        if r.get("target_kind") != "engram":
            continue
        lm = _iri(base, "migration", r["migration_log_id"])
        g.add((lm, RDF.type, E.MigrationReversal if r.get("trigger") == "revert" else E.LazyMigration))
        trig = TRIGGERS.get(r.get("trigger"))
        if trig is not None:
            g.add((lm, E.migrationTrigger, trig))
        out = OUTCOMES.get(r.get("outcome"))
        if out is not None:
            g.add((lm, E.migrationOutcome, out))
        if r.get("old_binding_id") is not None:
            g.add((lm, E.migratedBinding, _iri(base, "binding", r["old_binding_id"])))
        if r.get("new_binding_id") is not None:
            g.add((lm, E.resultingBinding, _iri(base, "binding", r["new_binding_id"])))
        ids = (r.get("mapping_ids") or "").strip("[] ")
        for mid in [x.strip().strip('"') for x in ids.split(",") if x.strip()]:
            g.add((lm, E.usedMapping, _iri(base, "mapping", mid)))
        ts = _dt(r.get("ts"))
        if ts is not None:
            g.add((lm, PROV.startedAtTime, ts))

    # Feedback
    for r in st.rows("feedback"):
        fb = _iri(base, "feedback", r["feedback_id"])
        g.add((fb, RDF.type, E.Feedback))
        if r.get("tenant_id"):
            g.add((fb, E.tenant, tenant(r["tenant_id"])))
        if r.get("engram_id"):
            g.add((fb, E.feedbackAbout, _iri(base, "engram", r["engram_id"])))
        if r.get("verdict") in VERDICTS:
            g.add((fb, E.feedbackVerdict, E[r["verdict"]]))
        external = r.get("source") in EXTERNAL_SOURCES
        g.add((fb, E.trustLevel, E.untrustedData if external else E.operatorData))
        g.add((fb, E.applied, Literal(bool(r.get("applied")))))
        if include_text and r.get("note"):
            g.add((fb, E.feedbackNote, Literal(r["note"])))
        ts = _dt(r.get("ts"))
        if ts is not None:
            g.add((fb, PROV.generatedAtTime, ts))

    # Receipts, if the store keeps them
    for r in st.rows("receipts"):
        rc = _iri(base, "receipt", r["receipt_id"])
        g.add((rc, RDF.type, E.Receipt))
        if r.get("feedback_id"):
            g.add((rc, E.receiptFor, _iri(base, "feedback", r["feedback_id"])))
        for col, prop in (
            ("request_digest", E.requestDigest),
            ("signature_algorithm", E.signatureAlgorithm),
            ("signature", E.signatureValue),
            ("outcome", E.receiptOutcome),
        ):
            if r.get(col):
                g.add((rc, prop, Literal(str(r[col]))))
        if r.get("issuer"):
            issuer = _iri(base, "agent", r["issuer"])
            g.add((issuer, RDF.type, PROV.SoftwareAgent))
            g.add((rc, PROV.wasAttributedTo, issuer))
    return g


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("db", help="SQLite database (opened read-only)")
    ap.add_argument("-o", "--out", help="output Turtle file (default: stdout)")
    ap.add_argument("--base", default=DEFAULT_BASE, help="base IRI for exported resources")
    ap.add_argument("--include-text", action="store_true", help="also export free-text columns")
    args = ap.parse_args(argv)
    g = export(args.db, args.base, args.include_text)
    text = g.serialize(format="turtle")
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
