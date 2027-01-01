#!/usr/bin/env python3
"""v2 확장: 포착 시 라벨링, 버전 온톨로지, 태깅, ACT-R 활성화, 재공고화 창, 수면(공고화) 배치.

engram.py가 import 한다. 생체 기억 연구와의 대응은 proposal.md의 전용 장에 정리했다.
파라미터는 설계 초기값이며 실험으로 조정한다.
"""
import datetime, json, math, re, sys
from collections import Counter, defaultdict

from tenant_guard import (PROMOTE_MIN_STRENGTH, TenantBoundaryError, TenantConn, promote_engram, require_engram,
                          require_event, resolve_tenant)

KST = datetime.timezone(datetime.timedelta(hours=9))

# --- 파라미터 (초기값) ---
ACTR_DECAY_D = 0.5            # ACT-R 기저 활성화 B = ln Σ t_j^-d 의 d
ACTR_MIN_AGE_DAYS = 1 / 1440  # 1분 미만 경과는 1분으로 (발산 방지)
TAG_WINDOW_HOURS = 3.0        # 시냅스 태그 수명(<3시간, Frey & Morris 1997)을 빌린 값: 태그 사건이 이 안의 이웃 사건을 함께 후보로 올림
TAG_SALIENCE = {"user_correction": 1.0, "user_instruction": 0.8, "client_company": 0.9,
                "blind_solver": 0.7, "lint": 0.6, "revision": 0.5, "lesson": 0.5}
RECON_WINDOW_HOURS = 6.0      # 인출·반박 뒤 재공고화 창
MERGE_JACCARD = 0.6           # 같은 scope·kind 후보끼리 이 이상 겹치면 병합
PRUNE_AFTER_DAYS = 30         # suppressed 상태가 이만큼 지나면 retired
CONCEPT_MIN_SUPPORT = 3       # 미분류 사건에서 새 개념 후보가 되려면 필요한 최소 사건 수
STABILITY_GAIN = 1.5          # 간격을 두고 다시 확인되면 안정성(반감기)을 늘림 (간격 효과)
STABILITY_MAX = 365.0

TAG_ACTIVITIES = {
    "user_correction": "user_correction",
    "user_instruction": "user_instruction",
    "blind_verdict_recorded": "blind_solver",
    "revision_recorded": "revision",
    "lessons_recorded": "lesson",
}

# 포착 시 라벨 규칙 (통제 어휘 = ontology_nodes의 cls:*). 규칙에 없으면 'unclassified'.
ACTIVITY_CONCEPT = {
    "user_correction": "cls:UserCorrection",
    "user_instruction": "cls:Rule",
    "review_verdict_sent": "cls:ReviewVerdict",
    "review_verdict_received": "cls:ReviewVerdict",
    "blind_verdict_recorded": "cls:ReviewVerdict",
    "revision_recorded": "cls:Revision",
    "revise": "cls:Revision",
    "lessons_recorded": "cls:Lesson",
    "typeset": "cls:Artifact",
    "typeset_pdf_output": "cls:Artifact",
    "draft_snapshot": "cls:Artifact",
    "draft_items": "cls:Item",
    "run_check": "cls:Check",
    "blind_packet_created": "cls:Round",
    "blind_packet_or_review": "cls:Round",
    "review_request_sent": "cls:Round",
    "review_request_received": "cls:Round",
}

NOISE = set("jan feb mar apr may jun jul aug sep oct nov dec monday tuesday wednesday thursday friday saturday sunday am pm utc kst timestamp".split())
STOP = set("그리고 그러나 하지만 이것 저것 있는 없는 한다 했다 하는 해서 에서 으로 에게 까지 부터 대한 위해 같은 다시 이번 지금 그냥 정말 너무 the and for with that this".split())


def parse_iso(s):
    try:
        d = datetime.datetime.fromisoformat(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=KST)
        return d
    except Exception:
        return None


def tod_bin(h):
    return "night" if h < 6 else "morning" if h < 12 else "afternoon" if h < 18 else "evening"


def current_version(con):
    r = con.execute("SELECT version FROM ontology_versions WHERE status='current' ORDER BY created_at DESC LIMIT 1").fetchone()
    return r[0] if r else None


def valid_concepts(con, version):
    """해당 버전에서 유효한 개념 집합. 이전 버전 개념은 마이그레이션을 따라간다."""
    rows = con.execute("SELECT node_id, ontology_version, deprecated_in FROM ontology_nodes").fetchall()
    return {r[0] for r in rows if not r[2]}


def resolve_concept(con, concept, from_version, to_version):
    """버전 간 매핑을 따라 개념을 옮긴다. 매핑이 없으면 그대로."""
    seen = set()
    cur_v, cur_c = from_version, concept
    while cur_v != to_version:
        m = con.execute("SELECT to_version, new_concept FROM ontology_migrations WHERE from_version=? AND old_concept=? ORDER BY migration_id LIMIT 1",
                        (cur_v, cur_c)).fetchone()
        if not m or (cur_v, cur_c) in seen:
            break
        seen.add((cur_v, cur_c))
        cur_v, cur_c = m[0], m[1]
    return cur_c


# ---------------------------------------------------------------- 포착 시 처리
def capture_event(con, event_id, now_fn, version=None, *, tenant_id=None):
    """이벤트 하나에 대해: 시간 특징 기록, 포착 시 라벨(없으면 unclassified), 태그 판정."""
    e = require_event(con, event_id, tenant_id=tenant_id)
    version = version or current_version(con) or "v1"
    t = parse_iso(e["ts"]) if e["ts"] else None
    if t:
        tl = t.astimezone(KST)
        con.execute("INSERT OR IGNORE INTO event_time_features(event_id, local_hour, weekday, tod_bin, reliable) VALUES (?,?,?,?,?)",
                    (event_id, tl.hour, tl.weekday(), tod_bin(tl.hour), 1 if e["ts_quality"] == "message_timestamp" else 0))
    has = con.execute("SELECT 1 FROM event_labels WHERE event_id=? AND facet='activity'", (event_id,)).fetchone()
    if not has:
        concept = ACTIVITY_CONCEPT.get(e["activity"], "unclassified")
        if concept != "unclassified" and not con.execute("SELECT 1 FROM ontology_nodes WHERE node_id=?", (concept,)).fetchone():
            concept = "unclassified"
        con.execute("""INSERT INTO event_labels(event_id, tenant_id, concept_id, ontology_version, facet, labeler, confidence, ts, note)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    (event_id, e["tenant_id"], concept, version, "activity", "capture_rule",
                     1.0 if concept != "unclassified" else 0.0, now_fn(), f"activity={e['activity']}"))
    src = TAG_ACTIVITIES.get(e["activity"])
    if src:
        con.execute("INSERT OR IGNORE INTO event_tags(event_id, tenant_id, tag_source, salience, tagged_at) VALUES (?,?,?,?,?)",
                    (event_id, e["tenant_id"], src, TAG_SALIENCE.get(src, 0.5), e["ts"] or now_fn()))


def backfill_capture(con, now_fn, tenant=None):
    """tenant=None은 운영자 배치용: 모든 테넌트를 돌지만 행마다 소유 테넌트 안에서만 처리한다."""
    con.execute("INSERT OR IGNORE INTO ontology_versions(version, created_at, note, status) VALUES (?,?,?,?)",
                ("v1", now_fn(), "initial ontology", "current"))
    tf, tp = tenant_filter(tenant)
    n = 0
    for eid, owner in con.execute("SELECT event_id, tenant_id FROM events WHERE 1=1" + tf, tp).fetchall():
        capture_event(con, eid, now_fn, tenant_id=owner)
        n += 1
    # 피드백이 가리키는 엔그램의 근거 사건은 피드백 출처로 태그
    for fb in con.execute("SELECT * FROM feedback WHERE engram_id IS NOT NULL" + tf, tp).fetchall():
        for (ev,) in con.execute("""SELECT ee.event_id FROM engram_evidence ee JOIN events e USING(event_id) JOIN engrams g USING(engram_id)
                                    WHERE ee.engram_id=? AND e.tenant_id=? AND g.tenant_id=?""",
                                 (fb["engram_id"], fb["tenant_id"], fb["tenant_id"])).fetchall():
            con.execute("INSERT OR IGNORE INTO event_tags(event_id, tenant_id, tag_source, salience, tagged_at) VALUES (?,?,?,?,?)",
                        (ev, fb["tenant_id"], fb["source"], TAG_SALIENCE.get(fb["source"], 0.5), fb["ts"]))
    refresh_time_features_feedback(con, tenant)
    return n


def tenant_filter(tenant, column="tenant_id"):
    return (f" AND {column}=?", (tenant,)) if tenant else ("", ())


def refresh_time_features_feedback(con, tenant=None):
    tf, tp = tenant_filter(tenant)
    rows = con.execute("SELECT feedback_id, engram_id, ts, tenant_id FROM feedback WHERE 1=1" + tf + " ORDER BY tenant_id, engram_id, ts", tp).fetchall()
    last = {}
    for fid, eid, ts, owner in rows:
        t = parse_iso(ts)
        if not t:
            continue
        tl = t.astimezone(KST)
        sp = None
        if (owner, eid) in last:
            sp = (t - last[owner, eid]).total_seconds() / 86400
        last[owner, eid] = t
        con.execute("INSERT OR REPLACE INTO feedback_time_features(feedback_id, local_hour, tod_bin, spacing_days) VALUES (?,?,?,?)",
                    (fid, tl.hour, tod_bin(tl.hour), sp))


# ---------------------------------------------------------------- ACT-R 활성화
def rebuild_uses(con, tenant=None):
    """사용 이력 = 생성 + 근거 사건 시각 + 피드백(확인·재인출·반박) + 기록된 인출. 중복은 무시."""
    tf, tp = tenant_filter(tenant)
    con.execute("DELETE FROM engram_uses WHERE kind IN ('created','evidence','confirm','reactivate','contradict','refine')" + tf, tp)
    for r in con.execute("SELECT engram_id, tenant_id, created_at FROM engrams WHERE 1=1" + tf, tp).fetchall():
        # 시드 엔그램의 created_at은 DB 적재 시각이다. 근거 사건이 더 이르면 가장 이른 근거 시각을 생성 시각으로 본다.
        ev = con.execute("""SELECT MIN(e.ts) FROM engram_evidence ee JOIN events e USING(event_id)
                            WHERE ee.engram_id=? AND e.tenant_id=? AND e.ts IS NOT NULL AND e.ts_quality != 'file_mtime_unreliable_folder_copied_2026-12-21'""", (r[0], r[1])).fetchone()[0]
        t0 = r[2]
        if ev and parse_iso(ev) and parse_iso(r[2]) and parse_iso(ev) < parse_iso(r[2]):
            t0 = ev
        con.execute("INSERT INTO engram_uses(engram_id, tenant_id, ts, kind) VALUES (?,?,?,?)", (r[0], r[1], t0, "created"))
    for r in con.execute("""SELECT ee.engram_id, e.tenant_id, e.ts, ee.event_id FROM engram_evidence ee JOIN events e USING(event_id)
                            JOIN engrams g ON g.engram_id=ee.engram_id AND g.tenant_id=e.tenant_id
                            WHERE e.ts IS NOT NULL AND e.ts_quality != 'file_mtime_unreliable_folder_copied_2026-12-21'""" + tenant_filter(tenant, "e.tenant_id")[0], tp).fetchall():
        con.execute("INSERT INTO engram_uses(engram_id, tenant_id, ts, kind, ref) VALUES (?,?,?,?,?)", (r[0], r[1], r[2], "evidence", r[3]))
    for r in con.execute("""SELECT f.engram_id, f.tenant_id, f.ts, f.verdict, f.feedback_id FROM feedback f
                            JOIN engrams g ON g.engram_id=f.engram_id AND g.tenant_id=f.tenant_id WHERE 1=1""" + tenant_filter(tenant, "f.tenant_id")[0], tp).fetchall():
        con.execute("INSERT INTO engram_uses(engram_id, tenant_id, ts, kind, ref) VALUES (?,?,?,?,?)", (r[0], r[1], r[2], r[3], r[4]))


def activation(con, engram_id, ref, *, tenant_id=None):
    tenant = resolve_tenant(con, tenant_id)
    require_engram(con, engram_id, tenant_id=tenant)
    ts = [parse_iso(r[0]) for r in con.execute("SELECT ts FROM engram_uses WHERE engram_id=? AND tenant_id=?", (engram_id, tenant)).fetchall()]
    s = 0.0
    for t in ts:
        if t is None:
            continue
        age = (ref - t).total_seconds() / 86400
        if age < 0:
            continue  # 기준 시각 이후의 사용은 제외
        s += max(age, ACTR_MIN_AGE_DAYS) ** (-ACTR_DECAY_D)
    return math.log(s) if s > 0 else None


def recompute_activation(con, ref, tenant=None):
    rebuild_uses(con, tenant)
    tf, tp = tenant_filter(tenant)
    out = {}
    for eid, owner in con.execute("SELECT engram_id, tenant_id FROM engrams WHERE 1=1" + tf, tp).fetchall():
        b = activation(con, eid, ref, tenant_id=owner)
        con.execute("UPDATE engrams SET activation=? WHERE engram_id=? AND tenant_id=?", (b, eid, owner))
        out[eid] = b
    return out


# ---------------------------------------------------------------- 명령
def cmd_migrate(a, connect, now_fn, log):
    con = connect(a.db)
    n = backfill_capture(con, now_fn)
    ref = parse_iso(a.at) if getattr(a, "at", None) else datetime.datetime.now(KST)
    recompute_activation(con, ref)
    log(con, None, None, "migrate-v2", f"captured {n}")
    con.commit()
    print("capture backfill events:", n)


def cmd_label(a, connect, now_fn, log):
    """재라벨링: 원본 사건은 건드리지 않고 새 라벨 행을 추가하며 이전 라벨을 supersedes로 가리킨다."""
    con = TenantConn(connect(a.db), a.tenant)
    e = require_event(con, a.event)
    version = a.version or current_version(con) or "v1"
    if a.concept != "unclassified" and a.concept not in valid_concepts(con, version):
        sys.exit(f"concept {a.concept} is not in the ontology (use 'unclassified' or add the concept first)")
    prev = con.execute("SELECT label_id FROM current_event_labels WHERE event_id=? AND facet=? AND tenant_id=?", (a.event, a.facet, con.tenant_id)).fetchone()
    con.execute("""INSERT INTO event_labels(event_id, tenant_id, concept_id, ontology_version, facet, labeler, confidence, supersedes, ts, note)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (a.event, e["tenant_id"], a.concept, version, a.facet, a.labeler, a.confidence, prev[0] if prev else None, now_fn(), a.note))
    log(con, e["tenant_id"], None, "relabel", f"{a.event} -> {a.concept}")
    con.commit()
    print("labeled", a.event, a.concept, "(superseded", prev[0] if prev else None, ")")


def cmd_ontology_version(a, connect, now_fn, log):
    """새 온톨로지 버전 공개. --map 파일: JSON [[old, new, mapping], ...]"""
    con = connect(a.db)
    prev = current_version(con)
    con.execute("INSERT OR IGNORE INTO ontology_versions(version, created_at, note, status) VALUES (?,?,?,?)", (a.version, now_fn(), a.note, "current"))
    if prev and prev != a.version:
        con.execute("UPDATE ontology_versions SET status='superseded' WHERE version=?", (prev,))
    maps = json.load(open(a.map, encoding="utf-8")) if a.map else []
    for old, new, mapping in maps:
        con.execute("""INSERT OR IGNORE INTO ontology_migrations(from_version, to_version, old_concept, new_concept, mapping) VALUES (?,?,?,?,?)""",
                    (prev, a.version, old, new, mapping))
        if mapping in ("renamed", "merged_into") and not con.execute("SELECT 1 FROM ontology_nodes WHERE node_id=?", (new,)).fetchone():
            src = con.execute("SELECT tenant_id, class, label FROM ontology_nodes WHERE node_id=?", (old,)).fetchone()
            if src:
                con.execute("INSERT INTO ontology_nodes(node_id, tenant_id, class, label, ontology_version) VALUES (?,?,?,?,?)",
                            (new, src[0], src[1], src[2], a.version))
        if mapping == "deprecated":
            con.execute("UPDATE ontology_nodes SET deprecated_in=? WHERE node_id=?", (a.version, old))
    # 매핑에 없는 개념은 same으로 이어진다
    if prev:
        for (nid,) in con.execute("SELECT node_id FROM ontology_nodes").fetchall():
            if not any(m[0] == nid for m in maps):
                con.execute("""INSERT OR IGNORE INTO ontology_migrations(from_version, to_version, old_concept, new_concept, mapping) VALUES (?,?,?,?,?)""",
                            (prev, a.version, nid, nid, "same"))
    log(con, None, None, "ontology-version", f"{prev} -> {a.version}, maps={len(maps)}")
    con.commit()
    print("ontology version", a.version, "previous", prev, "mappings", len(maps))


def cmd_concept_decide(a, connect, now_fn, log):
    """개념 후보 승인/기각. 승인하면 현재 온톨로지 버전에 개념을 추가하고 근거 미분류 사건을 재라벨링한다."""
    con = TenantConn(connect(a.db), a.tenant)
    c = con.execute("SELECT * FROM concept_candidates WHERE candidate_id=? AND tenant_id=?", (a.candidate, con.tenant_id)).fetchone()
    if c is None:
        raise TenantBoundaryError(f"concept candidate {a.candidate} not found in tenant {con.tenant_id}")
    if a.reject:
        con.execute("UPDATE concept_candidates SET status='rejected' WHERE candidate_id=? AND tenant_id=?", (a.candidate, con.tenant_id))
        con.commit(); print("rejected", a.candidate); return
    version = current_version(con) or "v1"
    node = a.node or ("cls:" + re.sub(r"\W+", "_", c["proposed_label"]))
    con.execute("INSERT OR IGNORE INTO ontology_nodes(node_id, tenant_id, class, label, ontology_version) VALUES (?,?,?,?,?)",
                (node, c["tenant_id"], a.cls, c["proposed_label"], version))
    n = 0
    if a.relabel:
        for ev in json.loads(c["evidence_event_ids"]):
            prev = con.execute("SELECT label_id, concept_id FROM current_event_labels WHERE event_id=? AND tenant_id=? AND facet='activity'", (ev, con.tenant_id)).fetchone()
            if prev and prev[1] == "unclassified":
                con.execute("""INSERT INTO event_labels(event_id, tenant_id, concept_id, ontology_version, facet, labeler, supersedes, ts, note)
                               VALUES (?,?,?,?,?,?,?,?,?)""", (ev, c["tenant_id"], node, version, "activity", "cron_relabel", prev[0], now_fn(), a.candidate))
                n += 1
    con.execute("UPDATE concept_candidates SET status='accepted' WHERE candidate_id=? AND tenant_id=?", (a.candidate, con.tenant_id))
    log(con, c["tenant_id"], None, "concept-accept", f"{a.candidate} -> {node}, relabeled {n}")
    con.commit()
    print("accepted", a.candidate, "as", node, "relabeled", n)


def mine_unclassified(con, tenant, run_id, now_fn, dry):
    """미분류 사건의 요약에서 여러 사건에 반복되는 표현을 새 개념 후보로 제안한다."""
    if not tenant:
        # 전체 배치: 테넌트마다 따로 캐서 후보의 근거가 섞이지 않게 한다.
        total = {"unclassified_events": 0, "proposed": []}
        for (t,) in con.execute("SELECT tenant_id FROM tenants ORDER BY tenant_id").fetchall():
            part = mine_unclassified(con, t, f"{run_id}-{t}", now_fn, dry)
            total["unclassified_events"] += part["unclassified_events"]
            total["proposed"] += part["proposed"]
        return total
    rows = con.execute("SELECT event_id, summary, activity FROM unclassified_events WHERE tenant_id=?", (tenant,)).fetchall()
    known = set()
    for (lab,) in con.execute("SELECT label FROM ontology_nodes").fetchall():
        known |= set(toks(lab))
    hits = defaultdict(set)
    for eid, summ, act in rows:
        for w in set(toks(summ)) | {act}:
            if w in known or w.isdigit() or w.lower() in NOISE:
                continue
            hits[w].add(eid)
    props = []
    for w, evs in sorted(hits.items(), key=lambda x: (-len(x[1]), x[0])):
        if len(evs) < CONCEPT_MIN_SUPPORT:
            continue
        # 이미 제안된 후보는 건너뜀
        if con.execute("SELECT 1 FROM concept_candidates WHERE proposed_label=? AND tenant_id=? AND status='proposed'", (w, tenant)).fetchone():
            continue
        props.append((w, sorted(evs)))
    props = props[:10]
    if not dry:
        for i, (w, evs) in enumerate(props):
            cid = f"cc-{run_id}-{i+1}"
            con.execute("""INSERT OR IGNORE INTO concept_candidates(candidate_id, tenant_id, proposed_label, support_count, evidence_event_ids, status, run_id, created_at)
                           VALUES (?,?,?,?,?,?,?,?)""", (cid, tenant, w, len(evs), json.dumps(evs, ensure_ascii=False), "proposed", run_id, now_fn()))
    return {"unclassified_events": len(rows), "proposed": [{"label": w, "support": len(evs)} for w, evs in props]}


def toks(s):
    return [w for w in re.findall(r"[A-Za-z0-9가-힣]{2,}", s or "") if w not in STOP]


def jacc(a, b):
    a, b = set(toks(a)), set(toks(b))
    return len(a & b) / len(a | b) if a and b else 0.0


def cmd_consolidate(a, connect, now_fn, log):
    """수면 단계 = 오프라인 공고화 배치. cron에서 주기 실행하도록 설계.
    순서: 포착 보충 → 재생(태그 사건) → 후보 생성 표시 → 활성화 재계산 → 감쇠(안정성 기반) → 병합 → 가지치기
          → 평가 관문 통과 후보 승격 → 대기 중 수정 처리 → 미분류 채굴 → 보고.
    --dry-run이면 보고서를 출력만 하고 롤백한다."""
    con = connect(a.db)
    ref = parse_iso(a.at) if a.at else datetime.datetime.now(KST)
    run_id = "run-" + datetime.datetime.now(KST).strftime("%Y%m%d%H%M%S%f")
    dry = a.dry_run
    report = {"run_id": run_id, "at": ref.isoformat(timespec="seconds"), "dry_run": dry, "tenant": a.tenant}
    backfill_capture(con, now_fn, a.tenant)
    tf = " AND tenant_id=?" if a.tenant else ""
    tp = (a.tenant,) if a.tenant else ()

    # 1) 재생: 지난 실행 이후 태그된 사건. 태그 없는 사건은 장기화 후보가 되지 않는다 (시냅스 태깅).
    last = con.execute("SELECT MAX(finished_at) FROM consolidation_runs WHERE dry_run=0" + (" AND tenant_id=?" if a.tenant else ""), tp).fetchone()[0]
    tagged = con.execute("SELECT t.event_id, t.tag_source, t.salience, e.ts FROM event_tags t JOIN events e USING(event_id) WHERE 1=1" +
                         (" AND t.tenant_id=?" if a.tenant else ""), tp).fetchall()
    linked = {r[0] for r in con.execute("SELECT DISTINCT event_id FROM engram_evidence").fetchall()}
    replayed = [dict(event_id=r[0], tag_source=r[1], salience=r[2]) for r in tagged]
    unconsolidated = [r["event_id"] for r in replayed if r["event_id"] not in linked]
    # 태그 시간 창: 태그 사건과 같은 case에서 TAG_WINDOW_HOURS 안에 일어난 이웃 사건 (행동 태깅의 '약한 학습'에 해당)
    neighbors = set()
    for r in tagged:
        t0 = parse_iso(r[3]) if r[3] else None
        if not t0:
            continue
        for (nid, nts) in con.execute("""SELECT e2.event_id, e2.ts FROM events e1 JOIN events e2 ON e1.case_id=e2.case_id AND e1.tenant_id=e2.tenant_id
                                         WHERE e1.event_id=? AND e2.event_id<>e1.event_id AND e2.ts IS NOT NULL
                                           AND e1.ts_quality='message_timestamp' AND e2.ts_quality='message_timestamp'""", (r[0],)).fetchall():
            t1 = parse_iso(nts)
            if t1 and abs((t1 - t0).total_seconds()) <= TAG_WINDOW_HOURS * 3600 and nid not in linked:
                neighbors.add(nid)
    report["replay"] = {"tagged_events": len(replayed), "tagged_without_engram": unconsolidated,
                        "neighbors_in_tag_window": sorted(neighbors), "since_last_run": last}

    # 2) 활성화 재계산 (ACT-R)
    acts = recompute_activation(con, ref, a.tenant)
    report["activation"] = {k: (round(v, 3) if v is not None else None) for k, v in sorted(acts.items())}

    # 3) 감쇠: 엔그램별 안정성(stability_days)을 반감기로 사용. 기준 시각은 last_reactivated.
    decayed = []
    for r in con.execute("SELECT * FROM engrams WHERE status IN ('active','candidate')" + tf, tp).fetchall():
        lastu = parse_iso(r["last_reactivated"] or r["created_at"])
        if not lastu:
            continue
        days = (ref - lastu).total_seconds() / 86400
        if days <= 0:
            continue
        S = r["stability_days"] or 60.0
        s = r["strength"] * (0.5 ** (days / S))
        floor = 0.5 if r["priority"] == "critical" else 0.05
        s = max(s, floor)
        st = r["status"]
        if st == "active" and s <= 0.05 and r["priority"] != "critical":
            st = "suppressed"
        if abs(s - r["strength"]) > 1e-9 or st != r["status"]:
            decayed.append({"engram": r["engram_id"], "from": round(r["strength"], 3), "to": round(s, 3), "status": st})
        con.execute("UPDATE engrams SET strength=?, status=? WHERE engram_id=? AND tenant_id=?", (s, st, r["engram_id"], r["tenant_id"]))
    report["decay"] = decayed

    # 4) 병합: 같은 tenant·scope·kind이고 규칙 토큰 자카드 >= MERGE_JACCARD 인 후보/활성 쌍. 약한 쪽을 retired, merged_into 기록.
    merged = []
    rows = con.execute("SELECT * FROM engrams WHERE status IN ('active','candidate')" + tf, tp).fetchall()
    gone = set()
    for i in range(len(rows)):
        for j in range(i + 1, len(rows)):
            x, y = rows[i], rows[j]
            if x["engram_id"] in gone or y["engram_id"] in gone:
                continue
            if (x["tenant_id"], x["scope"], x["kind"]) != (y["tenant_id"], y["scope"], y["kind"]):
                continue
            sim = jacc(x["rule_content"], y["rule_content"])
            if sim < MERGE_JACCARD:
                continue
            keep, drop = (x, y) if (x["status"] == "active", x["strength"]) >= (y["status"] == "active", y["strength"]) else (y, x)
            if drop["priority"] == "critical" and keep["priority"] != "critical":
                keep, drop = drop, keep
            merged.append({"keep": keep["engram_id"], "drop": drop["engram_id"], "similarity": round(sim, 2)})
            gone.add(drop["engram_id"])
            con.execute("UPDATE engrams SET status='retired', merged_into=? WHERE engram_id=? AND tenant_id=?", (keep["engram_id"], drop["engram_id"], drop["tenant_id"]))
            for ev in con.execute("""SELECT ee.event_id, ee.relation FROM engram_evidence ee JOIN events e USING(event_id)
                                     WHERE ee.engram_id=? AND e.tenant_id=?""", (drop["engram_id"], drop["tenant_id"])).fetchall():
                con.execute("INSERT OR IGNORE INTO engram_evidence(engram_id, event_id, relation) VALUES (?,?,?)", (keep["engram_id"], ev[0], ev[1]))
            con.execute("INSERT INTO engram_versions(engram_id, ts, rule_content, strength, status, reason) VALUES (?,?,?,?,?,?)",
                        (drop["engram_id"], ref.isoformat(timespec="seconds"), drop["rule_content"], drop["strength"], "retired", f"merged into {keep['engram_id']}"))
    report["merge"] = merged

    # 5) 가지치기: 오래 suppressed 상태인 엔그램을 retired로. 삭제하지 않는다.
    pruned = []
    for r in con.execute("SELECT * FROM engrams WHERE status='suppressed'" + tf, tp).fetchall():
        lastu = parse_iso(r["last_reactivated"] or r["created_at"])
        if lastu and (ref - lastu).total_seconds() / 86400 >= PRUNE_AFTER_DAYS and r["priority"] != "critical":
            pruned.append(r["engram_id"])
            con.execute("UPDATE engrams SET status='retired' WHERE engram_id=? AND tenant_id=?", (r["engram_id"], r["tenant_id"]))
    report["prune"] = pruned

    # 6) 승격: 통과한 평가가 있고 강도가 기준 이상인 candidate만. 평가 없는 후보는 승격하지 않는다.
    promoted, blocked = [], []
    for r in con.execute("SELECT * FROM engrams WHERE status='candidate'" + tf, tp).fetchall():
        ev = con.execute("SELECT evaluation_id FROM evaluations WHERE engram_id=? AND tenant_id=? AND passed=1 ORDER BY ts DESC LIMIT 1", (r["engram_id"], r["tenant_id"])).fetchone()
        if ev and r["strength"] >= PROMOTE_MIN_STRENGTH:
            promoted.append(r["engram_id"])
            promote_engram(con, r["engram_id"], ev[0], tenant_id=r["tenant_id"])
        else:
            blocked.append(r["engram_id"])
    report["promote"] = {"promoted": promoted, "still_candidate": blocked}

    # 7) 대기 중 수정: 재공고화 창이 다시 열렸거나(최근 인출·반박) 사용자 출처면 적용, 아니면 계속 대기
    applied = []
    for p in con.execute("SELECT * FROM pending_refinements WHERE status='pending'" + tf, tp).fetchall():
        e = con.execute("SELECT * FROM engrams WHERE engram_id=? AND tenant_id=?", (p["engram_id"], p["tenant_id"])).fetchone()
        lu = parse_iso(e["labile_until"]) if e and e["labile_until"] else None
        if e and ((lu and lu >= ref) or p["source"] == "user"):
            new_status = "active" if (e["status"] == "active" and p["source"] == "user") else "candidate"
            con.execute("INSERT INTO engram_versions(engram_id, ts, rule_content, strength, status, reason) VALUES (?,?,?,?,?,?)",
                        (e["engram_id"], ref.isoformat(timespec="seconds"), e["rule_content"], e["strength"], e["status"], "before pending refine"))
            con.execute("UPDATE engrams SET rule_content=?, status=?, reconsolidation_count=reconsolidation_count+1 WHERE engram_id=? AND tenant_id=?",
                        (p["replacement_rule"], new_status, e["engram_id"], e["tenant_id"]))
            con.execute("UPDATE pending_refinements SET status='applied' WHERE pending_id=?", (p["pending_id"],))
            applied.append(p["engram_id"])
    report["pending_refinements_applied"] = applied

    # 8) 미분류 채굴 → 개념 후보
    report["ontology_mining"] = mine_unclassified(con, a.tenant, run_id, now_fn, dry=False)

    con.execute("UPDATE engrams SET last_consolidated=? WHERE 1=1" + tf, (ref.isoformat(timespec="seconds"), *tp))
    con.execute("INSERT INTO consolidation_runs(run_id, tenant_id, started_at, finished_at, dry_run, report_json) VALUES (?,?,?,?,?,?)",
                (run_id, a.tenant, now_fn(), now_fn(), 1 if dry else 0, json.dumps(report, ensure_ascii=False)))
    log(con, a.tenant, None, "consolidate", f"{run_id} dry={dry}")
    if dry:
        con.rollback()
    else:
        con.commit()
    print(json.dumps(report, ensure_ascii=False, indent=1))


def cmd_labels(a, connect):
    con = TenantConn(connect(a.db), a.tenant)
    tp = (con.tenant_id,)
    for r in con.execute("""SELECT concept_id, COUNT(*) n FROM current_event_labels WHERE facet='activity' AND tenant_id=? GROUP BY concept_id ORDER BY n DESC""", tp):
        print(f"{r[1]:4d}  {r[0]}")
    print("label rows (incl. history):", con.execute("SELECT COUNT(*) FROM event_labels WHERE tenant_id=?", tp).fetchone()[0])
    print("tags:", con.execute("SELECT tag_source, COUNT(*) FROM event_tags WHERE tenant_id=? GROUP BY tag_source", tp).fetchall())
