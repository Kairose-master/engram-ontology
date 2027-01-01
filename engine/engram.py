#!/usr/bin/env python3
"""engram: SQLite engram store CLI.

Commands
  init                         create/upgrade schema
  ingest-events FILE           load OCEL-style JSON (events, objects, relations)
  add-engram ...               insert an engram (default status candidate)
  link EVIDENCE                link engram <-> event
  feedback ...                 record feedback and apply update rules
  decay                        apply time decay to strengths
  evaluate ...                 record an evaluation result (promotion gate)
  promote ENGRAM --evaluation ID   candidate -> active only if evaluation passed
  query --tenant T --scope S --task "..." [--k 8] [--include-candidates]
  export-md --tenant T --scope S --out FILE [--flat]
  export-ocel --tenant T --out FILE
  stats
Tenant isolation: every read/write is filtered by tenant_id. A tenant can also read
engrams of tenants listed with --share, but only tenants of kind 'shared' (never other clients).

Single writer: the MCP server (mcp_server.py) is the authorized writer. Commands here that change
memory are refused by default, and with ENGRAM_SINGLE_WRITER=mcp, unless an operator passes
--allow-direct-write or sets ENGRAM_ALLOW_DIRECT_CLI_WRITE=1. init and add-tenant stay open because
they set up the store before the server can run.
"""
import argparse, json, math, os, re, sqlite3, sys, datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bio_ext
import concept_ext
from tenant_guard import (PROMOTE_MIN_STRENGTH, PromotionRefused, TenantBoundaryError, TenantConn,
                          promote_engram, require_engram, require_event, require_object, resolve_tenant)

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB = os.path.join(HERE, "engrams.db")

# Update-rule parameters (design choices, to be tuned by experiment)
REINFORCE_RATE = 0.25      # confirm: s <- s + rate*(1-s)
CONTRADICT_FACTOR = 0.5    # contradict: s <- s*factor
SUPPRESS_BELOW = 0.15      # contradicted engram below this -> suppressed
DECAY_HALF_LIFE_DAYS = 60  # s <- s * 0.5^(days/half_life), floor at 0.05 for active
DECAY_FLOOR = 0.05

SECRET = re.compile(r"(gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_\-]{20,}|xox[baprs]-[A-Za-z0-9\-]+|AKIA[0-9A-Z]{16})")

def now():
    return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9))).isoformat(timespec="seconds")

def scrub(s):
    return SECRET.sub("[REDACTED_SECRET]", s) if isinstance(s, str) else s

def connect(db):
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con

def open_tenant(a):
    return TenantConn(connect(a.db), a.tenant)

def log(con, tenant, engram, action, detail=""):
    con.execute("INSERT INTO update_log(ts, tenant_id, engram_id, action, detail) VALUES (?,?,?,?,?)",
                (now(), tenant, engram, action, scrub(detail)))

V2_COLUMNS = {
    "events": [("captured_at", "TEXT")],
    "engrams": [("activation", "REAL"), ("stability_days", "REAL DEFAULT 60"), ("labile_until", "TEXT"),
                ("ontology_version", "TEXT DEFAULT 'v1'"), ("merged_into", "TEXT"), ("last_consolidated", "TEXT")],
    "ontology_nodes": [("ontology_version", "TEXT DEFAULT 'v1'"), ("deprecated_in", "TEXT")],
    "feedback": [("event_id", "TEXT")],
}

def migrate_columns(con):
    """v1 DB에 v2 열을 추가한다 (있으면 건너뜀)."""
    for t, cs in V2_COLUMNS.items():
        have = {r[1] for r in con.execute(f"PRAGMA table_info({t})")}
        for n, ty in cs:
            if n not in have:
                con.execute(f"ALTER TABLE {t} ADD COLUMN {n} {ty}")

def cmd_init(a):
    con = connect(a.db)
    with open(os.path.join(HERE, "schema.sql"), encoding="utf-8") as f:
        con.executescript(f.read())
    migrate_columns(con)
    con.execute("INSERT OR IGNORE INTO tenants(tenant_id, name, kind, created_at) VALUES (?,?,?,?)",
                ("default", "owner", "owner", now()))
    con.commit()
    print("initialized", a.db)

def cmd_add_tenant(a):
    con = connect(a.db)
    con.execute("INSERT OR IGNORE INTO tenants(tenant_id, name, kind, created_at) VALUES (?,?,?,?)", (a.tenant, a.name, a.kind, now()))
    con.commit(); print("tenant", a.tenant)

def payload_tenant(item, tenant):
    """The caller's tenant decides ownership. A payload may repeat it but not choose another."""
    if item.get("tenant", tenant) != tenant:
        raise TenantBoundaryError(f"payload item {item.get('id')} names another tenant than {tenant}")
    return tenant

def cmd_ingest_events(a):
    with open(a.file, encoding="utf-8") as f:
        data = json.load(f)
    n_e = n_o = n_r = 0
    with open_tenant(a) as con:
        t = con.tenant_id
        for o in data.get("objects", []):
            con.execute("INSERT OR IGNORE INTO objects(object_id, tenant_id, object_type, label) VALUES (?,?,?,?)",
                        (o["id"], payload_tenant(o, t), o["type"], scrub(o.get("label"))))
            require_object(con, o["id"])   # IGNORE may have kept another tenant's row
            n_o += 1
        for e in data.get("events", []):
            con.execute("""INSERT OR IGNORE INTO events(event_id, tenant_id, activity, ts, ts_quality, resource, case_id, round, summary, source_ref)
                           VALUES (?,?,?,?,?,?,?,?,?,?)""",
                        (e["id"], payload_tenant(e, t), e["activity"], e.get("ts"), e.get("ts_quality"), e.get("resource"),
                         e.get("case_id"), e.get("round"), scrub(e.get("summary")), e.get("source_ref")))
            require_event(con, e["id"])
            for rel in e.get("objects", []):
                require_object(con, rel["id"])
                con.execute("INSERT OR IGNORE INTO event_object(event_id, object_id, qualifier) VALUES (?,?,?)",
                            (e["id"], rel["id"], rel.get("qualifier", "related")))
                n_r += 1
            n_e += 1
        for r in data.get("object_relations", []):
            require_object(con, r["source"]); require_object(con, r["target"])
            con.execute("INSERT OR IGNORE INTO object_object(source_id, target_id, qualifier) VALUES (?,?,?)", (r["source"], r["target"], r["qualifier"]))
        # 포착 시 라벨링(schema-on-write): 통제 어휘로 라벨, 없으면 unclassified. 태그·시간 특징도 이때 기록.
        con.execute("INSERT OR IGNORE INTO ontology_versions(version, created_at, note, status) VALUES (?,?,?,?)",
                    ("v1", now(), "초기 온톨로지", "current"))
        for e in data.get("events", []):
            bio_ext.capture_event(con, e["id"], now, tenant_id=t)
        log(con, t, None, "ingest-events", f"{a.file}: events={n_e} objects={n_o} e2o={n_r}")
    print(f"ingested events={n_e} objects={n_o} relations={n_r}")

def cmd_add_engram(a):
    status = getattr(a, "status", None) or "candidate"
    if status != "candidate":
        sys.exit(f"add-engram refused: new engrams always start as 'candidate', not '{status}'. Use evaluate, then promote.")
    with open_tenant(a) as con:
        t = now()
        if a.supersedes:
            require_engram(con, a.supersedes)
        # No REPLACE: engram_id is unique across tenants, so replacing could take over another tenant's
        # engram or swap the rule under an evaluation that already passed.
        taken = con.execute("SELECT tenant_id FROM engrams WHERE engram_id=?", (a.id,)).fetchone()
        if taken and taken["tenant_id"] != con.tenant_id:
            raise TenantBoundaryError(f"engram id {a.id} is not available to tenant {con.tenant_id}")
        if taken:
            sys.exit(f"add-engram refused: {a.id} already exists. Use feedback --verdict refine to change it.")
        con.execute("""INSERT INTO engrams(engram_id, tenant_id, scope, kind, priority, trigger_context, rule_content, check_method,
                       strength, status, created_at, last_reactivated, supersedes, notes)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (a.id, con.tenant_id, a.scope, a.kind, a.priority, scrub(a.trigger), scrub(a.rule), a.check, a.strength, status, t, t, a.supersedes, a.notes))
        con.execute("INSERT INTO engram_versions(engram_id, ts, rule_content, strength, status, reason) VALUES (?,?,?,?,?,?)",
                    (a.id, t, scrub(a.rule), a.strength, status, "created"))
        log(con, con.tenant_id, a.id, "add-engram", status)
    print("engram", a.id, status)

def cmd_link(a):
    with open_tenant(a) as con:
        require_engram(con, a.engram); require_event(con, a.event)
        con.execute("INSERT OR IGNORE INTO engram_evidence(engram_id, event_id, relation) VALUES (?,?,?)", (a.engram, a.event, a.relation))
    print("linked", a.engram, a.event, a.relation)

def window_end(t):
    d = parse_iso(t)
    if not d:
        return None
    return (d + datetime.timedelta(hours=bio_ext.RECON_WINDOW_HOURS)).isoformat(timespec="seconds")

def window_open(row, t):
    lu = parse_iso(row["labile_until"]) if row["labile_until"] else None
    cur = parse_iso(t)
    return bool(lu and cur and cur <= lu)

def apply_feedback(con, fb):
    """Update rules. Returns action description."""
    tenant = resolve_tenant(con, fb.get("tenant_id"))
    row = require_engram(con, fb["engram_id"], tenant_id=tenant)
    s = row["strength"]; status = row["status"]; v = fb["verdict"]; t = fb["ts"]
    # snapshot before change
    con.execute("INSERT INTO engram_versions(engram_id, ts, rule_content, strength, status, reason) VALUES (?,?,?,?,?,?)",
                (row["engram_id"], t, row["rule_content"], s, status, f"before {v} from {fb['source']}"))
    if v == "confirm":
        s = s + REINFORCE_RATE * (1 - s)
        prev = parse_iso(row["last_reactivated"] or row["created_at"]); cur = parse_iso(t)
        if prev and cur and (cur - prev).total_seconds() >= 86400:
            # 간격 효과: 하루 이상 지나 다시 확인되면 안정성(반감기)을 늘린다
            st = min((row["stability_days"] or DECAY_HALF_LIFE_DAYS) * bio_ext.STABILITY_GAIN, bio_ext.STABILITY_MAX)
            con.execute("UPDATE engrams SET stability_days=? WHERE engram_id=? AND tenant_id=?", (st, row["engram_id"], tenant))
        con.execute("UPDATE engrams SET strength=?, confirm_count=confirm_count+1, last_reactivated=?, reactivation_count=reactivation_count+1 WHERE engram_id=? AND tenant_id=?",
                    (s, t, row["engram_id"], tenant))
        act = f"reinforced -> {s:.3f}"
    elif v == "reactivate":
        con.execute("UPDATE engrams SET last_reactivated=?, reactivation_count=reactivation_count+1, labile_until=? WHERE engram_id=? AND tenant_id=?",
                    (t, window_end(t), row["engram_id"], tenant))
        act = "reactivated (retrieved and used; reconsolidation window opened)"
    elif v == "contradict":
        s = s * CONTRADICT_FACTOR
        new_status = status
        if s < SUPPRESS_BELOW and status in ("active", "candidate"):
            new_status = "suppressed"
        ce = (row["counter_evidence"] + "\n" if row["counter_evidence"] else "") + f"[{t} {fb['source']}] {fb.get('note') or ''}"
        con.execute("""UPDATE engrams SET strength=?, status=?, contradict_count=contradict_count+1, reconsolidation_count=reconsolidation_count+1,
                       counter_evidence=?, labile_until=? WHERE engram_id=? AND tenant_id=?""", (s, new_status, scrub(ce), window_end(t), row["engram_id"], tenant))
        act = f"contradicted -> {s:.3f}, status {new_status} (reconsolidation window opened)"
    elif v == "refine" and not window_open(row, t) and fb["source"] != "user":
        # 재공고화 창 밖이고 사용자 수정이 아니면 바로 덮어쓰지 않고 대기열에 둔다. 다음 인출·반박으로 창이 열리면 consolidate가 적용한다.
        con.execute("""INSERT INTO pending_refinements(tenant_id, engram_id, feedback_id, replacement_rule, source, ts) VALUES (?,?,?,?,?,?)""",
                    (fb["tenant_id"], row["engram_id"], fb.get("feedback_id"), scrub(fb.get("replacement_rule") or row["rule_content"]), fb["source"], t))
        act = "refine queued (outside reconsolidation window)"
    elif v == "refine":
        # reconsolidation: rewrite content while labile; refined engram returns to candidate unless it was already active and the refiner is the user
        new_rule = fb.get("replacement_rule") or row["rule_content"]
        new_status = "active" if (status == "active" and fb["source"] == "user") else "candidate"
        con.execute("""UPDATE engrams SET rule_content=?, status=?, reconsolidation_count=reconsolidation_count+1, promoted_by=NULL WHERE engram_id=? AND tenant_id=?""",
                    (scrub(new_rule), new_status, row["engram_id"], tenant))
        act = f"reconsolidated (refined), status {new_status}"
    elif v == "retire":
        con.execute("UPDATE engrams SET status='retired' WHERE engram_id=? AND tenant_id=?", (row["engram_id"], tenant))
        act = "retired"
    else:
        act = f"unknown verdict {v}"
    log(con, fb["tenant_id"], fb["engram_id"], "feedback:" + v, act)
    return act

def cmd_feedback(a):
    fid = a.id or f"fb-{datetime.datetime.now().strftime('%Y%m%d%H%M%S%f')}"
    with open_tenant(a) as con:
        t = con.tenant_id
        require_engram(con, a.engram)
        fb = dict(feedback_id=fid, tenant_id=t, engram_id=a.engram, source=a.source, verdict=a.verdict,
                  note=a.note, replacement_rule=a.replacement, ts=a.ts or now())
        con.execute("""INSERT INTO feedback(feedback_id, tenant_id, engram_id, source, verdict, note, replacement_rule, ts, applied)
                       VALUES (?,?,?,?,?,?,?,?,0)""", (fid, t, a.engram, a.source, a.verdict, scrub(a.note), scrub(a.replacement), fb["ts"]))
        act = apply_feedback(con, fb)
        con.execute("UPDATE feedback SET applied=1 WHERE feedback_id=? AND tenant_id=?", (fid, t))
        bio_ext.refresh_time_features_feedback(con, t)
    print(fid, act)

def parse_iso(s):
    try:
        return datetime.datetime.fromisoformat(s)
    except Exception:
        return None

def cmd_decay(a):
    ref = parse_iso(a.at) if a.at else datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9)))
    n = 0
    with open_tenant(a) as con:
        for r in con.execute("SELECT * FROM engrams WHERE status IN ('active','candidate') AND tenant_id=?", (con.tenant_id,)).fetchall():
            last = parse_iso(r["last_reactivated"] or r["created_at"])
            if not last: continue
            days = max(0.0, (ref - last).total_seconds() / 86400)
            if days <= 0: continue
            s = r["strength"] * (0.5 ** (days / a.half_life))
            if r["priority"] == "critical":
                s = max(s, 0.5)   # critical user rules decay slowly and never below 0.5 unless contradicted
            else:
                s = max(s, DECAY_FLOOR)
            status = r["status"]
            if r["status"] == "active" and s <= DECAY_FLOOR and r["priority"] != "critical":
                status = "suppressed"
            con.execute("UPDATE engrams SET strength=?, status=? WHERE engram_id=? AND tenant_id=?", (s, status, r["engram_id"], con.tenant_id))
            n += 1
        log(con, con.tenant_id, None, "decay", f"updated {n}")
    print("decayed", n)

def cmd_evaluate(a):
    eid = a.id or f"eval-{datetime.datetime.now().strftime('%Y%m%d%H%M%S%f')}"
    with open_tenant(a) as con:
        require_engram(con, a.engram)
        con.execute("""INSERT INTO evaluations(evaluation_id, tenant_id, engram_id, metric, baseline_value, treatment_value, passed, ts, note)
                       VALUES (?,?,?,?,?,?,?,?,?)""", (eid, con.tenant_id, a.engram, a.metric, a.baseline, a.treatment, 1 if a.passed else 0, now(), a.note))
        log(con, con.tenant_id, a.engram, "evaluate", f"{eid} passed={a.passed}")
    print(eid)

def cmd_promote(a):
    try:
        with open_tenant(a) as con:
            promote_engram(con, a.engram, a.evaluation)
            log(con, con.tenant_id, a.engram, "promote", a.evaluation)
    except PromotionRefused as e:
        sys.exit(f"promotion refused: {e}")
    print("promoted", a.engram)

STOP = set("의 가 이 을 를 에 은 는 과 와 도 로 으로 하다 한다 있는 것 수 등 및".split())
def toks(s):
    return [w for w in re.findall(r"[A-Za-z0-9가-힣㉠-㉿ⓐ-ⓩ]+", s or "") if w not in STOP and len(w) > 1]

def visible_tenants(con, a):
    """The caller's tenant plus --share tenants. Only tenants of kind 'shared' can be shared."""
    ts = [resolve_tenant(con, a.tenant)]
    for x in (a.share or "").split(","):
        if not x or x in ts:
            continue
        if con.execute("SELECT 1 FROM tenants WHERE tenant_id=? AND kind='shared'", (x,)).fetchone() is None:
            raise TenantBoundaryError(f"tenant {x} is not a shared tenant")
        ts.append(x)
    return ts

def rank(con, a):
    ts = visible_tenants(con, a)
    q = set(toks(a.task))
    statuses = ("active", "candidate") if a.include_candidates else ("active",)
    rows = con.execute(f"SELECT * FROM engrams WHERE tenant_id IN ({','.join('?'*len(ts))}) AND status IN ({','.join('?'*len(statuses))})",
                       (*ts, *statuses)).fetchall()
    out = []
    for r in rows:
        if a.scope and r["scope"] not in (a.scope, "shared"):
            continue
        text = toks(r["trigger_context"] + " " + r["rule_content"])
        overlap = len(q & set(text)) / (len(q) ** 0.5) if q else 0
        pri = {"critical": 0.6, "high": 0.3}.get(r["priority"], 0)
        if getattr(a, "rank_by", "strength") == "activation" and r["activation"] is not None:
            base = 1 / (1 + math.exp(-r["activation"]))   # ACT-R 활성화를 0..1로 눌러 강도 자리에 사용
        else:
            base = r["strength"]
        score = 0.55 * base + 0.35 * min(overlap, 1.5) / 1.5 + pri
        out.append((score, r))
    out.sort(key=lambda x: (-x[0], x[1]["engram_id"]))
    return out[: a.k]

def cmd_query(a):
    with open_tenant(a) as con:
        res = rank(con, a)
        if getattr(a, "record_retrieval", False):
            t = now()
            for score, r in res:
                if r["tenant_id"] != con.tenant_id:
                    continue   # shared engrams are read-only
                con.execute("INSERT INTO engram_uses(engram_id, tenant_id, ts, kind, ref) VALUES (?,?,?,?,?)",
                            (r["engram_id"], con.tenant_id, t, "retrieved", scrub(a.task)[:200]))
                con.execute("UPDATE engrams SET labile_until=? WHERE engram_id=? AND tenant_id=?", (window_end(t), r["engram_id"], con.tenant_id))
    for score, r in res:
        print(f"{score:.3f}\t{r['engram_id']}\t{r['status']}\t{r['priority']}\ts={r['strength']:.2f}\t{r['rule_content'][:90]}")

PRIO_ORDER = {"critical": 0, "high": 1, "normal": 2}

def cmd_export_md(a):
    con = open_tenant(a)
    ts = visible_tenants(con, a)
    statuses = ("active", "candidate") if a.include_candidates else ("active",)
    rows = con.execute(f"SELECT * FROM engrams WHERE tenant_id IN ({','.join('?'*len(ts))}) AND status IN ({','.join('?'*len(statuses))})",
                       (*ts, *statuses)).fetchall()
    rows = [r for r in rows if not a.scope or r["scope"] in (a.scope, "shared")]
    rows.sort(key=lambda r: (PRIO_ORDER.get(r["priority"], 3), -r["strength"], r["engram_id"]))
    L = []
    if a.flat:
        L.append(f"# 작업 메모 ({a.scope or 'all'})\n")
        L.append("이전 작업에서 받은 지적과 교훈을 모은 메모다. 새 작업을 할 때 참고한다.\n")
        for r in rows:
            L.append(f"- {r['rule_content']}")
    else:
        L.append(f"# Engram 장기 메모리 — {a.scope or 'all'} (tenant: {', '.join(ts)})\n")
        L.append("이 파일은 engrams.db에서 내보낸 것이다. 직접 고치지 말고 DB를 고친 뒤 다시 내보낸다.\n")
        L.append("사용 규칙: 작업을 시작하기 전에 전체를 읽는다. 우선순위 critical > high > normal 순이다. 사용자 지시(critical)는 검수자 권고보다 우선한다. 각 항목의 '확인'은 납품 전에 스스로 점검한다. 이 메모리와 이번 작업의 사용자 지시가 충돌하면 이번 사용자 지시를 따르고 충돌을 보고한다.\n")
        cur = None
        for r in rows:
            if r["priority"] != cur:
                cur = r["priority"]; L.append(f"\n## 우선순위: {cur}\n")
            L.append(f"### {r['engram_id']} · {r['kind']} · 강도 {r['strength']:.2f} · 상태 {r['status']}")
            L.append(f"- 적용 상황: {r['trigger_context']}")
            L.append(f"- 규칙: {r['rule_content']}")
            if r["check_method"]:
                L.append(f"- 확인: {r['check_method']}")
            ev = con.execute("""SELECT ee.event_id FROM engram_evidence ee JOIN events e USING(event_id)
                                WHERE ee.engram_id=? AND e.tenant_id=? ORDER BY ee.event_id""", (r["engram_id"], r["tenant_id"])).fetchall()
            if ev:
                L.append(f"- 근거 이벤트: {', '.join(e['event_id'] for e in ev)}")
            if r["counter_evidence"]:
                L.append(f"- 반대 근거/주의: {r['counter_evidence']}")
            L.append("")
    txt = scrub("\n".join(L) + "\n")
    open(a.out, "w", encoding="utf-8").write(txt)
    print("wrote", a.out, "engrams:", len(rows))

def cmd_export_ocel(a):
    con = open_tenant(a)
    objs = [dict(id=o["object_id"], type=o["object_type"], label=o["label"]) for o in con.execute("SELECT * FROM objects WHERE tenant_id=?", (a.tenant,))]
    evs = []
    for e in con.execute("SELECT * FROM events WHERE tenant_id=? ORDER BY ts, event_id", (a.tenant,)):
        rels = [dict(id=r["object_id"], qualifier=r["qualifier"]) for r in con.execute(
            "SELECT eo.* FROM event_object eo JOIN objects o USING(object_id) WHERE eo.event_id=? AND o.tenant_id=?", (e["event_id"], a.tenant))]
        evs.append(dict(id=e["event_id"], activity=e["activity"], ts=e["ts"], ts_quality=e["ts_quality"], resource=e["resource"],
                        case_id=e["case_id"], round=e["round"], summary=e["summary"], source_ref=e["source_ref"], objects=rels))
    o2o = [dict(source=r["source_id"], target=r["target_id"], qualifier=r["qualifier"]) for r in con.execute(
        """SELECT oo.* FROM object_object oo JOIN objects s ON s.object_id=oo.source_id JOIN objects d ON d.object_id=oo.target_id
           WHERE s.tenant_id=? AND d.tenant_id=?""", (a.tenant, a.tenant))]
    json.dump(dict(format="OCEL-2.0-like JSON (events/objects/E2O/O2O with qualifiers)", objects=objs, events=evs, object_relations=o2o),
              open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("wrote", a.out, "events", len(evs), "objects", len(objs))

def cmd_stats(a):
    with open_tenant(a) as con:
        t = con.tenant_id
        print("tenant", t)
        joined = {"event_object": "event_object x JOIN events o USING(event_id)",
                  "engram_evidence": "engram_evidence x JOIN engrams o USING(engram_id)"}
        for name in ["events", "objects", "event_object", "engrams", "engram_evidence", "ontology_nodes", "ontology_edges", "feedback", "evaluations"]:
            print(name, con.execute(f"SELECT COUNT(*) FROM {joined.get(name, name + ' o')} WHERE o.tenant_id=?", (t,)).fetchone()[0])
        for r in con.execute("SELECT scope, status, COUNT(*) n FROM engrams WHERE tenant_id=? GROUP BY scope, status ORDER BY scope, status", (t,)):
            print(" ", r["scope"], r["status"], r["n"])
        for r in con.execute("SELECT activity, COUNT(*) n FROM events WHERE tenant_id=? GROUP BY activity ORDER BY n DESC", (t,)):
            print("  ev", r["activity"], r["n"])

# Commands that change stored memory -> when a given invocation actually writes.
ALWAYS = lambda a: True
UNLESS_DRY = lambda a: not a.dry_run
DIRECT_WRITES = {
    "ingest-events": ALWAYS, "add-engram": ALWAYS, "link": ALWAYS, "feedback": ALWAYS, "decay": ALWAYS,
    "evaluate": ALWAYS, "promote": ALWAYS, "migrate-v2": ALWAYS, "label": ALWAYS, "ontology-version": ALWAYS,
    "concept-decide": ALWAYS, "migrate-revert": ALWAYS, "ontology": ALWAYS, "drift-check": ALWAYS,
    "consolidate": UNLESS_DRY, "migrate-cold": UNLESS_DRY, "retrieve": UNLESS_DRY,
    "query": lambda a: a.record_retrieval, "promote-check": lambda a: a.apply, "review": lambda a: bool(a.resolve),
}

def guard_direct_write(a):
    writes = DIRECT_WRITES.get(a.cmd)
    if writes is None or not writes(a):
        return
    if getattr(a, "allow_direct_write", False) or os.environ.get("ENGRAM_ALLOW_DIRECT_CLI_WRITE") == "1":
        return
    sys.exit(f"{a.cmd} refused: direct CLI writes are disabled (single writer: mcp). Send writes through the MCP server "
             "(engine/mcp_server.py). An operator can override with --allow-direct-write or ENGRAM_ALLOW_DIRECT_CLI_WRITE=1.")

def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--db", default=DEFAULT_DB)
    sp = p.add_subparsers(dest="cmd", required=True)
    sp.add_parser("init").set_defaults(f=cmd_init)
    x = sp.add_parser("add-tenant"); x.add_argument("tenant"); x.add_argument("--name", default=""); x.add_argument("--kind", default="client"); x.set_defaults(f=cmd_add_tenant)
    x = sp.add_parser("ingest-events"); x.add_argument("file"); x.add_argument("--tenant", default="default"); x.set_defaults(f=cmd_ingest_events)
    x = sp.add_parser("add-engram"); x.add_argument("--id", required=True); x.add_argument("--tenant", default="default")
    x.add_argument("--scope", required=True); x.add_argument("--kind", required=True); x.add_argument("--priority", default="normal")
    x.add_argument("--trigger", required=True); x.add_argument("--rule", required=True); x.add_argument("--check")
    x.add_argument("--strength", type=float, default=0.3); x.add_argument("--status", default="candidate", help="must be candidate; use evaluate and promote to activate")
    x.add_argument("--supersedes"); x.add_argument("--notes"); x.set_defaults(f=cmd_add_engram)
    x = sp.add_parser("link"); x.add_argument("--tenant", default="default"); x.add_argument("engram"); x.add_argument("event"); x.add_argument("--relation", default="supports"); x.set_defaults(f=cmd_link)
    x = sp.add_parser("feedback"); x.add_argument("--tenant", default="default"); x.add_argument("--engram", required=True)
    x.add_argument("--source", required=True, choices=["user", "blind_solver", "client_company", "lint", "evaluation"])
    x.add_argument("--verdict", required=True, choices=["confirm", "contradict", "refine", "retire", "reactivate"])
    x.add_argument("--note"); x.add_argument("--replacement"); x.add_argument("--ts"); x.add_argument("--id"); x.set_defaults(f=cmd_feedback)
    x = sp.add_parser("decay"); x.add_argument("--tenant", default="default"); x.add_argument("--at"); x.add_argument("--half-life", type=float, default=DECAY_HALF_LIFE_DAYS); x.set_defaults(f=cmd_decay)
    x = sp.add_parser("evaluate"); x.add_argument("--tenant", default="default"); x.add_argument("--engram", required=True); x.add_argument("--metric", required=True)
    x.add_argument("--baseline", type=float); x.add_argument("--treatment", type=float); x.add_argument("--passed", action="store_true"); x.add_argument("--note"); x.add_argument("--id"); x.set_defaults(f=cmd_evaluate)
    x = sp.add_parser("promote"); x.add_argument("--tenant", default="default"); x.add_argument("engram"); x.add_argument("--evaluation", required=True); x.set_defaults(f=cmd_promote)
    for name, fn in (("query", cmd_query), ("export-md", cmd_export_md)):
        x = sp.add_parser(name); x.add_argument("--tenant", default="default"); x.add_argument("--share", default="")
        x.add_argument("--scope"); x.add_argument("--task", default=""); x.add_argument("--k", type=int, default=8)
        x.add_argument("--include-candidates", action="store_true")
        x.add_argument("--rank-by", choices=["strength", "activation"], default="strength")
        if name == "query":
            x.add_argument("--record-retrieval", action="store_true", help="인출 기록 + 재공고화 창 열기")
        if name == "export-md":
            x.add_argument("--out", required=True); x.add_argument("--flat", action="store_true")
        x.set_defaults(f=fn)
    x = sp.add_parser("migrate-v2"); x.add_argument("--at"); x.set_defaults(f=lambda a: bio_ext.cmd_migrate(a, connect, now, log))
    x = sp.add_parser("label"); x.add_argument("--tenant", default="default"); x.add_argument("event"); x.add_argument("--concept", required=True); x.add_argument("--facet", default="activity")
    x.add_argument("--version"); x.add_argument("--labeler", default="human"); x.add_argument("--confidence", type=float, default=1.0); x.add_argument("--note")
    x.set_defaults(f=lambda a: bio_ext.cmd_label(a, connect, now, log))
    x = sp.add_parser("labels"); x.add_argument("--tenant", default="default"); x.set_defaults(f=lambda a: bio_ext.cmd_labels(a, connect))
    x = sp.add_parser("ontology-version"); x.add_argument("version"); x.add_argument("--map"); x.add_argument("--note")
    x.set_defaults(f=lambda a: bio_ext.cmd_ontology_version(a, connect, now, log))
    x = sp.add_parser("concept-decide"); x.add_argument("--tenant", default="default"); x.add_argument("candidate"); x.add_argument("--reject", action="store_true"); x.add_argument("--node")
    x.add_argument("--cls", default="Class"); x.add_argument("--relabel", action="store_true")
    x.set_defaults(f=lambda a: bio_ext.cmd_concept_decide(a, connect, now, log))
    x = sp.add_parser("consolidate", help="수면 단계: 재생·활성화·감쇠·병합·가지치기·승격(평가 관문)·미분류 채굴. cron용")
    x.add_argument("--tenant"); x.add_argument("--at"); x.add_argument("--dry-run", action="store_true")
    x.set_defaults(f=lambda a: bio_ext.cmd_consolidate(a, connect, now, log))
    x = sp.add_parser("retrieve", help="인출: top-k + 인출 기록 + 재공고화 창 + 옛 버전 개념 지연 이전")
    x.add_argument("--tenant", default="default"); x.add_argument("--share", default=""); x.add_argument("--scope"); x.add_argument("--task", default="")
    x.add_argument("--k", type=int, default=8); x.add_argument("--include-candidates", action="store_true"); x.add_argument("--rank-by", choices=["strength","activation"], default="strength")
    x.add_argument("--at"); x.add_argument("--dry-run", action="store_true")
    x.set_defaults(f=lambda a: concept_ext.cmd_retrieve(a, connect, now, log, rank))
    x = sp.add_parser("migrate-cold", help="cron: 인출되지 않은 옛 버전 엔그램·사건 라벨 이전")
    x.add_argument("--tenant"); x.add_argument("--at"); x.add_argument("--cold-days", type=float, default=7.0); x.add_argument("--include-recent", action="store_true")
    x.add_argument("--dry-run", action="store_true")
    x.set_defaults(f=lambda a: concept_ext.cmd_migrate_cold(a, connect, now, log))
    x = sp.add_parser("migrate-revert"); x.add_argument("--tenant", default="default"); x.add_argument("log_id", type=int)
    x.set_defaults(f=lambda a: concept_ext.cmd_migrate_revert(a, connect, now, log))
    x = sp.add_parser("ontology", help="ontology split|merge propose|approve|reject")
    x.add_argument("kind", choices=["split","merge"]); x.add_argument("action", choices=["propose","approve","reject"])
    x.add_argument("--tenant", default="default"); x.add_argument("--concept"); x.add_argument("--force", action="store_true")
    x.add_argument("--concepts"); x.add_argument("--into"); x.add_argument("--label")
    x.add_argument("--proposal"); x.add_argument("--assign"); x.add_argument("--version"); x.add_argument("--gist"); x.add_argument("--gist-rule")
    x.set_defaults(f=lambda a: (concept_ext.cmd_split if a.kind=="split" else concept_ext.cmd_merge)(a, connect, now, log))
    x = sp.add_parser("promote-check", help="스키마 빠른 승격 판정 (평가 통과 + 경로별 확인 수)")
    x.add_argument("--tenant", default="default")
    x.add_argument("--engram"); x.add_argument("--apply", action="store_true")
    x.add_argument("--fast-confirms", type=int, default=concept_ext.FAST_PATH_CONFIRMS); x.add_argument("--normal-confirms", type=int, default=concept_ext.NORMAL_PATH_CONFIRMS)
    x.set_defaults(f=lambda a: concept_ext.cmd_promote_check(a, connect, now, log))
    x = sp.add_parser("drift-check"); x.add_argument("--tenant", default="default"); x.add_argument("--engram"); x.add_argument("--verbose", action="store_true")
    x.set_defaults(f=lambda a: concept_ext.cmd_drift_check(a, connect, now, log))
    x = sp.add_parser("review"); x.add_argument("--tenant", default="default"); x.add_argument("--review-id", type=int); x.add_argument("--resolve"); x.add_argument("--status", default="resolved", choices=["resolved","dismissed"])
    x.set_defaults(f=lambda a: concept_ext.cmd_review(a, connect, now, log))
    x = sp.add_parser("export-ocel"); x.add_argument("--tenant", default="default"); x.add_argument("--out", required=True); x.set_defaults(f=cmd_export_ocel)
    x = sp.add_parser("stats"); x.add_argument("--tenant", default="default"); x.set_defaults(f=cmd_stats)
    p.add_argument("--allow-direct-write", action="store_true", default=False, help="operator override of the single-writer guard")
    for name in DIRECT_WRITES:
        # SUPPRESS keeps a flag given before the subcommand from being reset.
        sp.choices[name].add_argument("--allow-direct-write", action="store_true", default=argparse.SUPPRESS)
    a = p.parse_args()
    guard_direct_write(a)
    try:
        a.f(a)
    except (TenantBoundaryError, PromotionRefused) as e:
        sys.exit(f"refused: {e}")

if __name__ == "__main__":
    main()
