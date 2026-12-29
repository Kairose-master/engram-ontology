"""Build a small SYNTHETIC engram SQLite store for tests.

The tables mirror the generic schema documented in tools/README.md. All rows
are invented; nothing comes from a real memory store.
"""

import sqlite3

SCHEMA = """
CREATE TABLE tenants (tenant_id TEXT PRIMARY KEY, name TEXT, kind TEXT, created_at TEXT);
CREATE TABLE events (event_id TEXT PRIMARY KEY, tenant_id TEXT, activity TEXT, ts TEXT,
  ts_quality TEXT, resource TEXT, case_id TEXT, round INTEGER, summary TEXT, source_ref TEXT);
CREATE TABLE engrams (engram_id TEXT PRIMARY KEY, tenant_id TEXT, scope TEXT, kind TEXT,
  priority TEXT, trigger_context TEXT, rule_content TEXT, strength REAL, status TEXT,
  created_at TEXT, last_reactivated TEXT, promoted_by TEXT, supersedes TEXT,
  activation REAL, stability_days REAL, labile_until TEXT);
CREATE TABLE engram_evidence (engram_id TEXT, event_id TEXT, relation TEXT);
CREATE TABLE engram_members (gist_engram_id TEXT, member_engram_id TEXT, proposal_id TEXT, ts TEXT);
CREATE TABLE event_labels (label_id INTEGER PRIMARY KEY, event_id TEXT, tenant_id TEXT,
  concept_id TEXT, ontology_version TEXT, facet TEXT, labeler TEXT, confidence REAL,
  supersedes INTEGER, ts TEXT, note TEXT);
CREATE TABLE ontology_versions (version TEXT PRIMARY KEY, created_at TEXT, note TEXT, status TEXT);
CREATE TABLE ontology_nodes (node_id TEXT PRIMARY KEY, tenant_id TEXT, class TEXT, label TEXT,
  props_json TEXT, ontology_version TEXT, deprecated_in TEXT);
CREATE TABLE ontology_migrations (migration_id INTEGER PRIMARY KEY, from_version TEXT,
  to_version TEXT, old_concept TEXT, new_concept TEXT, mapping TEXT, note TEXT);
CREATE TABLE engram_concepts (binding_id INTEGER PRIMARY KEY, engram_id TEXT, tenant_id TEXT,
  concept_id TEXT, ontology_version TEXT, relation TEXT, source TEXT, supersedes INTEGER,
  migration_id INTEGER, ts TEXT, note TEXT);
CREATE TABLE migration_log (migration_log_id INTEGER PRIMARY KEY, ts TEXT, trigger TEXT,
  tenant_id TEXT, target_kind TEXT, target_id TEXT, old_concept TEXT, old_version TEXT,
  new_concept TEXT, new_version TEXT, mapping_ids TEXT, mapping_kind TEXT, outcome TEXT,
  old_binding_id INTEGER, new_binding_id INTEGER);
CREATE TABLE feedback (feedback_id TEXT PRIMARY KEY, tenant_id TEXT, engram_id TEXT, source TEXT,
  verdict TEXT, note TEXT, replacement_rule TEXT, ts TEXT, applied INTEGER);
CREATE TABLE evaluations (evaluation_id TEXT PRIMARY KEY, tenant_id TEXT, engram_id TEXT,
  metric TEXT, baseline_value REAL, treatment_value REAL, passed INTEGER, ts TEXT, note TEXT);
CREATE TABLE receipts (receipt_id TEXT PRIMARY KEY, feedback_id TEXT, request_digest TEXT,
  signature_algorithm TEXT, signature TEXT, outcome TEXT, issuer TEXT);
"""


def build(path):
    con = sqlite3.connect(path)
    con.executescript(SCHEMA)
    con.executemany("INSERT INTO tenants VALUES (?,?,?,?)", [
        ("operator", "Synthetic operator", "owner", "2026-01-01T00:00:00Z"),
        ("client:demo", "Synthetic client", "client", "2026-01-01T00:00:00Z"),
    ])
    con.executemany("INSERT INTO ontology_versions VALUES (?,?,?,?)", [
        ("v1", "2026-01-01T00:00:00Z", None, "superseded"),
        ("v2", "2026-02-01T00:00:00Z", None, "current"),
    ])
    con.executemany("INSERT INTO ontology_nodes VALUES (?,?,?,?,?,?,?)", [
        ("topic:billing", "operator", "topic", "billing question", None, "v1", "v2"),
        ("topic:shipping", "operator", "topic", "shipping question", None, "v1", None),
        ("topic:invoice", "operator", "topic", "invoice question", None, "v2", None),
        ("topic:payment", "operator", "topic", "payment question", None, "v2", None),
        ("topic:shipping@v2", "operator", "topic", "shipping question", None, "v2", None),
    ])
    con.executemany("INSERT INTO events (event_id, tenant_id, activity, ts, summary) VALUES (?,?,?,?,?)", [
        ("e1", "operator", "ticket_resolved", "2026-01-05T10:00:00Z", "Synthetic invoice question"),
        ("e2", "operator", "ticket_resolved", "2026-01-06T10:00:00Z", "Synthetic payment question"),
        ("e3", "operator", "ticket_resolved", "2026-01-07T10:00:00Z", "Synthetic shipping question"),
        ("e4", "operator", "customer_message", "2026-01-08T10:00:00Z", "Synthetic unmatched message"),
    ])
    con.executemany(
        "INSERT INTO event_labels (label_id, event_id, tenant_id, concept_id, ontology_version, facet, labeler, confidence, supersedes, ts) VALUES (?,?,?,?,?,?,?,?,?,?)",
        [
            (1, "e1", "operator", "topic:billing", "v1", "topic", "capture_rule", 1.0, None, "2026-01-05T10:00:00Z"),
            (2, "e2", "operator", "topic:billing", "v1", "topic", "capture_rule", 1.0, None, "2026-01-06T10:00:00Z"),
            (3, "e3", "operator", "topic:shipping", "v1", "topic", "capture_rule", 1.0, None, "2026-01-07T10:00:00Z"),
            (4, "e4", "operator", "unclassified", "v1", "topic", "capture_rule", 1.0, None, "2026-01-08T10:00:00Z"),
            (5, "e1", "operator", "topic:invoice", "v2", "topic", "cron_relabel", 0.9, 1, "2026-02-02T03:00:00Z"),
        ],
    )
    con.executemany(
        "INSERT INTO engrams (engram_id, tenant_id, trigger_context, rule_content, strength, status, created_at, last_reactivated, promoted_by, activation, stability_days, labile_until) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        [
            ("m1", "operator", "billing question", "Synthetic rule one", 0.6, "active", "2026-01-09T00:00:00Z", "2026-02-03T09:00:00Z", "ev1", 0.2, 60.0, "2026-02-03T15:00:00Z"),
            ("m2", "operator", "shipping question", "Synthetic rule two", 0.5, "active", "2026-01-09T00:00:00Z", None, "ev2", None, None, None),
            ("m3", "operator", "new question", "Synthetic candidate", 0.3, "candidate", "2026-01-10T00:00:00Z", None, None, None, None, None),
            ("m4", "operator", "old question", "Synthetic retired rule", 0.1, "retired", "2026-01-10T00:00:00Z", None, None, None, None, None),
        ],
    )
    con.executemany("INSERT INTO engram_evidence VALUES (?,?,?)", [
        ("m1", "e1", "supports"), ("m1", "e2", "supports"), ("m2", "e3", "supports"),
        ("m3", "e4", "supports"), ("m4", "e3", "contradicts"),
    ])
    con.executemany("INSERT INTO evaluations VALUES (?,?,?,?,?,?,?,?,?)", [
        ("ev1", "operator", "m1", "synthetic metric", 0.5, 0.7, 1, "2026-01-11T00:00:00Z", None),
        ("ev2", "operator", "m2", "synthetic metric", 0.5, 0.6, 1, "2026-01-11T00:00:00Z", None),
    ])
    con.executemany("INSERT INTO ontology_migrations VALUES (?,?,?,?,?,?,?)", [
        (1, "v1", "v2", "topic:billing", "topic:invoice", "split_into", None),
        (2, "v1", "v2", "topic:billing", "topic:payment", "split_into", None),
        (3, "v1", "v2", "topic:shipping", "topic:shipping@v2", "same", None),
    ])
    con.executemany(
        "INSERT INTO engram_concepts (binding_id, engram_id, tenant_id, concept_id, ontology_version, relation, source, supersedes, migration_id, ts) VALUES (?,?,?,?,?,?,?,?,?,?)",
        [
            (1, "m1", "operator", "topic:billing", "v1", "about", "capture", None, None, "2026-01-09T00:00:00Z"),
            (2, "m2", "operator", "topic:shipping", "v1", "about", "capture", None, None, "2026-01-09T00:00:00Z"),
            (3, "m2", "operator", "topic:shipping@v2", "v2", "about", "lazy_migration", 2, 3, "2026-02-03T09:00:01Z"),
        ],
    )
    con.executemany(
        "INSERT INTO migration_log (migration_log_id, ts, trigger, tenant_id, target_kind, target_id, old_concept, old_version, new_concept, new_version, mapping_ids, mapping_kind, outcome, old_binding_id, new_binding_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [
            (1, "2026-02-03T09:00:01Z", "retrieval", "operator", "engram", "m2", "topic:shipping", "v1", "topic:shipping@v2", "v2", "[3]", "same", "unchanged", 2, 3),
            (2, "2026-02-03T09:00:01Z", "retrieval", "operator", "engram", "m1", "topic:billing", "v1", None, "v2", "[1, 2]", "split_into", "review", 1, None),
        ],
    )
    con.executemany("INSERT INTO feedback VALUES (?,?,?,?,?,?,?,?,?)", [
        ("f1", "client:demo", "m1", "client_company", "refine", "Synthetic client note", None, "2026-02-04T00:00:00Z", 0),
        ("f2", "operator", "m2", "user", "confirm", None, None, "2026-02-04T00:00:00Z", 1),
    ])
    con.executemany("INSERT INTO receipts VALUES (?,?,?,?,?,?,?)", [
        ("r1", "f1", "sha256:synthetic", "Ed25519", "SYNTHETIC-PLACEHOLDER", "accepted", "memory-service"),
    ])
    con.commit()
    con.close()
    return path
