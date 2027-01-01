#!/usr/bin/env python3
"""v3: 뇌의 개념 갱신 방식에 대응한 온톨로지 버전 관리.

- retrieve        : 인출 시 옛 버전 개념을 현재 버전으로 지연 이전(재공고화 창 안), 출처 기록, 되돌리기 가능
- migrate-cold    : cron용. 인출되지 않은 나머지(차가운) 엔그램·사건만 이전
- migrate-revert  : 이전 기록 하나를 되돌림
- ontology split  : 패턴 분리 — 한 개념에 서로 다른 사건이 쌓이면 분할 제안 → 승인 시 1→N 매핑
- ontology merge  : 요지 형성 — N→1 매핑, 구성원 출처 보존
- promote-check   : 스키마 빠른 승격 — 확립된 스키마 개념에 맞는 후보는 필요한 확인 수가 적음
- drift-check     : 왜곡 검사 — 원본 사건에서 다시 도출해 대조
"""
import datetime, json, math, re, sys
from collections import defaultdict, Counter

from tenant_guard import (PROMOTE_MIN_STRENGTH, TenantBoundaryError, TenantConn, promote_engram, reject_foreign_concept,
                          require_engram, require_event, resolve_tenant)

KST = datetime.timezone(datetime.timedelta(hours=9))

# ---- 파라미터 (설계 초기값) ----
RECON_WINDOW_HOURS = 6.0
SPLIT_MIN_EVENTS = 4          # 분할 검토에 필요한 개념당 최소 사건 수
SPLIT_SIM_THRESHOLD = 0.08    # 두 군집 중심 간 코사인 유사도가 이보다 낮으면 갈라진 것으로 봄
SPLIT_MIN_CLUSTER = 2
SPLIT_MARGIN = 0.05           # 두 하위 개념 유사도 차이가 이보다 작으면 모호 → 검토 대기열
SCHEMA_MIN_ACTIVE = 2         # 개념에 연결된 활성 엔그램이 이 이상이면 '확립된 스키마'
SCHEMA_FIT_MIN = 0.6          # 후보가 스키마 개념에 맞는다고 볼 최소 적합도
FAST_PATH_CONFIRMS = 1        # 스키마에 맞는 후보의 필요 확인 수
NORMAL_PATH_CONFIRMS = 2      # 그 밖의 후보의 필요 확인 수
DRIFT_OVERLAP_MIN = 0.2
DRIFT_REWRITE_MIN = 0.35      # 재작성 규칙이 기준 규칙·원본 사건과 겹치는 비율이 이보다 낮으면 표류      # 재작성 규칙과 원본 근거 사건의 토큰 겹침이 이보다 낮으면 표류 의심

SPLIT_NOISE = set('workspace round1 round2 public private blind json pdf md html txt file'.split())
STOP = set("그리고 그러나 하지만 이것 저것 있는 없는 한다 했다 하는 해서 에서 으로 에게 까지 부터 대한 위해 같은 다시 이번 지금 그냥 정말 너무 한다 하지 않는다 않는다 the and for with that this".split())


def toks(s):
    return [w for w in re.findall(r"[A-Za-z0-9가-힣㉠-㉿ⓐ-ⓩ]{2,}", s or "") if w not in STOP]


def parse_iso(s):
    try:
        d = datetime.datetime.fromisoformat(s)
        return d if d.tzinfo else d.replace(tzinfo=KST)
    except Exception:
        return None


def cosine(a, b):
    if not a or not b:
        return 0.0
    dot = sum(v * b.get(k, 0) for k, v in a.items())
    na = math.sqrt(sum(v * v for v in a.values())); nb = math.sqrt(sum(v * v for v in b.values()))
    return dot / (na * nb) if na and nb else 0.0


def tf(tokens):
    c = Counter(tokens)
    return dict(c)


def current_version(con):
    r = con.execute("SELECT version FROM ontology_versions WHERE status='current' ORDER BY created_at DESC LIMIT 1").fetchone()
    return r[0] if r else "v1"


def version_order(con):
    return [r[0] for r in con.execute("SELECT version FROM ontology_versions ORDER BY created_at, version").fetchall()]


def next_hops(con, concept, version):
    """version에서 바로 다음 버전으로 가는 매핑들."""
    order = version_order(con)
    if version not in order or order.index(version) + 1 >= len(order):
        return []
    nv = order[order.index(version) + 1]
    rows = con.execute("SELECT migration_id, new_concept, mapping, to_version FROM ontology_migrations WHERE from_version=? AND to_version=? AND old_concept=?",
                       (version, nv, concept)).fetchall()
    return [(r[0], r[1], r[2], r[3]) for r in rows]


def trace(con, concept, version, target_version):
    """concept를 version에서 target_version까지 따라간다.
    반환: (결과 목록 [(concept, mapping_kind)], 사용한 mapping_id 목록, 분기 여부)
    분할(1→N)을 만나면 분기 True와 하위 개념들을 돌려준다."""
    ids, kinds = [], []
    frontier = [(concept, version)]
    split = False
    results = []
    guard = 0
    while frontier and guard < 50:
        guard += 1
        c, v = frontier.pop(0)
        if v == target_version:
            results.append(c); continue
        hops = next_hops(con, c, v)
        if not hops:
            results.append(c)  # 매핑 없음: 그대로
            kinds.append("none")
            continue
        if len(hops) > 1 or hops[0][2] == "split_into":
            split = True
            # 분할: 하위 개념으로만 이어간다. 이후 버전에서 옛 개념이 'same'으로 남아 있어도 따라가지 않는다.
            for mid, nc, mk, tv in hops:
                ids.append(mid); kinds.append(mk)
                if nc != c:
                    frontier.append((nc, tv))
            continue
        for mid, nc, mk, tv in hops:
            ids.append(mid); kinds.append(mk)
            if mk == "deprecated":
                results.append(None); continue
            frontier.append((nc, tv))
    kind = "split_into" if split else (kinds[-1] if kinds else "same")
    return [r for r in results if r is not None], ids, kind, split, (None in results)


# ---------------------------------------------------------------- 연결 초기화
def seed_bindings(con, now_fn, tenant=None):
    """ontology_edges의 engram→concept 'prevents' 관계를 engram_concepts로 옮긴다 (없는 것만).
    간선과 엔그램의 테넌트가 같은 것만 옮긴다. tenant=None은 운영자 전체 배치용이다."""
    n = 0
    v = "v1"
    for eid, dst, owner in con.execute("""SELECT g.engram_id, x.dst, g.tenant_id FROM ontology_edges x
            JOIN engrams g ON x.src='engram:' || g.engram_id AND g.tenant_id=x.tenant_id
            WHERE x.rel='prevents'""" + (" AND g.tenant_id=?" if tenant else ""), ((tenant,) if tenant else ())).fetchall():
        if con.execute("SELECT 1 FROM engram_concepts WHERE engram_id=? AND tenant_id=? AND concept_id=? AND relation='prevents'", (eid, owner, dst)).fetchone():
            continue
        con.execute("""INSERT INTO engram_concepts(engram_id, tenant_id, concept_id, ontology_version, relation, source, ts)
                       VALUES (?,?,?,?,?,?,?)""", (eid, owner, dst, v, "prevents", "ontology_edge", now_fn()))
        n += 1
    return n


def current_bindings(con, engram_id, *, tenant_id=None):
    tenant = resolve_tenant(con, tenant_id)
    require_engram(con, engram_id, tenant_id=tenant)
    return con.execute("SELECT * FROM current_engram_concepts WHERE engram_id=? AND tenant_id=?", (engram_id, tenant)).fetchall()


# ---------------------------------------------------------------- 왜곡 검사
def evidence_events(con, engram_id, *, tenant_id=None):
    tenant = resolve_tenant(con, tenant_id)
    require_engram(con, engram_id, tenant_id=tenant)
    return con.execute("""SELECT e.event_id, e.summary, e.activity FROM engram_evidence ee JOIN events e USING(event_id)
                          WHERE ee.engram_id=? AND e.tenant_id=? AND ee.relation IN ('supports','derived_from')""", (engram_id, tenant)).fetchall()


def _bigrams(s):
    s = re.sub(r"[^0-9A-Za-z가-힣]", "", s or "")
    return {s[i:i + 2] for i in range(len(s) - 1)}


def bigram_overlap(a, b):
    """a의 글자 2-gram 중 b에 있는 비율. 한국어 조사 변화에 덜 민감하다."""
    ga = _bigrams(a)
    if not ga or not b:
        return None
    return len(ga & _bigrams(b)) / len(ga)


def ensure_baseline(con, engram_id, now_fn, *, tenant_id=None):
    """처음 보는 엔그램의 현재 규칙을 기준 규칙으로 한 번만 기록한다 (이후 재작성 대조용)."""
    cur = require_engram(con, engram_id, tenant_id=tenant_id)
    con.execute("""CREATE TABLE IF NOT EXISTS engram_rule_baseline (
        engram_id TEXT PRIMARY KEY REFERENCES engrams(engram_id),
        rule_content TEXT NOT NULL,
        captured_at TEXT NOT NULL)""")
    row = con.execute("SELECT rule_content FROM engram_rule_baseline WHERE engram_id=?", (engram_id,)).fetchone()
    if row:
        return row[0]
    con.execute("INSERT INTO engram_rule_baseline(engram_id, rule_content, captured_at) VALUES (?,?,?)", (engram_id, cur["rule_content"], now_fn()))
    return cur["rule_content"]


def rederive_from_raw(con, engram_id, *, tenant_id=None):
    """원본 사건(활동, 요약)에서 현재 버전의 활동 개념을 다시 도출한다. 저장된 라벨이 아니라 원본 사건을 다시 읽는다."""
    import bio_ext
    cur = current_version(con)
    out = set()
    for activity in [e["activity"] for e in evidence_events(con, engram_id, tenant_id=tenant_id)]:
        c = bio_ext.ACTIVITY_CONCEPT.get(activity)
        if not c:
            continue
        res, _, _, _, _ = trace(con, c, "v1", cur)
        out |= set(res)
    return out


def check_migration(con, engram_id, new_concepts, now_fn, action="migrate", old_concept=None, old_version=None, *, tenant_id=None):
    """이전 결과를 원본 사건에서 다시 도출한 개념과 대조한다.
    1) 새 개념이 현재 온톨로지에 있고 폐기되지 않았는가
    2) 새 개념이 옛 개념에서 기록된 매핑을 따라 도달하는 개념인가 (매핑 무결성)
    3) 활동 개념(cls:*)이면, 근거 사건의 원본 활동에서 다시 도출해 현재 버전으로 옮긴 개념 집합에 새 개념이 있는가
    결함 유형(dt:*)은 사건 활동과 층이 달라 3)을 적용하지 않고 1)·2)와 규칙 기준선으로 본다.
    근거가 없으면 판단 보류(drift=0)."""
    tenant = resolve_tenant(con, tenant_id)
    ev = evidence_events(con, engram_id, tenant_id=tenant)
    ids = [e[0] for e in ev]
    problems, notes = [], []
    for nc in new_concepts:
        node = con.execute("SELECT deprecated_in FROM ontology_nodes WHERE node_id=?", (nc,)).fetchone()
        if node is None:
            problems.append(f"{nc}: 온톨로지에 없음")
        elif node[0]:
            problems.append(f"{nc}: {node[0]}에서 폐기됨")
    if old_concept is not None and old_version is not None:
        reach, _, _, _, _ = trace(con, old_concept, old_version, current_version(con))
        for nc in new_concepts:
            if nc not in reach and nc != old_concept:
                problems.append(f"{nc}: {old_concept}@{old_version}의 매핑으로 도달하지 않음")
    expected = set()
    if any(nc.startswith("cls:") for nc in new_concepts):
        expected = rederive_from_raw(con, engram_id, tenant_id=tenant)
        if expected:
            for nc in new_concepts:
                if nc.startswith("cls:") and nc not in expected:
                    problems.append(f"{nc}: 원본 사건 활동에서 다시 도출한 개념 {sorted(expected)}에 없음")
        else:
            notes.append("원본 사건에서 활동 개념을 다시 도출할 수 없음: 내용 대조 보류")
    else:
        base = ensure_baseline(con, engram_id, now_fn, tenant_id=tenant)
        rule = con.execute("SELECT rule_content FROM engrams WHERE engram_id=? AND tenant_id=?", (engram_id, tenant)).fetchone()
        if base is not None and rule and rule[0] != base:
            ov = bigram_overlap(base, rule[0])
            if ov is not None and ov < DRIFT_REWRITE_MIN:
                problems.append(f"규칙이 기준선과 다름 (겹침 {ov:.2f})")
        notes.append("결함 유형 개념: 매핑 무결성과 규칙 기준선으로 대조")
    drift = 1 if problems else 0
    detail = "; ".join(problems) if problems else ("; ".join(notes) or "재도출 결과와 일치")
    cur_id = con.execute("""INSERT INTO derivation_checks(ts, subject_kind, subject_id, action, evidence_event_ids, expected, observed, drift, detail)
                            VALUES (?,?,?,?,?,?,?,?,?)""",
                         (now_fn(), "engram", engram_id, action, json.dumps(ids, ensure_ascii=False),
                          json.dumps(sorted(expected), ensure_ascii=False), json.dumps(new_concepts, ensure_ascii=False), drift, detail)).lastrowid
    return cur_id, drift


def check_rewrite(con, engram_id, new_rule, now_fn, action="rewrite", reference=None, *, tenant_id=None):
    """재작성된 규칙을 기준 규칙과 원본 근거 사건에 대조한다.
    기준 규칙과 같으면 재작성이 아니므로 표류 아님.
    달라졌으면 기준 규칙과의 글자 2-gram 겹침, 그리고 원본 근거 사건(요약·꼬리표)과의 겹침을 본다.
    둘 다 낮으면 원본에서 다시 도출되지 않는 내용으로 보고 표류로 표시하고 검토 대기열에 넣는다.
    요지(merge)는 reference에 구성원 규칙과 구성원 근거 사건을 넘긴다."""
    tenant = resolve_tenant(con, tenant_id)
    ev = evidence_events(con, engram_id, tenant_id=tenant)
    ids = [e[0] for e in ev]
    raw = " ".join((e[1] or "") for e in ev)
    base = reference if reference is not None else ensure_baseline(con, engram_id, now_fn, tenant_id=tenant)
    if base is None:
        score, drift, detail = None, 0, "기준 규칙 없음: 판단 보류"
    elif new_rule == base:
        score, drift, detail = 1.0, 0, "기준 규칙과 동일: 재작성 없음"
    else:
        s_base = bigram_overlap(new_rule, base) or 0.0
        s_raw = bigram_overlap(new_rule, raw) if raw else 0.0
        score = max(s_base, s_raw or 0.0)
        drift = 1 if score < DRIFT_REWRITE_MIN else 0
        detail = f"기준 규칙 겹침 {s_base:.2f}, 원본 사건 겹침 {(s_raw or 0.0):.2f} (기준 {DRIFT_REWRITE_MIN})"
    cid = con.execute("""INSERT INTO derivation_checks(ts, subject_kind, subject_id, action, evidence_event_ids, expected, observed, score, drift, detail)
                         VALUES (?,?,?,?,?,?,?,?,?,?)""",
                      (now_fn(), "engram", engram_id, action, json.dumps(ids, ensure_ascii=False),
                       (base or "")[:500], new_rule[:500], score, drift, detail)).lastrowid
    if drift:
        if not con.execute("SELECT 1 FROM review_queue WHERE status='open' AND kind='drift' AND target_id=? AND tenant_id=? AND detail LIKE ?",
                           (engram_id, tenant, f"%{detail}%")).fetchone():
            con.execute("""INSERT INTO review_queue(tenant_id, kind, target_kind, target_id, detail, created_at) VALUES (?,?,?,?,?,?)""",
                        (tenant, "drift", "engram", engram_id, f"check {cid}: {detail}", now_fn()))
    return cid, drift, score


# ---------------------------------------------------------------- 지연 이전
def window_until(t):
    d = parse_iso(t) or datetime.datetime.now(KST)
    return (d + datetime.timedelta(hours=RECON_WINDOW_HOURS)).isoformat(timespec="seconds")


def queue_review(con, tenant, kind, target_kind, target_id, concept, detail, now_fn, proposal=None):
    if con.execute("""SELECT 1 FROM review_queue WHERE status='open' AND kind=? AND target_kind=? AND target_id=? AND IFNULL(concept_id,'')=IFNULL(?,'')""",
                   (kind, target_kind, target_id, concept)).fetchone():
        return
    con.execute("""INSERT INTO review_queue(tenant_id, kind, target_kind, target_id, concept_id, proposal_id, detail, created_at) VALUES (?,?,?,?,?,?,?,?)""",
                (tenant, kind, target_kind, target_id, concept, proposal, detail, now_fn()))

def migrate_engram(con, engram_id, trigger, now_fn, window=None, *, tenant_id=None):
    """엔그램의 현재 개념 연결 중 옛 버전인 것을 현재 버전으로 옮긴다. 분할 등으로 대상이 하나로 정해지지 않으면 검토 대기열."""
    tenant = resolve_tenant(con, tenant_id)
    cur = current_version(con)
    out = []
    for b in current_bindings(con, engram_id, tenant_id=tenant):
        if b["ontology_version"] == cur:
            continue
        targets, mids, kind, split, deprecated = trace(con, b["concept_id"], b["ontology_version"], cur)
        targets = sorted(set(targets))
        if split and len(targets) > 1:
            chosen = resolve_split_for_engram(con, engram_id, targets, tenant_id=tenant)
            if chosen is None:
                queue_review(con, b["tenant_id"], "split_ambiguous", "engram", engram_id, b["concept_id"],
                             f"{b['concept_id']} → {targets}: 근거로 하위 개념을 하나로 정할 수 없음", now_fn)
                con.execute("""INSERT INTO migration_log(ts, trigger, tenant_id, target_kind, target_id, relation, old_concept, old_version, new_concept, new_version,
                               mapping_ids, mapping_kind, outcome, old_binding_id, reconsolidation_window_until, provenance) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (now_fn(), trigger, b["tenant_id"], "engram", engram_id, b["relation"], b["concept_id"], b["ontology_version"], None, cur,
                             json.dumps(mids), "split_into", "review", b["binding_id"], window, json.dumps({"targets": targets}, ensure_ascii=False)))
                out.append({"engram": engram_id, "old": b["concept_id"], "outcome": "review", "targets": targets})
                continue
            targets = [chosen]
        if deprecated or not targets:
            queue_review(con, b["tenant_id"], "deprecated_concept", "engram", engram_id, b["concept_id"], "개념이 폐기됨: 대체 개념 결정 필요", now_fn)
            out.append({"engram": engram_id, "old": b["concept_id"], "outcome": "review", "reason": "deprecated"})
            continue
        new_c = targets[0]
        chk, drift = check_migration(con, engram_id, [new_c], now_fn, old_concept=b["concept_id"], old_version=b["ontology_version"], tenant_id=tenant)
        outcome = "unchanged" if new_c == b["concept_id"] else "migrated"
        nb = con.execute("""INSERT INTO engram_concepts(engram_id, tenant_id, concept_id, ontology_version, relation, source, supersedes, migration_id, ts, note)
                            VALUES (?,?,?,?,?,?,?,?,?,?)""",
                         (engram_id, b["tenant_id"], new_c, cur, b["relation"], f"{trigger}_migration" if trigger in ("retrieval", "cron") else trigger,
                          b["binding_id"], mids[-1] if mids else None, now_fn(), f"{b['concept_id']}@{b['ontology_version']} → {new_c}@{cur}")).lastrowid
        con.execute("""INSERT INTO migration_log(ts, trigger, tenant_id, target_kind, target_id, relation, old_concept, old_version, new_concept, new_version,
                       mapping_ids, mapping_kind, outcome, old_binding_id, new_binding_id, reconsolidation_window_until, provenance, drift_check_id)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (now_fn(), trigger, b["tenant_id"], "engram", engram_id, b["relation"], b["concept_id"], b["ontology_version"], new_c, cur,
                     json.dumps(mids), kind, outcome, b["binding_id"], nb, window,
                     json.dumps({"path": mids, "drift": drift}, ensure_ascii=False), chk))
        if drift:
            queue_review(con, b["tenant_id"], "drift", "engram", engram_id, new_c, f"derivation check {chk}", now_fn)
        out.append({"engram": engram_id, "old": f"{b['concept_id']}@{b['ontology_version']}", "new": f"{new_c}@{cur}", "outcome": outcome, "drift": drift})
    # 모든 연결이 현재 버전이면 엔그램의 버전 표시 갱신
    left = [b for b in current_bindings(con, engram_id, tenant_id=tenant) if b["ontology_version"] != cur]
    if not left:
        con.execute("UPDATE engrams SET ontology_version=? WHERE engram_id=? AND tenant_id=?", (cur, engram_id, tenant))
    return out


def resolve_split_for_engram(con, engram_id, targets, *, tenant_id=None):
    """분할된 개념의 하위 개념 중 하나를 엔그램 내용과 근거 사건으로 고른다. 차이가 작으면 None(모호)."""
    e = require_engram(con, engram_id, tenant_id=tenant_id)
    text = tf(toks((e["trigger_context"] or "") + " " + (e["rule_content"] or "")))
    for ev in evidence_events(con, engram_id, tenant_id=tenant_id):
        for k, v in tf(toks(ev[1])).items():
            text[k] = text.get(k, 0) + v
    scored = []
    for t in targets:
        node = con.execute("SELECT label, props_json FROM ontology_nodes WHERE node_id=?", (t,)).fetchone()
        kw = []
        if node:
            kw += toks(node[0])
            try:
                kw += json.loads(node[1] or "{}").get("keywords", [])
            except Exception:
                pass
        scored.append((cosine(text, tf(kw)), t))
    scored.sort(reverse=True)
    if not scored or scored[0][0] == 0:
        return None
    if len(scored) > 1 and scored[0][0] - scored[1][0] < SPLIT_MARGIN:
        return None
    return scored[0][1]


def migrate_event_label(con, event_id, trigger, now_fn, *, tenant_id=None):
    tenant = resolve_tenant(con, tenant_id)
    require_event(con, event_id, tenant_id=tenant)
    cur = current_version(con)
    out = []
    rows = con.execute("SELECT * FROM current_event_labels WHERE event_id=? AND tenant_id=?", (event_id, tenant)).fetchall()
    for l in rows:
        if l["ontology_version"] == cur or l["concept_id"] == "unclassified":
            if l["concept_id"] == "unclassified" and l["ontology_version"] != cur:
                con.execute("""INSERT INTO event_labels(event_id, tenant_id, concept_id, ontology_version, facet, labeler, confidence, supersedes, ts, note)
                               VALUES (?,?,?,?,?,?,?,?,?,?)""", (event_id, l["tenant_id"], "unclassified", cur, l["facet"], "cron_relabel", 0.0, l["label_id"], now_fn(), "version carry"))
            continue
        targets, mids, kind, split, dep = trace(con, l["concept_id"], l["ontology_version"], cur)
        targets = sorted(set(targets))
        if (split and len(targets) > 1) or dep or not targets:
            queue_review(con, l["tenant_id"], "split_ambiguous" if split else "deprecated_concept", "event", event_id, l["concept_id"],
                         f"{l['concept_id']}@{l['ontology_version']} → {targets}", now_fn)
            con.execute("""INSERT INTO migration_log(ts, trigger, tenant_id, target_kind, target_id, relation, old_concept, old_version, new_concept, new_version,
                           mapping_ids, mapping_kind, outcome, old_binding_id, provenance) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (now_fn(), trigger, l["tenant_id"], "event", event_id, l["facet"], l["concept_id"], l["ontology_version"], None, cur,
                         json.dumps(mids), kind, "review", l["label_id"], json.dumps({"targets": targets}, ensure_ascii=False)))
            out.append({"event": event_id, "old": l["concept_id"], "outcome": "review"})
            continue
        nc = targets[0]
        if nc == l["concept_id"]:
            # 개념이 그대로면 의미 변경 없이 버전 도장만 새로 찍는다
            nl = con.execute("""INSERT INTO event_labels(event_id, tenant_id, concept_id, ontology_version, facet, labeler, confidence, supersedes, ts, note)
                                VALUES (?,?,?,?,?,?,?,?,?,?)""", (event_id, l["tenant_id"], nc, cur, l["facet"], "cron_relabel", l["confidence"], l["label_id"], now_fn(),
                                                                 "version stamp, concept unchanged")).lastrowid
            con.execute("""INSERT INTO migration_log(ts, trigger, tenant_id, target_kind, target_id, relation, old_concept, old_version, new_concept, new_version,
                           mapping_ids, mapping_kind, outcome, old_binding_id, new_binding_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (now_fn(), trigger, l["tenant_id"], "event", event_id, l["facet"], l["concept_id"], l["ontology_version"], nc, cur,
                         json.dumps(mids), kind, "unchanged", l["label_id"], nl))
            continue
        nl = con.execute("""INSERT INTO event_labels(event_id, tenant_id, concept_id, ontology_version, facet, labeler, confidence, supersedes, ts, note)
                            VALUES (?,?,?,?,?,?,?,?,?,?)""", (event_id, l["tenant_id"], nc, cur, l["facet"], "cron_relabel", l["confidence"], l["label_id"], now_fn(),
                                                             f"migrated from {l['concept_id']}@{l['ontology_version']}")).lastrowid
        con.execute("""INSERT INTO migration_log(ts, trigger, tenant_id, target_kind, target_id, relation, old_concept, old_version, new_concept, new_version,
                       mapping_ids, mapping_kind, outcome, old_binding_id, new_binding_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (now_fn(), trigger, l["tenant_id"], "event", event_id, l["facet"], l["concept_id"], l["ontology_version"], nc, cur,
                     json.dumps(mids), kind, "migrated", l["label_id"], nl))
        out.append({"event": event_id, "old": l["concept_id"], "new": nc, "outcome": "migrated"})
    return out


def cmd_retrieve(a, connect, now_fn, log, rank_fn):
    """인출: top-k 엔그램을 돌려주고, 인출 기록과 재공고화 창을 남긴 뒤, 옛 버전 개념을 현재 버전으로 지연 이전한다."""
    con = TenantConn(connect(a.db), a.tenant)
    own = con.tenant_id
    seed_bindings(con, now_fn, own)
    t = a.at or now_fn()
    res = rank_fn(con, a)
    report = {"retrieved": [], "migrations": []}
    for score, r in res:
        eid = r["engram_id"]
        report["retrieved"].append({"engram": eid, "score": round(score, 3), "version_before": r["ontology_version"]})
        if not a.dry_run and r["tenant_id"] == own:   # 공유 테넌트의 엔그램은 읽기만 한다
            con.execute("INSERT INTO engram_uses(engram_id, tenant_id, ts, kind, ref) VALUES (?,?,?,?,?)", (eid, r["tenant_id"], t, "retrieved", (a.task or "")[:200]))
            con.execute("UPDATE engrams SET labile_until=? WHERE engram_id=? AND tenant_id=?", (window_until(t), eid, own))
            report["migrations"] += migrate_engram(con, eid, "retrieval", now_fn, window_until(t))
            # 근거 사건의 라벨도 현재 버전으로
            for ev in evidence_events(con, eid, tenant_id=own):
                report["migrations"] += migrate_event_label(con, ev[0], "retrieval", now_fn)
    if not a.dry_run:
        log(con, a.tenant, None, "retrieve", f"k={len(res)} migrations={len(report['migrations'])}")
        con.commit()
    print(json.dumps(report, ensure_ascii=False, indent=1))


def cmd_migrate_cold(a, connect, now_fn, log):
    """cron: 아직 현재 버전으로 옮겨지지 않은 엔그램·사건 라벨을 이전한다. 기본은 마지막 인출 이후 --cold-days 이상 지난 것만."""
    con = connect(a.db)
    seed_bindings(con, now_fn, a.tenant)
    cur = current_version(con)
    ref = parse_iso(a.at) if a.at else datetime.datetime.now(KST)
    report = {"current_version": cur, "engrams": [], "events": [], "skipped_recent": []}
    tf_ = " AND tenant_id=?" if a.tenant else ""
    tp = (a.tenant,) if a.tenant else ()
    for r in con.execute("SELECT engram_id, last_reactivated, tenant_id FROM engrams WHERE status IN ('active','candidate','suppressed')" + tf_, tp).fetchall():
        old = [b for b in current_bindings(con, r[0], tenant_id=r[2]) if b["ontology_version"] != cur]
        if not old:
            continue
        lu = parse_iso(r[1]) if r[1] else None
        if not a.include_recent and lu and (ref - lu).total_seconds() / 86400 < a.cold_days:
            report["skipped_recent"].append(r[0]); continue
        report["engrams"] += migrate_engram(con, r[0], "cron", now_fn, tenant_id=r[2])
    for eid, owner in con.execute("""SELECT DISTINCT e.event_id, e.tenant_id FROM current_event_labels l
            JOIN events e ON e.event_id=l.event_id AND e.tenant_id=l.tenant_id WHERE l.ontology_version<>?""" +
            (" AND e.tenant_id=?" if a.tenant else ""), (cur, *tp)).fetchall():
        report["events"] += migrate_event_label(con, eid, "cron", now_fn, tenant_id=owner)
    log(con, a.tenant, None, "migrate-cold", f"engrams={len(report['engrams'])} events={len(report['events'])} dry={a.dry_run}")
    if a.dry_run:
        con.rollback()
    else:
        con.commit()
    print(json.dumps(report, ensure_ascii=False, indent=1))


def cmd_migrate_revert(a, connect, now_fn, log):
    """이전 기록 하나를 되돌린다: 이전 후 행을 이전 전 개념·버전으로 되돌리는 새 행을 추가한다."""
    con = TenantConn(connect(a.db), a.tenant)
    m = con.execute("SELECT * FROM migration_log WHERE migration_log_id=? AND tenant_id=?", (a.log_id, con.tenant_id)).fetchone()
    if m is None:
        raise TenantBoundaryError(f"migration_log {a.log_id} not found in tenant {con.tenant_id}")
    if m["outcome"] not in ("migrated", "unchanged"):
        sys.exit("되돌릴 수 있는 이전 기록이 아님")
    if m["reverted_by"]:
        sys.exit("이미 되돌림")
    if m["target_kind"] == "engram":
        cur_rows = [b for b in current_bindings(con, m["target_id"], tenant_id=con.tenant_id) if b["binding_id"] == m["new_binding_id"]]
        if not cur_rows:
            sys.exit("이후 다른 이전이 있어 바로 되돌릴 수 없음 (최신 이전부터 되돌려야 함)")
        nb = con.execute("""INSERT INTO engram_concepts(engram_id, tenant_id, concept_id, ontology_version, relation, source, supersedes, ts, note)
                            VALUES (?,?,?,?,?,?,?,?,?)""", (m["target_id"], m["tenant_id"], m["old_concept"], m["old_version"], m["relation"] or "prevents",
                                                           "revert", m["new_binding_id"], now_fn(), f"revert of migration_log {a.log_id}")).lastrowid
        con.execute("UPDATE engrams SET ontology_version=? WHERE engram_id=? AND tenant_id=?", (m["old_version"], m["target_id"], con.tenant_id))
    else:
        require_event(con, m["target_id"])
        cur_rows = con.execute("SELECT * FROM current_event_labels WHERE label_id=? AND tenant_id=?", (m["new_binding_id"], con.tenant_id)).fetchall()
        if not cur_rows:
            sys.exit("이후 다른 재라벨링이 있어 바로 되돌릴 수 없음")
        l = cur_rows[0]
        nb = con.execute("""INSERT INTO event_labels(event_id, tenant_id, concept_id, ontology_version, facet, labeler, confidence, supersedes, ts, note)
                            VALUES (?,?,?,?,?,?,?,?,?,?)""", (m["target_id"], m["tenant_id"], m["old_concept"], m["old_version"], l["facet"], "human",
                                                             l["confidence"], m["new_binding_id"], now_fn(), f"revert of migration_log {a.log_id}")).lastrowid
    rid = con.execute("""INSERT INTO migration_log(ts, trigger, tenant_id, target_kind, target_id, relation, old_concept, old_version, new_concept, new_version,
                         mapping_kind, outcome, old_binding_id, new_binding_id, provenance) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (now_fn(), "revert", m["tenant_id"], m["target_kind"], m["target_id"], m["relation"], m["new_concept"], m["new_version"],
                       m["old_concept"], m["old_version"], "revert", "migrated", m["new_binding_id"], nb,
                       json.dumps({"reverts": a.log_id}))).lastrowid
    con.execute("UPDATE migration_log SET reverted_by=? WHERE migration_log_id=? AND tenant_id=?", (rid, a.log_id, con.tenant_id))
    log(con, m["tenant_id"], None, "migrate-revert", f"{a.log_id} -> {rid}")
    con.commit()
    print("reverted", a.log_id, "with", rid)


# ---------------------------------------------------------------- 분할 (패턴 분리)
def concept_events(con, concept, *, tenant_id=None):
    tenant = resolve_tenant(con, tenant_id)
    rows = con.execute("""SELECT e.event_id, e.summary, e.activity FROM current_event_labels l JOIN events e ON e.event_id=l.event_id
                          WHERE l.concept_id=? AND l.tenant_id=? AND e.tenant_id=?""", (concept, tenant, tenant)).fetchall()
    return [(r[0], (r[1] or "") + " " + (r[2] or "")) for r in rows]


def concept_engrams(con, concept, *, tenant_id=None):
    """개념에 연결된 이 테넌트의 엔그램 행."""
    tenant = resolve_tenant(con, tenant_id)
    return con.execute("""SELECT * FROM engrams WHERE tenant_id=? AND engram_id IN
                          (SELECT engram_id FROM current_engram_concepts WHERE concept_id=? AND tenant_id=?) ORDER BY engram_id""",
                       (tenant, concept, tenant)).fetchall()


def two_means(vecs, iters=20):
    """코사인 기반 2-평균 군집. 초기 중심은 서로 가장 덜 비슷한 두 사건."""
    ids = list(vecs)
    if len(ids) < 2:
        return {}, {}
    worst, pair = 2, (ids[0], ids[1])
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            s = cosine(vecs[ids[i]], vecs[ids[j]])
            if s < worst:
                worst, pair = s, (ids[i], ids[j])
    cent = {0: dict(vecs[pair[0]]), 1: dict(vecs[pair[1]])}
    assign = {}
    for _ in range(iters):
        new = {}
        for k in ids:
            s0, s1 = cosine(vecs[k], cent[0]), cosine(vecs[k], cent[1])
            new[k] = 0 if s0 >= s1 else 1
        if new == assign:
            break
        assign = new
        for c in (0, 1):
            acc = defaultdict(float)
            members = [k for k in ids if assign[k] == c]
            for k in members:
                for w, v in vecs[k].items():
                    acc[w] += v
            cent[c] = {w: v / max(1, len(members)) for w, v in acc.items()}
    return assign, cent


def conflicting_outcomes(con, concept, *, tenant_id=None):
    """개념에 연결된 엔그램들의 피드백 결과가 확인과 반박으로 갈리는지."""
    tenant = resolve_tenant(con, tenant_id)
    res = {"confirm": 0, "contradict": 0}
    for e in concept_engrams(con, concept, tenant_id=tenant):
        for v, n in con.execute("SELECT verdict, COUNT(*) FROM feedback WHERE engram_id=? AND tenant_id=? GROUP BY verdict", (e["engram_id"], tenant)).fetchall():
            if v in res:
                res[v] += n
    return res


def cmd_split(a, connect, now_fn, log):
    con = TenantConn(connect(a.db), a.tenant)
    if a.action == "propose":
        seed_bindings(con, now_fn, con.tenant_id)
        if a.concept:
            reject_foreign_concept(con, a.concept)
        concepts = [a.concept] if a.concept else sorted({r[0] for r in con.execute(
            """SELECT l.concept_id FROM current_event_labels l JOIN ontology_nodes n ON n.node_id=l.concept_id AND n.tenant_id=l.tenant_id
               WHERE l.concept_id<>'unclassified' AND l.tenant_id=?""", (con.tenant_id,)).fetchall()})
        proposals = []
        for c in concepts:
            evs = concept_events(con, c)
            if len(evs) < SPLIT_MIN_EVENTS:
                continue
            vecs = {eid: tf([w for w in toks(txt) if w.lower() not in SPLIT_NOISE and not w.startswith("workspace")]) for eid, txt in evs}
            assign, cent = two_means(vecs)
            groups = {0: [k for k in assign if assign[k] == 0], 1: [k for k in assign if assign[k] == 1]}
            sim = cosine(cent.get(0, {}), cent.get(1, {}))
            conflict = conflicting_outcomes(con, c)
            divergent = sim < SPLIT_SIM_THRESHOLD and min(len(groups[0]), len(groups[1])) >= SPLIT_MIN_CLUSTER
            conflicted = conflict["confirm"] > 0 and conflict["contradict"] > 0
            if not (divergent or conflicted) and not a.force:
                continue
            base = c.split(":", 1)[-1]
            targets = []
            for i in (0, 1):
                top = [w for w, _ in Counter({w: v for w, v in cent.get(i, {}).items()}).most_common(4)]
                targets.append({"id": f"{c}.{i+1}", "label": f"{base} / " + " ".join(top[:2]), "keywords": top, "events": sorted(groups[i])})
            # 사건 배정: 두 중심과의 유사도 차이가 작으면 모호
            ev_assign = {}
            for k in assign:
                s_own = cosine(vecs[k], cent[assign[k]]); s_other = cosine(vecs[k], cent[1 - assign[k]])
                ev_assign[k] = targets[assign[k]]["id"] if (s_own - s_other) >= SPLIT_MARGIN else None
            # 엔그램 배정: 연결된 엔그램을 내용 유사도로
            en_assign = {}
            for e in concept_engrams(con, c):
                eid = e["engram_id"]
                v = tf(toks((e["trigger_context"] or "") + " " + (e["rule_content"] or "")))
                s0, s1 = cosine(v, cent.get(0, {})), cosine(v, cent.get(1, {}))
                en_assign[eid] = targets[0 if s0 >= s1 else 1]["id"] if abs(s0 - s1) >= SPLIT_MARGIN else None
            pid = f"split-{c.replace(':', '_')}-{datetime.datetime.now(KST).strftime('%Y%m%d%H%M%S%f')}"
            evidence = {"events": len(evs), "cluster_sizes": [len(groups[0]), len(groups[1])], "centroid_cosine": round(sim, 3),
                        "conflicting_outcomes": conflict, "reason": [x for x, f in (("divergent_features", divergent), ("conflicting_outcomes", conflicted)) if f]}
            con.execute("""INSERT INTO ontology_change_proposals(proposal_id, tenant_id, kind, source_concepts, target_concepts, evidence_json, assignments_json, created_at)
                           VALUES (?,?,?,?,?,?,?,?)""", (pid, a.tenant, "split", json.dumps([c]), json.dumps(targets, ensure_ascii=False),
                                                        json.dumps(evidence, ensure_ascii=False),
                                                        json.dumps({"events": ev_assign, "engrams": en_assign}, ensure_ascii=False), now_fn()))
            proposals.append({"proposal": pid, "concept": c, **evidence,
                              "ambiguous_events": sorted(k for k, v in ev_assign.items() if v is None),
                              "ambiguous_engrams": sorted(k for k, v in en_assign.items() if v is None)})
        con.commit()
        print(json.dumps(proposals, ensure_ascii=False, indent=1))
        return
    decide(con, a, "split", now_fn, log)


def decide(con, a, kind, now_fn, log):
    tenant = resolve_tenant(con, a.tenant)
    p = con.execute("SELECT * FROM ontology_change_proposals WHERE proposal_id=? AND kind=? AND tenant_id=?", (a.proposal, kind, tenant)).fetchone()
    if p is None:
        raise TenantBoundaryError(f"{kind} proposal {a.proposal} not found in tenant {tenant}")
    if p["status"] != "proposed":
        sys.exit(f"proposal already {p['status']}")
    if a.action == "reject":
        con.execute("UPDATE ontology_change_proposals SET status='rejected', decided_at=? WHERE proposal_id=? AND tenant_id=?", (now_fn(), a.proposal, tenant))
        con.commit(); print("rejected", a.proposal); return
    src = json.loads(p["source_concepts"]); targets = json.loads(p["target_concepts"])
    assign = json.loads(p["assignments_json"] or "{}")
    if a.assign:  # 사람이 모호한 항목을 지정
        override = json.load(open(a.assign, encoding="utf-8"))
        for k in ("events", "engrams"):
            assign.setdefault(k, {}).update(override.get(k, {}))
    # 제안·수동 지정이 가리키는 모든 개념·사건·엔그램이 이 테넌트 소유인지 먼저 확인한다.
    for c in src + [t["id"] for t in targets]:
        reject_foreign_concept(con, c, tenant_id=tenant)
    for eid in assign.get("events", {}):
        require_event(con, eid, tenant_id=tenant)
    for eid in assign.get("engrams", {}):
        require_engram(con, eid, tenant_id=tenant)
    prev = current_version(con)
    new_v = a.version or f"v{len(version_order(con)) + 1}"
    con.execute("INSERT OR IGNORE INTO ontology_versions(version, created_at, note, status) VALUES (?,?,?,?)", (new_v, now_fn(), f"{kind} {a.proposal}", "current"))
    con.execute("UPDATE ontology_versions SET status='superseded' WHERE version=?", (prev,))
    moved = {t["id"] for t in targets} | set(src)
    for (nid,) in con.execute("SELECT node_id FROM ontology_nodes").fetchall():
        if nid not in src:
            con.execute("INSERT OR IGNORE INTO ontology_migrations(from_version, to_version, old_concept, new_concept, mapping) VALUES (?,?,?,?,?)",
                        (prev, new_v, nid, nid, "same"))
    report = {"proposal": a.proposal, "kind": kind, "version": new_v, "reassigned_events": 0, "reassigned_engrams": 0, "review": []}
    if kind == "split":
        c = src[0]
        for t in targets:
            con.execute("INSERT OR IGNORE INTO ontology_nodes(node_id, tenant_id, class, label, props_json, ontology_version) VALUES (?,?,?,?,?,?)",
                        (t["id"], p["tenant_id"], "Class", t["label"], json.dumps({"keywords": t.get("keywords", []), "split_from": c}, ensure_ascii=False), new_v))
            con.execute("INSERT OR IGNORE INTO ontology_migrations(from_version, to_version, old_concept, new_concept, mapping) VALUES (?,?,?,?,?)",
                        (prev, new_v, c, t["id"], "split_into"))
        con.execute("UPDATE ontology_nodes SET deprecated_in=? WHERE node_id=? AND tenant_id=?", (new_v, c, tenant))
        for eid, tgt in assign.get("events", {}).items():
            l = con.execute("SELECT * FROM current_event_labels WHERE event_id=? AND tenant_id=? AND facet='activity'", (eid, tenant)).fetchone()
            if tgt is None or l is None:
                con.execute("""INSERT INTO review_queue(tenant_id, kind, target_kind, target_id, concept_id, proposal_id, detail, created_at) VALUES (?,?,?,?,?,?,?,?)""",
                            (p["tenant_id"], "split_ambiguous", "event", eid, c, a.proposal, "분할 경계: 하위 개념을 추정하지 않고 검토 대기", now_fn()))
                report["review"].append(eid); continue
            con.execute("""INSERT INTO event_labels(event_id, tenant_id, concept_id, ontology_version, facet, labeler, confidence, supersedes, ts, note)
                           VALUES (?,?,?,?,?,?,?,?,?,?)""", (eid, l["tenant_id"], tgt, new_v, "activity", "human", l["confidence"], l["label_id"], now_fn(), a.proposal))
            report["reassigned_events"] += 1
        for eid, tgt in assign.get("engrams", {}).items():
            bs = [b for b in current_bindings(con, eid, tenant_id=tenant) if b["concept_id"] == c]
            if tgt is None or not bs:
                con.execute("""INSERT INTO review_queue(tenant_id, kind, target_kind, target_id, concept_id, proposal_id, detail, created_at) VALUES (?,?,?,?,?,?,?,?)""",
                            (p["tenant_id"], "split_ambiguous", "engram", eid, c, a.proposal, "분할 경계: 하위 개념을 추정하지 않고 검토 대기", now_fn()))
                report["review"].append(eid); continue
            for b in bs:
                con.execute("""INSERT INTO engram_concepts(engram_id, tenant_id, concept_id, ontology_version, relation, source, supersedes, ts, note)
                               VALUES (?,?,?,?,?,?,?,?,?)""", (eid, b["tenant_id"], tgt, new_v, b["relation"], "split", b["binding_id"], now_fn(), a.proposal))
            con.execute("UPDATE engrams SET ontology_version=? WHERE engram_id=? AND tenant_id=?", (new_v, eid, tenant))
            report["reassigned_engrams"] += 1
    else:  # merge
        t = targets[0]
        con.execute("INSERT OR IGNORE INTO ontology_nodes(node_id, tenant_id, class, label, props_json, ontology_version) VALUES (?,?,?,?,?,?)",
                    (t["id"], p["tenant_id"], "Class", t["label"], json.dumps({"merged_from": src}, ensure_ascii=False), new_v))
        for c in src:
            con.execute("INSERT OR IGNORE INTO ontology_migrations(from_version, to_version, old_concept, new_concept, mapping) VALUES (?,?,?,?,?)",
                        (prev, new_v, c, t["id"], "merged_into"))
            con.execute("UPDATE ontology_nodes SET deprecated_in=? WHERE node_id=? AND tenant_id=?", (new_v, c, tenant))
        for c in src:
            for l in con.execute("SELECT * FROM current_event_labels WHERE concept_id=? AND tenant_id=?", (c, tenant)).fetchall():
                con.execute("""INSERT INTO event_labels(event_id, tenant_id, concept_id, ontology_version, facet, labeler, confidence, supersedes, ts, note)
                               VALUES (?,?,?,?,?,?,?,?,?,?)""", (l["event_id"], l["tenant_id"], t["id"], new_v, l["facet"], "human", l["confidence"], l["label_id"], now_fn(), a.proposal))
                report["reassigned_events"] += 1
            for b in con.execute("SELECT * FROM current_engram_concepts WHERE concept_id=? AND tenant_id=?", (c, tenant)).fetchall():
                con.execute("""INSERT INTO engram_concepts(engram_id, tenant_id, concept_id, ontology_version, relation, source, supersedes, ts, note)
                               VALUES (?,?,?,?,?,?,?,?,?)""", (b["engram_id"], b["tenant_id"], t["id"], new_v, b["relation"], "merge", b["binding_id"], now_fn(), a.proposal))
                con.execute("UPDATE engrams SET ontology_version=? WHERE engram_id=? AND tenant_id=?", (new_v, b["engram_id"], tenant))
                report["reassigned_engrams"] += 1
        # 요지 엔그램: 구성원 규칙을 합친 새 후보. 구성원은 그대로 두고 출처로 연결한다.
        members = json.loads(p["evidence_json"] or "{}").get("member_engrams", [])
        if a.gist and members:
            gid = a.gist
            rules = [require_engram(con, m, tenant_id=tenant) for m in members]
            gist_rule = a.gist_rule or " / ".join(r["rule_content"] for r in rules)
            con.execute("""INSERT OR IGNORE INTO engrams(engram_id, tenant_id, scope, kind, priority, trigger_context, rule_content, strength, status, created_at, last_reactivated, ontology_version, notes)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""", (gid, tenant, rules[0]["scope"], "gist_rule", "normal", f"{t['label']} 관련 작업", gist_rule,
                                                                  min(r["strength"] for r in rules),
                                                                  "candidate", now_fn(), now_fn(), new_v, f"gist of {members} ({a.proposal})"))
            require_engram(con, gid, tenant_id=tenant)   # IGNORE가 다른 테넌트의 같은 id를 남겼을 수 있다
            for m in members:
                con.execute("INSERT OR IGNORE INTO engram_members(gist_engram_id, member_engram_id, proposal_id, ts) VALUES (?,?,?,?)", (gid, m, a.proposal, now_fn()))
                for ev in con.execute("""SELECT ee.event_id, ee.relation FROM engram_evidence ee JOIN events e USING(event_id)
                                         WHERE ee.engram_id=? AND e.tenant_id=?""", (m, tenant)).fetchall():
                    con.execute("INSERT OR IGNORE INTO engram_evidence(engram_id, event_id, relation) VALUES (?,?,?)", (gid, ev[0], ev[1]))
            con.execute("""INSERT INTO engram_concepts(engram_id, tenant_id, concept_id, ontology_version, relation, source, ts, note) VALUES (?,?,?,?,?,?,?,?)""",
                        (gid, tenant, t["id"], new_v, "about", "merge", now_fn(), a.proposal))
            member_raw = " ".join(r["rule_content"] for r in rules)
            cid, drift, score = check_rewrite(con, gid, gist_rule, now_fn, action="merge", reference=member_raw, tenant_id=tenant)
            report["gist"] = {"engram": gid, "members": members, "drift": drift, "score": score}
    con.execute("UPDATE ontology_change_proposals SET status='approved', decided_at=?, applied_version=?, assignments_json=? WHERE proposal_id=? AND tenant_id=?",
                (now_fn(), new_v, json.dumps(assign, ensure_ascii=False), a.proposal, tenant))
    log(con, p["tenant_id"], None, f"ontology-{kind}-approve", json.dumps(report, ensure_ascii=False)[:500])
    con.commit()
    print(json.dumps(report, ensure_ascii=False, indent=1))


def cmd_merge(a, connect, now_fn, log):
    con = TenantConn(connect(a.db), a.tenant)
    if a.action == "propose":
        cs = [c.strip() for c in a.concepts.split(",") if c.strip()]
        if len(cs) < 2:
            sys.exit("병합에는 개념이 2개 이상 필요")
        for c in cs + ([a.into] if a.into else []):
            reject_foreign_concept(con, c)
        member_rows = {e["engram_id"]: e for c in cs for e in concept_engrams(con, c)}
        members = sorted(member_rows)
        # 구성원 규칙끼리의 내용 유사도와 충돌(반박) 여부
        texts = {m: tf(toks(member_rows[m]["rule_content"])) for m in members}
        sims = [cosine(texts[x], texts[y]) for i, x in enumerate(members) for y in members[i + 1:]]
        conflicted = [m for m in members if member_rows[m]["status"] == "suppressed" and con.execute(
            "SELECT 1 FROM feedback WHERE engram_id=? AND tenant_id=? AND verdict='contradict'", (m, con.tenant_id)).fetchone()]
        pid = f"merge-{datetime.datetime.now(KST).strftime('%Y%m%d%H%M%S%f')}"
        into = a.into or "cls:" + "_".join(c.split(":", 1)[-1] for c in cs)[:60]
        ev = {"member_engrams": members, "mean_member_similarity": round(sum(sims) / len(sims), 3) if sims else None, "suppressed_members": conflicted}
        con.execute("""INSERT INTO ontology_change_proposals(proposal_id, tenant_id, kind, source_concepts, target_concepts, evidence_json, created_at)
                       VALUES (?,?,?,?,?,?,?)""", (pid, a.tenant, "merge", json.dumps(cs), json.dumps([{"id": into, "label": a.label or into}], ensure_ascii=False),
                                                  json.dumps(ev, ensure_ascii=False), now_fn()))
        if conflicted:
            con.execute("""INSERT INTO review_queue(tenant_id, kind, target_kind, proposal_id, detail, created_at) VALUES (?,?,?,?,?,?)""",
                        (a.tenant, "merge_conflict", "concept", pid, f"억제된 구성원 엔그램 {conflicted}: 병합 전 검토", now_fn()))
        con.commit()
        print(json.dumps({"proposal": pid, **ev, "into": into}, ensure_ascii=False, indent=1))
        return
    decide(con, a, "merge", now_fn, log)


# ---------------------------------------------------------------- 스키마 빠른 승격
def schema_fit(con, engram_id, *, tenant_id=None):
    """후보 엔그램이 확립된 스키마 개념에 맞는지. 연결된 개념 중 활성 엔그램이 SCHEMA_MIN_ACTIVE 이상인 것이 있으면 적합."""
    tenant = resolve_tenant(con, tenant_id)
    best = (0.0, None)
    for b in current_bindings(con, engram_id, tenant_id=tenant):
        n = con.execute("""SELECT COUNT(DISTINCT c.engram_id) FROM current_engram_concepts c JOIN engrams e USING(engram_id)
                           WHERE c.concept_id=? AND c.tenant_id=? AND e.tenant_id=? AND e.status='active' AND c.engram_id<>?""",
                        (b["concept_id"], tenant, tenant, engram_id)).fetchone()[0]
        fit = 1.0 if n >= SCHEMA_MIN_ACTIVE else n / SCHEMA_MIN_ACTIVE
        if fit > best[0]:
            best = (fit, b["concept_id"])
    return best


def cmd_promote_check(a, connect, now_fn, log):
    con = TenantConn(connect(a.db), a.tenant)
    tenant = con.tenant_id
    if a.engram:
        require_engram(con, a.engram)
    seed_bindings(con, now_fn, tenant)
    out = []
    rows = con.execute("SELECT * FROM engrams WHERE status='candidate' AND tenant_id=?" + (" AND engram_id=?" if a.engram else ""),
                       (tenant, *((a.engram,) if a.engram else ()))).fetchall()
    for r in rows:
        fit, concept = schema_fit(con, r["engram_id"])
        fast = fit >= SCHEMA_FIT_MIN
        need = a.fast_confirms if fast else a.normal_confirms
        passed = con.execute("SELECT evaluation_id FROM evaluations WHERE engram_id=? AND tenant_id=? AND passed=1 ORDER BY ts DESC LIMIT 1", (r["engram_id"], tenant)).fetchone()
        ok = bool(passed) and r["confirm_count"] >= need and r["strength"] >= PROMOTE_MIN_STRENGTH
        item = {"engram": r["engram_id"], "schema_concept": concept, "schema_fit": fit, "path": "schema_fast" if fast else "normal",
                "confirms": r["confirm_count"], "needed_confirms": need, "passed_evaluation": bool(passed), "eligible": ok}
        if ok and a.apply:
            promote_engram(con, r["engram_id"], passed[0], tenant_id=tenant)
            log(con, r["tenant_id"], r["engram_id"], "promote", f"{item['path']} via {passed[0]}")
            item["promoted"] = True
        out.append(item)
    if a.apply:
        con.commit()
    else:
        con.rollback()   # 판정만 할 때는 아무것도 쓰지 않는다
    print(json.dumps(out, ensure_ascii=False, indent=1))


def cmd_drift_check(a, connect, now_fn, log):
    """모든(또는 지정) 엔그램의 현재 규칙을 원본 근거 사건과 대조한다."""
    con = TenantConn(connect(a.db), a.tenant)
    if a.engram:
        require_engram(con, a.engram)
    out = []
    rows = con.execute("SELECT engram_id, rule_content FROM engrams WHERE status IN ('active','candidate') AND tenant_id=?" + (" AND engram_id=?" if a.engram else ""),
                       (con.tenant_id, *((a.engram,) if a.engram else ()))).fetchall()
    for eid, rule in rows:
        cid, drift, score = check_rewrite(con, eid, rule, now_fn, action="audit")
        out.append({"engram": eid, "score": None if score is None else round(score, 2), "drift": drift})
    con.commit()
    flagged = [o for o in out if o["drift"]]
    print(json.dumps({"checked": len(out), "flagged": flagged, "all": out if a.verbose else None}, ensure_ascii=False, indent=1))


def cmd_review(a, connect, now_fn, log):
    con = TenantConn(connect(a.db), a.tenant)
    if a.resolve:
        done = con.execute("UPDATE review_queue SET status=?, resolution=?, resolved_at=? WHERE review_id=? AND tenant_id=?",
                           (a.status, a.resolve, now_fn(), a.review_id, con.tenant_id))
        if done.rowcount != 1:
            raise TenantBoundaryError(f"review {a.review_id} not found in tenant {con.tenant_id}")
        con.commit(); print("updated", a.review_id); return
    for r in con.execute("SELECT * FROM review_queue WHERE status='open' AND tenant_id=? ORDER BY review_id", (con.tenant_id,)).fetchall():
        print(f"{r['review_id']}\t{r['kind']}\t{r['target_kind']}\t{r['target_id']}\t{r['concept_id'] or ''}\t{(r['detail'] or '')[:100]}")
    print("migration_log:", con.execute("SELECT trigger, outcome, COUNT(*) FROM migration_log WHERE tenant_id=? GROUP BY 1,2", (con.tenant_id,)).fetchall())
