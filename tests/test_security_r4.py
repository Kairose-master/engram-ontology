"""Regression tests for R4: tenant isolation, the promotion gate and the single-writer CLI guard."""
import datetime
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ENGINE = Path(__file__).resolve().parents[1] / "engine"
sys.path.insert(0, str(ENGINE))

import bio_ext  # noqa: E402
import concept_ext  # noqa: E402
import engram  # noqa: E402
from tenant_guard import TenantBoundaryError, TenantConn  # noqa: E402

REF = datetime.datetime(2030, 1, 1, tzinfo=bio_ext.KST)
GUARD_VARS = ("ENGRAM_SINGLE_WRITER", "ENGRAM_ALLOW_DIRECT_CLI_WRITE")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in GUARD_VARS:
        monkeypatch.delenv(name, raising=False)


def run(db, *args, allow=True):
    """Run the CLI in a real process, the way an outside caller would."""
    cmd = [sys.executable, str(ENGINE / "engram.py"), "--db", str(db)]
    if allow:
        cmd.append("--allow-direct-write")
    return subprocess.run(cmd + [str(a) for a in args], capture_output=True, text=True, env=dict(os.environ))


def ok(db, *args, **kw):
    r = run(db, *args, **kw)
    assert r.returncode == 0, r.stderr
    return r.stdout


def refused(db, *args, **kw):
    """The command must fail cleanly and leave the database unchanged."""
    before = dump(db)
    r = run(db, *args, **kw)
    assert r.returncode != 0, r.stdout
    assert "refused" in r.stderr and "Traceback" not in r.stderr, r.stderr
    assert dump(db) == before
    return r.stderr


def dump(db):
    con = engram.connect(db)
    try:
        return list(con.iterdump())
    finally:
        con.close()


def sql(db, query, args=()):
    con = engram.connect(db)
    try:
        rows = [tuple(r) for r in con.execute(query, args).fetchall()]
        con.commit()
        return rows
    finally:
        con.close()


def add_engram(db, tenant, eid, rule="rule text", *extra):
    return ok(db, "add-engram", "--id", eid, "--tenant", tenant, "--scope", "shared", "--kind", "user_rule",
              "--trigger", "pay", "--rule", rule, *extra)


def events_file(path, *ids, **extra):
    data = {"events": [{"id": i, "activity": "user_correction", "ts": "2026-01-01T10:00:00+09:00",
                        "ts_quality": "message_timestamp", "summary": f"summary {i}", **extra} for i in ids]}
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.fixture
def db(tmp_path):
    db = tmp_path / "t.db"
    ok(db, "init")
    for t in ("A", "B"):
        ok(db, "add-tenant", t)
        ok(db, "ingest-events", events_file(tmp_path / f"{t}.json", f"ev-{t}"), "--tenant", t)
        add_engram(db, t, f"eng-{t}", f"{t}-secret rule")
        ok(db, "link", f"eng-{t}", f"ev-{t}", "--tenant", t)
    sql(db, "INSERT INTO engram_concepts(engram_id, tenant_id, concept_id, ontology_version, ts) VALUES ('eng-A','A','cls:X','v1','2026-01-01')")
    sql(db, "INSERT INTO engram_uses(engram_id, tenant_id, ts, kind) VALUES ('eng-A','A','2026-01-01T00:00:00+09:00','created')")
    return db


@pytest.fixture
def con(db):
    con = engram.connect(db)
    yield con
    con.close()


def status(db, eid):
    return sql(db, "SELECT status, promoted_by FROM engrams WHERE engram_id=?", (eid,))[0]


# ---------------------------------------------------------------- tenant isolation
HELPERS = [
    pytest.param(lambda c, **kw: concept_ext.current_bindings(c, "eng-A", **kw), id="current_bindings"),
    pytest.param(lambda c, **kw: concept_ext.evidence_events(c, "eng-A", **kw), id="evidence_events"),
    pytest.param(lambda c, **kw: bio_ext.activation(c, "eng-A", REF, **kw), id="activation"),
]


@pytest.mark.parametrize("helper", HELPERS)
def test_read_helpers_enforce_tenant(con, helper):
    assert helper(con, tenant_id="A")
    assert helper(TenantConn(con, "A"))
    for kw in ({}, {"tenant_id": None}, {"tenant_id": ""}, {"tenant_id": "B"}):
        with pytest.raises(TenantBoundaryError):
            helper(con, **kw)
    with pytest.raises(TenantBoundaryError):
        helper(TenantConn(con, "B"))
    with pytest.raises(TenantBoundaryError):
        helper(TenantConn(con, "B"), tenant_id="A")


def test_read_helpers_hide_mixed_rows(db, con):
    """Cross-tenant rows written before the fix must not leak through the owner's own engram."""
    con.execute("INSERT INTO engram_evidence(engram_id, event_id) VALUES ('eng-A','ev-B')")
    con.execute("INSERT INTO engram_concepts(engram_id, tenant_id, concept_id, ontology_version, ts) VALUES ('eng-A','B','cls:Y','v1','2026')")
    before = bio_ext.activation(con, "eng-A", REF, tenant_id="A")
    con.execute("INSERT INTO engram_uses(engram_id, tenant_id, ts, kind) VALUES ('eng-A','B','2029-12-31T00:00:00+09:00','confirm')")
    assert [e["event_id"] for e in concept_ext.evidence_events(con, "eng-A", tenant_id="A")] == ["ev-A"]
    assert [b["concept_id"] for b in concept_ext.current_bindings(con, "eng-A", tenant_id="A")] == ["cls:X"]
    assert bio_ext.activation(con, "eng-A", REF, tenant_id="A") == before


def test_tenant_conn_requires_known_tenant(db):
    for tenant in (None, "", "nobody"):
        with pytest.raises(TenantBoundaryError):
            TenantConn(engram.connect(db), tenant)
    assert issubclass(TenantBoundaryError, PermissionError)


def test_tenant_conn_rolls_back_on_error(db):
    with pytest.raises(RuntimeError):
        with TenantConn(engram.connect(db), "A") as c:
            c.execute("UPDATE engrams SET strength=0.9 WHERE engram_id='eng-A'")
            raise RuntimeError
    assert sql(db, "SELECT strength FROM engrams WHERE engram_id='eng-A'") == [(0.3,)]


@pytest.mark.parametrize("args", [
    ("link", "eng-A", "ev-B"),
    ("link", "eng-B", "ev-A"),
    ("feedback", "--engram", "eng-A", "--source", "user", "--verdict", "retire"),
    ("evaluate", "--engram", "eng-A", "--metric", "m", "--passed"),
    ("promote", "eng-A", "--evaluation", "x"),
    ("promote-check", "--engram", "eng-A", "--apply"),
    ("drift-check", "--engram", "eng-A"),
    ("label", "ev-A", "--concept", "unclassified"),
    ("query", "--share", "A"),
    ("retrieve", "--share", "A"),
    ("export-md", "--share", "A", "--out", os.devnull),
])
def test_cli_refuses_cross_tenant(db, args):
    refused(db, *args, "--tenant", "B")


def test_cmd_functions_raise_boundary_error(db):
    from types import SimpleNamespace as NS
    for call, a in [
        (engram.cmd_link, NS(engram="eng-A", event="ev-B", relation="supports")),
        (engram.cmd_evaluate, NS(engram="eng-A", metric="m", id=None, baseline=None, treatment=None, passed=True, note=None)),
        (engram.cmd_query, NS(share="A", task="", scope=None, k=8, include_candidates=True)),
        (engram.cmd_promote, NS(engram="eng-A", evaluation="x")),
    ]:
        a.db, a.tenant = str(db), "B"
        with pytest.raises(TenantBoundaryError):
            call(a)
        a.tenant = None
        with pytest.raises(TenantBoundaryError):
            call(a)


def test_reads_show_only_own_rows(db, tmp_path):
    out = ok(db, "query", "--tenant", "B", "--include-candidates", "--task", "pay")
    assert "eng-B" in out and "eng-A" not in out
    ok(db, "export-md", "--tenant", "B", "--include-candidates", "--out", tmp_path / "b.md")
    assert "A-secret" not in (tmp_path / "b.md").read_text(encoding="utf-8")
    ok(db, "export-ocel", "--tenant", "B", "--out", tmp_path / "b.ocel")
    assert [e["id"] for e in json.loads((tmp_path / "b.ocel").read_text(encoding="utf-8"))["events"]] == ["ev-B"]
    assert "engrams 1\n" in ok(db, "stats", "--tenant", "B")


def test_export_ocel_hides_foreign_object_relations(db, tmp_path):
    sql(db, "INSERT INTO objects VALUES ('obj-A','A','Item','x'), ('obj-A2','A','Item','x')")
    sql(db, "INSERT INTO object_object VALUES ('obj-A','obj-A2','part_of')")
    ok(db, "export-ocel", "--tenant", "B", "--out", tmp_path / "b.ocel")
    assert json.loads((tmp_path / "b.ocel").read_text(encoding="utf-8"))["object_relations"] == []


def test_decay_touches_only_own_engrams(db):
    ok(db, "decay", "--tenant", "B", "--at", "2030-01-01T00:00:00+09:00")
    strength = dict(sql(db, "SELECT engram_id, strength FROM engrams"))
    assert strength["eng-A"] == 0.3 and strength["eng-B"] < 0.3


def test_shared_tenant_is_readable_but_not_writable(db):
    ok(db, "add-tenant", "common", "--kind", "shared")
    add_engram(db, "common", "eng-common")
    for cmd in (("query", "--record-retrieval"), ("retrieve",)):
        assert "eng-common" in ok(db, *cmd, "--tenant", "B", "--share", "common", "--include-candidates")
    assert sql(db, "SELECT labile_until FROM engrams WHERE engram_id='eng-common'") == [(None,)]
    assert sql(db, "SELECT COUNT(*) FROM engram_uses WHERE engram_id='eng-common'") == [(0,)]


def test_add_engram_cannot_take_over_an_id(db):
    args = ("add-engram", "--id", "eng-A", "--scope", "s", "--kind", "k", "--trigger", "t", "--rule", "stolen")
    refused(db, *args, "--tenant", "B")
    refused(db, *args, "--tenant", "A")   # also not by its owner: evaluations refer to the old rule


def test_ingest_cannot_write_into_another_tenant(db, tmp_path):
    refused(db, "ingest-events", events_file(tmp_path / "x.json", "ev-new", tenant="A"), "--tenant", "B")
    refused(db, "ingest-events", events_file(tmp_path / "y.json", "ev-A"), "--tenant", "B")


def test_ontology_changes_stay_in_tenant(db):
    sql(db, "INSERT INTO ontology_nodes(node_id, tenant_id, class, label) VALUES ('cls:X','A','Class','X'), ('cls:Z','A','Class','Z')")
    refused(db, "ontology", "split", "propose", "--concept", "cls:X", "--tenant", "B")
    refused(db, "ontology", "merge", "propose", "--concepts", "cls:X,cls:Z", "--tenant", "B")
    proposal = json.loads(ok(db, "ontology", "merge", "propose", "--concepts", "cls:X,cls:Z", "--tenant", "A"))["proposal"]
    refused(db, "ontology", "merge", "approve", "--proposal", proposal, "--tenant", "B")
    ok(db, "ontology", "merge", "approve", "--proposal", proposal, "--gist", "gist-A", "--tenant", "A")
    assert sql(db, "SELECT tenant_id, status FROM engrams WHERE engram_id='gist-A'") == [("A", "candidate")]


# ---------------------------------------------------------------- promotion gate
def evaluate(db, tenant, eid, evid, *flags):
    ok(db, "evaluate", "--tenant", tenant, "--engram", eid, "--metric", "m", "--id", evid, *flags)


@pytest.mark.parametrize("value", ["active", "suppressed", "retired", "bogus"])
def test_add_engram_only_creates_candidates(db, value):
    assert "candidate" in refused(db, "add-engram", "--id", "new", "--tenant", "A", "--scope", "s", "--kind", "k",
                                  "--trigger", "t", "--rule", "r", "--strength", 1, "--status", value)


def test_promote_succeeds_when_all_conditions_hold(db):
    evaluate(db, "A", "eng-A", "good", "--passed")
    ok(db, "promote", "eng-A", "--evaluation", "good", "--tenant", "A")
    assert status(db, "eng-A") == ("active", "good")
    assert "not candidate" in refused(db, "promote", "eng-A", "--evaluation", "good", "--tenant", "A")


def test_promote_refuses_bad_evaluations(db):
    add_engram(db, "A", "eng-A2")
    evaluate(db, "B", "eng-B", "foreign", "--passed")
    evaluate(db, "A", "eng-A2", "other", "--passed")
    evaluate(db, "A", "eng-A", "failed")
    # A row an unpatched version could have written: B's evaluation pointing at A's engram.
    sql(db, "INSERT INTO evaluations(evaluation_id, tenant_id, engram_id, metric, passed, ts) VALUES ('forged','B','eng-A','m',1,'2026')")
    for evaluation in ("foreign", "forged", "other", "failed", "missing"):
        refused(db, "promote", "eng-A", "--evaluation", evaluation, "--tenant", "A")
    # The batch paths to 'active' use the same gate.
    for cmd in (("promote-check", "--apply", "--normal-confirms", 0, "--tenant", "A"), ("consolidate", "--tenant", "A"), ("consolidate",)):
        ok(db, *cmd)
        assert status(db, "eng-A") == ("candidate", None)


def test_promote_enforces_minimum_strength(db):
    add_engram(db, "A", "weak", "weak rule", "--strength", engram.PROMOTE_MIN_STRENGTH - 0.01)
    evaluate(db, "A", "weak", "ev-weak", "--passed")
    assert "strength" in refused(db, "promote", "weak", "--evaluation", "ev-weak", "--tenant", "A")


@pytest.mark.parametrize("value", ["suppressed", "retired"])
def test_promote_requires_candidate_status(db, value):
    evaluate(db, "A", "eng-A", "good", "--passed")
    sql(db, "UPDATE engrams SET status=? WHERE engram_id='eng-A'", (value,))
    refused(db, "promote", "eng-A", "--evaluation", "good", "--tenant", "A")


def test_batch_promotion_still_works(db):
    evaluate(db, "A", "eng-A", "good", "--passed")
    ok(db, "promote-check", "--normal-confirms", 0, "--tenant", "A", allow=False)
    assert status(db, "eng-A")[0] == "candidate"
    ok(db, "promote-check", "--apply", "--normal-confirms", 0, "--tenant", "A")
    assert status(db, "eng-A") == ("active", "good")


def test_consolidate_runs_for_all_tenants(db):
    evaluate(db, "A", "eng-A", "good", "--passed")
    sql(db, "UPDATE engrams SET strength=0.9")
    report = json.loads(ok(db, "consolidate"))
    assert report["promote"] == {"promoted": ["eng-A"], "still_candidate": ["eng-B"]}


# ---------------------------------------------------------------- single writer
MUTATING = [
    ("ingest-events", "missing.json"),
    ("add-engram", "--id", "n", "--scope", "s", "--kind", "k", "--trigger", "t", "--rule", "r"),
    ("link", "eng-A", "ev-A"),
    ("feedback", "--engram", "eng-A", "--source", "user", "--verdict", "confirm"),
    ("decay",),
    ("evaluate", "--engram", "eng-A", "--metric", "m"),
    ("promote", "eng-A", "--evaluation", "x"),
    ("consolidate",),
    ("migrate-v2",),
    ("promote-check", "--apply"),
    ("retrieve",),
    ("query", "--record-retrieval"),
]


@pytest.mark.parametrize("writer", ["mcp", None])
@pytest.mark.parametrize("args", MUTATING, ids=lambda a: a[0])
def test_guard_blocks_direct_writes(db, monkeypatch, args, writer):
    if writer:
        monkeypatch.setenv("ENGRAM_SINGLE_WRITER", writer)
    assert "mcp_server.py" in refused(db, *args, allow=False)


def test_guard_allows_authorized_writes(db, monkeypatch):
    monkeypatch.setenv("ENGRAM_SINGLE_WRITER", "mcp")
    decay = ("decay", "--tenant", "A")
    ok(db, *decay)                                                  # flag before the subcommand
    ok(db, *decay, "--allow-direct-write", allow=False)             # flag after it
    monkeypatch.setenv("ENGRAM_ALLOW_DIRECT_CLI_WRITE", "0")
    refused(db, *decay, allow=False)
    monkeypatch.setenv("ENGRAM_ALLOW_DIRECT_CLI_WRITE", "1")
    ok(db, *decay, allow=False)


def test_guard_leaves_reads_open(db, tmp_path, monkeypatch):
    monkeypatch.setenv("ENGRAM_SINGLE_WRITER", "mcp")
    for args in (("query", "--tenant", "A"), ("stats", "--tenant", "A"), ("labels", "--tenant", "A"), ("review", "--tenant", "A"),
                 ("export-md", "--tenant", "A", "--out", tmp_path / "o.md"), ("export-ocel", "--tenant", "A", "--out", tmp_path / "o.json"),
                 ("consolidate", "--dry-run"), ("migrate-cold", "--dry-run"), ("retrieve", "--dry-run", "--tenant", "A")):
        before = dump(db)
        ok(db, *args, allow=False)
        assert dump(db) == before


def test_mcp_server_still_writes(db, tmp_path, monkeypatch):
    pytest.importorskip("cryptography")
    pytest.importorskip("jsonschema")
    import mcp_server
    monkeypatch.setenv("ENGRAM_SINGLE_WRITER", "mcp")
    evaluate(db, "A", "eng-A", "good", "--passed")
    ok(db, "promote", "eng-A", "--evaluation", "good", "--tenant", "A")
    sql(db, "DROP TRIGGER engram_concepts_append_only_delete")
    sql(db, "DELETE FROM engram_concepts")
    sql(db, "INSERT INTO ontology_nodes(node_id, tenant_id, class, label) VALUES ('cls:X','A','Class','X')")
    sql(db, "INSERT INTO ontology_nodes(node_id, tenant_id, class, label) VALUES ('engram:eng-A','A','Engram','e')")
    sql(db, "INSERT INTO ontology_edges(tenant_id, src, rel, dst) VALUES ('A','engram:eng-A','prevents','cls:X')")
    ok(db, "init")   # restores the trigger
    ok(db, "ontology-version", "v2")

    keys = mcp_server.Keys(tmp_path / "keys")
    keys.init_dev("A")
    keys.add("bee", "B")
    gate = mcp_server.Gate(db, keys)

    def write(key, action, payload):
        return gate.write(action, {"envelope": mcp_server.CallerWrapper(keys, key).envelope(action, payload)})

    fine, data = write("owner", "record_event", {"activity": "note", "summary": "hello"})
    assert fine, data
    fine, data = write("owner", "activate_retrieval", {"task": "pay"})
    assert fine and data["data"]["retrieved"] == ["eng-A"] and data["data"]["migrations"], data
    fine, data = write("bee", "record_feedback", {"engram_id": "eng-A", "verdict": "retire", "note": "x"})
    assert not fine and data["error"]["code"] == "tenant_mismatch"
    # Evidence mixed across tenants is still refused, not silently filtered.
    sql(db, "INSERT INTO engram_evidence(engram_id, event_id) VALUES ('eng-A','ev-B')")
    fine, data = write("owner", "activate_retrieval", {"task": "pay"})
    assert not fine and data["error"]["code"] == "tenant_mismatch"
