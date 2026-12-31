-- Engram store schema (SQLite). OCEL-style events + engrams + ontology + feedback.
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS tenants (
  tenant_id TEXT PRIMARY KEY,          -- e.g. 'default' (owner), 'client:<company>'
  name TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'owner',  -- owner | client | shared
  created_at TEXT NOT NULL
);

-- OCEL-style event log -------------------------------------------------------
CREATE TABLE IF NOT EXISTS events (
  event_id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id),
  activity TEXT NOT NULL,
  ts TEXT,                              -- ISO 8601 with +09:00, NULL if unknown
  ts_quality TEXT,                      -- message_timestamp | carried_from_previous_user_message | file_mtime | unknown
  resource TEXT,                        -- who performed it: user | chuje | geomsu | subagent | orchestrator
  case_id TEXT,                         -- process instance, e.g. exam:integrated-2028
  round INTEGER,
  summary TEXT,                         -- short, secret-scrubbed description
  source_ref TEXT                       -- provenance: transcript position or file path
);
CREATE TABLE IF NOT EXISTS objects (
  object_id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id),
  object_type TEXT NOT NULL,            -- Exam | Round | Item | Passage | Option | Gloss | ReviewVerdict | UserCorrection | Defect | Artifact | Rule | Agent | Tool
  label TEXT
);
CREATE TABLE IF NOT EXISTS event_object (   -- E2O, qualified
  event_id TEXT NOT NULL REFERENCES events(event_id),
  object_id TEXT NOT NULL REFERENCES objects(object_id),
  qualifier TEXT NOT NULL DEFAULT 'related',
  PRIMARY KEY (event_id, object_id, qualifier)
);
CREATE TABLE IF NOT EXISTS object_object (  -- O2O, qualified
  source_id TEXT NOT NULL REFERENCES objects(object_id),
  target_id TEXT NOT NULL REFERENCES objects(object_id),
  qualifier TEXT NOT NULL,
  PRIMARY KEY (source_id, target_id, qualifier)
);

-- Engrams ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS engrams (
  engram_id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id),
  scope TEXT NOT NULL,                  -- role/domain: chuje | geomsu | shared | bookmaking | site
  kind TEXT NOT NULL,                   -- user_rule | review_lesson | process_rule | typeset_rule | delivery_rule
  priority TEXT NOT NULL DEFAULT 'normal', -- critical | high | normal
  trigger_context TEXT NOT NULL,        -- when this engram should be retrieved (cue)
  rule_content TEXT NOT NULL,
  check_method TEXT,                    -- deterministic check or review question
  strength REAL NOT NULL DEFAULT 0.3,   -- 0..1
  status TEXT NOT NULL DEFAULT 'candidate', -- candidate | active | suppressed | retired
  created_at TEXT NOT NULL,
  last_reactivated TEXT,
  reactivation_count INTEGER NOT NULL DEFAULT 0,
  reconsolidation_count INTEGER NOT NULL DEFAULT 0,
  confirm_count INTEGER NOT NULL DEFAULT 0,
  contradict_count INTEGER NOT NULL DEFAULT 0,
  counter_evidence TEXT,
  promoted_by TEXT,                     -- evaluation id that promoted candidate -> active
  supersedes TEXT REFERENCES engrams(engram_id),
  notes TEXT
);
CREATE TABLE IF NOT EXISTS engram_evidence (
  engram_id TEXT NOT NULL REFERENCES engrams(engram_id),
  event_id TEXT NOT NULL REFERENCES events(event_id),
  relation TEXT NOT NULL DEFAULT 'supports', -- supports | contradicts | derived_from | reactivated_by
  PRIMARY KEY (engram_id, event_id, relation)
);
CREATE TABLE IF NOT EXISTS engram_versions (  -- reconsolidation history
  version_id INTEGER PRIMARY KEY AUTOINCREMENT,
  engram_id TEXT NOT NULL REFERENCES engrams(engram_id),
  ts TEXT NOT NULL,
  rule_content TEXT NOT NULL,
  strength REAL NOT NULL,
  status TEXT NOT NULL,
  reason TEXT
);

-- Ontology --------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ontology_nodes (
  node_id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id),
  class TEXT NOT NULL,
  label TEXT NOT NULL,
  props_json TEXT
);
CREATE TABLE IF NOT EXISTS ontology_edges (
  edge_id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id),
  src TEXT NOT NULL REFERENCES ontology_nodes(node_id),
  rel TEXT NOT NULL,
  dst TEXT NOT NULL REFERENCES ontology_nodes(node_id),
  weight REAL DEFAULT 1.0,
  props_json TEXT
);

-- Feedback --------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS feedback (
  feedback_id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id),
  engram_id TEXT REFERENCES engrams(engram_id),
  source TEXT NOT NULL,                 -- user | blind_solver | client_company | lint | evaluation
  verdict TEXT NOT NULL,                -- confirm | contradict | refine | retire | reactivate
  note TEXT,
  replacement_rule TEXT,
  ts TEXT NOT NULL,
  applied INTEGER NOT NULL DEFAULT 0
);

-- Evaluation gate -------------------------------------------------------------
CREATE TABLE IF NOT EXISTS evaluations (
  evaluation_id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id),
  engram_id TEXT NOT NULL REFERENCES engrams(engram_id),
  metric TEXT NOT NULL,
  baseline_value REAL,
  treatment_value REAL,
  passed INTEGER NOT NULL,              -- 1 = candidate may be promoted
  ts TEXT NOT NULL,
  note TEXT
);

CREATE TABLE IF NOT EXISTS update_log (
  log_id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  tenant_id TEXT,
  engram_id TEXT,
  action TEXT NOT NULL,
  detail TEXT
);


-- =====================================================================
-- v2: 생체 기억 대응 + 포착 시 라벨링(schema-on-write) + 버전 온톨로지 + 수면(공고화) 배치
-- 모든 문장은 IF NOT EXISTS 이므로 기존 DB에 init을 다시 실행해도 안전하다.
-- =====================================================================

-- 버전 온톨로지 ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS ontology_versions (
  version TEXT PRIMARY KEY,             -- e.g. 'v1', 'v2'
  created_at TEXT NOT NULL,
  note TEXT,
  status TEXT NOT NULL DEFAULT 'current' -- current | superseded
);
CREATE TABLE IF NOT EXISTS ontology_migrations (  -- 이전 버전 개념 -> 새 버전 개념
  migration_id INTEGER PRIMARY KEY AUTOINCREMENT,
  from_version TEXT NOT NULL REFERENCES ontology_versions(version),
  to_version TEXT NOT NULL REFERENCES ontology_versions(version),
  old_concept TEXT NOT NULL,
  new_concept TEXT NOT NULL,
  mapping TEXT NOT NULL DEFAULT 'same',  -- same | renamed | merged_into | split_into | deprecated
  note TEXT,
  UNIQUE (from_version, to_version, old_concept, new_concept)
);

-- 포착 시 라벨 (통제 어휘 = 온톨로지 개념 id, 또는 'unclassified') ----------
CREATE TABLE IF NOT EXISTS event_labels (
  label_id INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id TEXT NOT NULL REFERENCES events(event_id),
  tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id),
  concept_id TEXT NOT NULL,              -- ontology_nodes.node_id (그 버전에서 유효) 또는 'unclassified'
  ontology_version TEXT NOT NULL REFERENCES ontology_versions(version),
  facet TEXT NOT NULL DEFAULT 'activity',-- activity | object | defect | topic
  labeler TEXT NOT NULL DEFAULT 'capture_rule', -- capture_rule | human | llm | cron_relabel
  confidence REAL DEFAULT 1.0,
  supersedes INTEGER REFERENCES event_labels(label_id), -- 재라벨링이면 이전 label_id
  ts TEXT NOT NULL,
  note TEXT
);
CREATE INDEX IF NOT EXISTS ix_event_labels_event ON event_labels(event_id);
CREATE INDEX IF NOT EXISTS ix_event_labels_concept ON event_labels(concept_id);

-- 현재 유효 라벨: 다른 라벨이 supersedes로 가리키지 않는 라벨
CREATE VIEW IF NOT EXISTS current_event_labels AS
SELECT l.* FROM event_labels l
WHERE NOT EXISTS (SELECT 1 FROM event_labels n WHERE n.supersedes = l.label_id);

-- 원본 이벤트는 추가 전용(append-only). 수정·삭제 금지. 라벨은 별도 테이블에만 쓴다.
CREATE TRIGGER IF NOT EXISTS events_append_only_update BEFORE UPDATE ON events
BEGIN SELECT RAISE(ABORT, 'events are append-only: relabel via event_labels'); END;
CREATE TRIGGER IF NOT EXISTS events_append_only_delete BEFORE DELETE ON events
BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS event_labels_append_only_update BEFORE UPDATE ON event_labels
BEGIN SELECT RAISE(ABORT, 'event_labels are append-only: insert a new label row'); END;
CREATE TRIGGER IF NOT EXISTS event_labels_append_only_delete BEFORE DELETE ON event_labels
BEGIN SELECT RAISE(ABORT, 'event_labels are append-only'); END;

-- 온톨로지에 없는 사건의 보관 칸. 정리(consolidate)가 새 개념 후보를 캔다.
CREATE VIEW IF NOT EXISTS unclassified_events AS
SELECT e.* FROM events e
JOIN current_event_labels l ON l.event_id = e.event_id
WHERE l.concept_id = 'unclassified';

CREATE TABLE IF NOT EXISTS concept_candidates (   -- 온톨로지 진화 후보 (사람이 승인해야 반영)
  candidate_id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id),
  proposed_label TEXT NOT NULL,
  support_count INTEGER NOT NULL,
  evidence_event_ids TEXT NOT NULL,      -- JSON array
  status TEXT NOT NULL DEFAULT 'proposed', -- proposed | accepted | rejected
  run_id TEXT,
  created_at TEXT NOT NULL
);

-- 시냅스 태깅: 교정·피드백이 붙은 사건만 장기화 후보 ------------------------
CREATE TABLE IF NOT EXISTS event_tags (
  event_id TEXT NOT NULL REFERENCES events(event_id),
  tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id),
  tag_source TEXT NOT NULL,              -- user_correction | user_instruction | blind_solver | client_company | lint | revision | lesson
  salience REAL NOT NULL DEFAULT 1.0,    -- 사용자 교정 1.0, 블라인드 검수 0.7 등
  tagged_at TEXT NOT NULL,
  PRIMARY KEY (event_id, tag_source)
);

-- 사용(인출·확인) 이력: ACT-R 기저 활성화 계산용 -----------------------------
CREATE TABLE IF NOT EXISTS engram_uses (
  use_id INTEGER PRIMARY KEY AUTOINCREMENT,
  engram_id TEXT NOT NULL REFERENCES engrams(engram_id),
  tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id),
  ts TEXT NOT NULL,
  kind TEXT NOT NULL,                    -- created | evidence | confirm | reactivate | retrieved | exported | consolidated_replay
  ref TEXT
);
CREATE INDEX IF NOT EXISTS ix_engram_uses ON engram_uses(engram_id, ts);

-- 재공고화 창 밖의 수정 요청은 바로 덮어쓰지 않고 대기시킨다.
CREATE TABLE IF NOT EXISTS pending_refinements (
  pending_id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id),
  engram_id TEXT NOT NULL REFERENCES engrams(engram_id),
  feedback_id TEXT,
  replacement_rule TEXT NOT NULL,
  source TEXT NOT NULL,
  ts TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending' -- pending | applied | dropped
);

-- 수면 = 오프라인 공고화 배치 실행 기록 --------------------------------------
CREATE TABLE IF NOT EXISTS consolidation_runs (
  run_id TEXT PRIMARY KEY,
  tenant_id TEXT,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  dry_run INTEGER NOT NULL DEFAULT 0,
  report_json TEXT
);

-- 사건·피드백의 시간 특징 (시간대, 간격). 생체리듬 가설은 참고용이며 이 열은 기록만 한다.
CREATE TABLE IF NOT EXISTS event_time_features (
  event_id TEXT PRIMARY KEY REFERENCES events(event_id),
  local_hour INTEGER,                    -- 0..23, KST
  weekday INTEGER,                       -- 0=월
  tod_bin TEXT,                          -- night 00-06 | morning 06-12 | afternoon 12-18 | evening 18-24
  reliable INTEGER NOT NULL DEFAULT 0    -- ts_quality가 message_timestamp일 때만 1
);
CREATE TABLE IF NOT EXISTS feedback_time_features (
  feedback_id TEXT PRIMARY KEY REFERENCES feedback(feedback_id),
  local_hour INTEGER,
  tod_bin TEXT,
  spacing_days REAL                      -- 같은 엔그램의 직전 피드백 이후 경과일
);


-- =====================================================================
-- v3: 뇌의 개념 갱신 대응 — 인출 시 지연 이전, 개념 분할·병합, 스키마 빠른 승격, 왜곡 검사
-- =====================================================================

-- 엔그램 ↔ 개념 연결 (버전 포함, 추가 전용: 바뀌면 새 행이 이전 행을 supersedes)
CREATE TABLE IF NOT EXISTS engram_concepts (
  binding_id INTEGER PRIMARY KEY AUTOINCREMENT,
  engram_id TEXT NOT NULL REFERENCES engrams(engram_id),
  tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id),
  concept_id TEXT NOT NULL,
  ontology_version TEXT NOT NULL,
  relation TEXT NOT NULL DEFAULT 'prevents',   -- prevents | about | applies_to
  source TEXT NOT NULL DEFAULT 'ontology_edge', -- ontology_edge | capture | lazy_migration | cron_migration | split | merge | revert | manual
  supersedes INTEGER REFERENCES engram_concepts(binding_id),
  migration_id INTEGER,                         -- 이전에 사용한 ontology_migrations.migration_id
  ts TEXT NOT NULL,
  note TEXT
);
CREATE INDEX IF NOT EXISTS ix_engram_concepts ON engram_concepts(engram_id);
CREATE TRIGGER IF NOT EXISTS engram_concepts_append_only_update BEFORE UPDATE ON engram_concepts
BEGIN SELECT RAISE(ABORT, 'engram_concepts are append-only'); END;
CREATE TRIGGER IF NOT EXISTS engram_concepts_append_only_delete BEFORE DELETE ON engram_concepts
BEGIN SELECT RAISE(ABORT, 'engram_concepts are append-only'); END;
CREATE VIEW IF NOT EXISTS current_engram_concepts AS
SELECT b.* FROM engram_concepts b
WHERE NOT EXISTS (SELECT 1 FROM engram_concepts n WHERE n.supersedes = b.binding_id);

-- 이전(migration) 기록: 이전 개념·버전·매핑 id를 남겨 되돌릴 수 있게 한다
CREATE TABLE IF NOT EXISTS migration_log (
  migration_log_id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  trigger TEXT NOT NULL,              -- retrieval | cron | split | merge | revert
  tenant_id TEXT,
  target_kind TEXT NOT NULL,          -- engram | event
  target_id TEXT NOT NULL,
  relation TEXT,
  old_concept TEXT NOT NULL,
  old_version TEXT NOT NULL,
  new_concept TEXT,
  new_version TEXT NOT NULL,
  mapping_ids TEXT,                   -- JSON array of ontology_migrations.migration_id
  mapping_kind TEXT,                  -- same | renamed | split_into | merged_into | deprecated | none
  outcome TEXT NOT NULL,              -- migrated | review | unchanged
  old_binding_id INTEGER,             -- 이전 전 연결/라벨 행 id
  new_binding_id INTEGER,             -- 이전 후 새 행 id
  reconsolidation_window_until TEXT,  -- 인출로 열린 재공고화 창
  provenance TEXT,                    -- JSON: 매핑 경로, 근거 사건 등
  drift_check_id INTEGER,
  reverted_by INTEGER                 -- 되돌린 migration_log_id
);

-- 검토 대기열: 분할 경계의 모호한 사건, 매핑 없는 개념, 왜곡 의심
CREATE TABLE IF NOT EXISTS review_queue (
  review_id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT,
  kind TEXT NOT NULL,                 -- split_ambiguous | merge_conflict | unmapped_concept | drift | deprecated_concept
  target_kind TEXT,                   -- engram | event | concept
  target_id TEXT,
  concept_id TEXT,
  proposal_id TEXT,
  detail TEXT,
  status TEXT NOT NULL DEFAULT 'open', -- open | resolved | dismissed
  resolution TEXT,
  created_at TEXT NOT NULL,
  resolved_at TEXT
);

-- 개념 분할·병합 제안 (사람이 승인해야 반영)
CREATE TABLE IF NOT EXISTS ontology_change_proposals (
  proposal_id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL,
  kind TEXT NOT NULL,                 -- split | merge
  source_concepts TEXT NOT NULL,      -- JSON array
  target_concepts TEXT NOT NULL,      -- JSON array of {id, label, keywords[]}
  evidence_json TEXT,                 -- 군집, 거리, 충돌 결과 등
  assignments_json TEXT,              -- JSON: {events:{event:[concept|null]}, engrams:{engram:[concept|null]}}
  status TEXT NOT NULL DEFAULT 'proposed', -- proposed | approved | rejected | reverted
  created_at TEXT NOT NULL,
  decided_at TEXT,
  applied_version TEXT,
  note TEXT
);

-- 병합으로 생긴 요지 엔그램의 구성원 출처
CREATE TABLE IF NOT EXISTS engram_members (
  gist_engram_id TEXT NOT NULL REFERENCES engrams(engram_id),
  member_engram_id TEXT NOT NULL REFERENCES engrams(engram_id),
  proposal_id TEXT,
  ts TEXT NOT NULL,
  PRIMARY KEY (gist_engram_id, member_engram_id)
);

-- 왜곡 검사: 이전·재작성 결과를 원본 사건에서 다시 도출해 대조
CREATE TABLE IF NOT EXISTS derivation_checks (
  check_id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  subject_kind TEXT NOT NULL,         -- engram | event
  subject_id TEXT NOT NULL,
  action TEXT NOT NULL,               -- migrate | rewrite | split | merge | audit
  evidence_event_ids TEXT,
  expected TEXT,                      -- 원본 사건에서 다시 도출한 개념/내용
  observed TEXT,                      -- 이전·재작성 후 개념/내용
  score REAL,
  drift INTEGER NOT NULL,             -- 1 = 표류 의심
  detail TEXT
);

-- v3 추가: 재작성 왜곡 검사용 기준 규칙 (엔그램마다 처음 검사할 때의 규칙을 한 번만 기록)
CREATE TABLE IF NOT EXISTS engram_rule_baseline (
  engram_id TEXT PRIMARY KEY REFERENCES engrams(engram_id),
  rule_content TEXT NOT NULL,
  captured_at TEXT NOT NULL
);
