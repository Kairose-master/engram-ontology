# Engram 온톨로지

**LLM 에이전트 메모리**를 위한 공개 어휘입니다. W3C 표준인 [PROV-O](https://www.w3.org/TR/prov-o/)(출처 기술)와 [SKOS](https://www.w3.org/TR/skos-reference/)(개념 기술)를 바탕으로 하고, 검증에는 [SHACL](https://www.w3.org/TR/shacl/)을 씁니다.

[English README](README.md)

## 동기

에이전트 메모리 시스템은 보통 텍스트 조각이나 추출한 사실을 저장합니다. 반면 기억이 *어디에서* 왔는지, *얼마나 강하게* 뒷받침되는지, 사용된 뒤 *어떻게* 바뀌었는지, 라벨이 개념 체계의 *어느 버전*에 속하는지를 공통의 기계 판독 형식으로 기록하는 경우는 드뭅니다.

Engram 온톨로지는 기존 표준을 조금 확장해 이를 기술합니다.

- **원본 사건(Raw event)** 은 수정할 수 없는 추가 전용 출처 개체로 보존합니다.
- **엔그램(Engram)** 은 원본 사건에서 도출한 기억 단위입니다. 강도, 생애 주기 상태, 근거 연결을 가집니다.
- **공고화, 인출, 재공고화** 는 출처 활동으로 기록하므로 기억의 변경 이력이 남습니다.
- **개념** 은 **버전별 개념 체계** 에 속합니다. 버전 사이의 분할과 병합은 SKOS 매핑 관계를 쓰고 자체 출처를 가진 **개념 매핑** 으로 기록합니다.
- **지연 이전(Lazy migration)** 은 엔그램이 인출되는 때처럼 필요할 때만 개념 연결을 새 체계 버전으로 옮기고, 이전 연결은 남깁니다.
- **피드백** 은 신뢰 수준을 가지며, 쓰기는 서명된 **영수증** 으로 확인할 수 있습니다.
- **평가 관문(Evaluation gate)** 은 후보 엔그램을 활성 기억으로 올린 이유를 기록합니다.

### 생체 기억 비유와 그 한계

*엔그램* 이라는 이름은 기억 연구에서 왔습니다. 경험이 신경계에 남기는 물리적 흔적을 가리키는 말입니다(Josselyn and Tonegawa, "Memory engrams: Recalling the past and imagining the future", *Science*, 2020, [doi:10.1126/science.aaw4325](https://doi.org/10.1126/science.aaw4325)). 공고화, 인출 뒤의 재공고화, 요지 형성 같은 개념이 이 설계의 일부를 떠올리게 했습니다.

비유에는 분명한 한계가 있습니다.

- 생물학적 엔그램은 물리적 기질입니다. 이 어휘의 엔그램은 근거를 가리키는 **기록** 입니다. 소프트웨어 기억이 뇌처럼 작동한다고 주장하지 않습니다.
- 신경과학 결과는 특정 실험 조건에서 나온 것입니다. 여기서는 설계 아이디어의 출처일 뿐, 특정 소프트웨어 규칙이 옳다는 근거가 아닙니다.
- 뇌와 달리 이 설계는 원본 사건을 바꾸지 않고, 모든 개념 변경을 검토하고 되돌릴 수 있는 매핑으로 기록합니다.

## 네임스페이스

```
https://kairose-master.github.io/engram-ontology/ns#
```

접두어는 `eng:` 입니다.

이 네임스페이스 IRI는 이 저장소의 GitHub Pages 주소이며, 용어마다 앵커가 있는 [네임스페이스 문서](https://kairose-master.github.io/engram-ontology/ns/)가 게시되어 있습니다(Turtle: [ns.ttl](https://kairose-master.github.io/engram-ontology/ns.ttl)). w3id.org 같은 **영구 식별자로 등록되지 않았으므로** 1.0 전에 주소가 바뀔 수 있습니다.

## 파일

| 경로 | 내용 | 라이선스 |
|---|---|---|
| `ontology/engram.ttl` | 어휘 (OWL/RDFS) | CC BY 4.0 |
| `shapes/engram.shacl.ttl` | SHACL 규칙 | CC BY 4.0 |
| `examples/` | 합성 예제 (Turtle) | CC BY 4.0 |
| `tools/` | SHACL 검증, 근거 대조, SQLite→RDF 내보내기 | Apache-2.0 |
| `tests/` | pytest 시험 | Apache-2.0 |

## 용어

### 클래스

| 용어 | 상위 클래스 | 뜻 |
|---|---|---|
| `eng:RawEvent` | `prov:Entity` | 일어난 일을 기록한, 수정할 수 없는 추가 전용 기록 |
| `eng:Engram` | `prov:Entity` | 원본 사건에서 도출하며, 발동 맥락에서 인출되는 기억 단위 |
| `eng:GistEngram` | `eng:Engram` | 구성원 엔그램을 요약한 엔그램 (예: 병합 뒤) |
| `eng:EngramVersion` | `prov:Entity` | 재공고화로 다시 쓰이기 전 엔그램의 스냅숏 |
| `eng:EventLabel` | `prov:Entity` | 한 체계 버전의 개념을 가리키는 원본 사건의 라벨 |
| `eng:ConceptBinding` | `prov:Entity` | 엔그램과 한 체계 버전 개념 사이의 연결 |
| `eng:CaptureLabeling` | `prov:Activity` | 포착 시점에 현재 체계 버전으로 사건에 라벨을 붙이는 활동 |
| `eng:Consolidation` | `prov:Activity` | 기억을 안정시키는 오프라인 배치 |
| `eng:Retrieval` | `prov:Activity` | 단서나 과제에 맞는 엔그램 선택 |
| `eng:Reconsolidation` | `prov:Activity` | 인출 뒤 엔그램을 갱신하고 이전 버전을 보존 |
| `eng:LazyMigration` | `prov:Activity` | 필요할 때 연결이나 라벨을 새 체계 버전으로 옮김 |
| `eng:MigrationReversal` | `prov:Activity` | 이전 연결을 새로 추가해 기록된 이전을 되돌림 |
| `eng:DerivationCheck` | `prov:Activity` | 이전·재작성 결과를 원본 사건과 대조해 표류 검사 |
| `eng:EvalGate` | `prov:Activity` | 후보 엔그램의 승격 여부 결정 |
| `eng:Evaluation` | `prov:Entity` | 통과·실패 결과가 있는 엔그램 시험 기록 |
| `eng:ConceptSchemeVersion` | `skos:ConceptScheme` | 개념 체계의 한 버전 |
| `eng:Concept` | `skos:Concept` | 한 체계 버전에 속한 개념 |
| `eng:UnclassifiedConcept` | `eng:Concept` | 맞는 개념이 없는 사건을 위한 자리표시 개념 |
| `eng:ConceptMapping` | `prov:Entity` | 두 체계 버전의 개념 사이를 잇는 구체화된 매핑 |
| `eng:ConceptChangeProposal` | `prov:Entity` | 승인 뒤에만 반영되는 분할·병합 제안 |
| `eng:ConceptCandidate` | `prov:Entity` | 미분류 사건 등에서 찾은 새 개념 후보 |
| `eng:Feedback` | `prov:Entity` | 신뢰 수준이 붙은, 엔그램에 대한 진술 |
| `eng:Receipt` | `prov:Entity` | 서비스가 요청을 어떻게 처리했는지 적은 서명 기록 |
| `eng:Tenant` | `prov:Agent` | 기억 기록의 소유자 |

### 기억 상태 속성

| 용어 | 종류 | 뜻 |
|---|---|---|
| `eng:strength` | 데이터 (decimal, 0..1) | 근거가 엔그램을 얼마나 뒷받침하는지 |
| `eng:activation` | 데이터 (decimal) | 사용 빈도와 최근성으로 본 인출 가능성 |
| `eng:stabilityDays` | 데이터 (decimal) | 강도 감쇠에 쓰는 반감기(일) |
| `eng:lastRetrieved` | 데이터 (dateTime) | 마지막 인출 시각 |
| `eng:reconsolidationWindowEnd` | 데이터 (dateTime) | 엔그램이 수정에 열려 있는 기간의 끝 |
| `eng:status` | 객체 | `eng:candidate`, `eng:active`, `eng:archived` |
| `eng:tenant` | 객체 | 소유 테넌트 |
| `eng:triggerContext` | 데이터 (string) | 엔그램을 인출해야 하는 단서 |
| `eng:content` | 데이터 (string) | 엔그램, 엔그램 버전, 거부된 주장 또는 원본 사건의 텍스트 |
| `eng:immutable` | 데이터 (boolean) | 추가 전용 기록 표시 |
| `eng:hasEvidence` | 객체 (`prov:wasDerivedFrom`의 하위 속성) | 엔그램의 근거가 되는 원본 사건 |
| `eng:promotedBy` | 객체 | 엔그램을 승격한 평가 관문 |
| `eng:salience` | 데이터 (decimal) | 원본 사건에 붙은 태그의 현저성 |

### 라벨, 개념, 이전 속성

| 용어 | 뜻 |
|---|---|
| `eng:labelOf`, `eng:hasLabel`, `eng:labeledWith` | 라벨을 사건·개념과 연결 |
| `eng:bindingOf`, `eng:boundConcept` | 연결을 엔그램·개념과 연결 |
| `eng:inSchemeVersion` | 라벨이나 연결을 만든 체계 버전 |
| `eng:supersedes` | 새 라벨·연결·엔그램이 대체한 이전 기록을 가리킴 |
| `eng:mappingSource`, `eng:mappingTarget` | 매핑이 잇는 개념 |
| `eng:sourceSchemeVersion`, `eng:targetSchemeVersion` | 매핑이 잇는 두 체계 버전 |
| `eng:mappingKind` | `eng:same`, `eng:renamed`, `eng:splitInto`, `eng:mergedInto`, `eng:deprecated` |
| `eng:skosMappingRelation` | 매핑을 표현하는 SKOS 매핑 속성 |
| `eng:fromProposal` | 매핑이나 체계 버전을 만든 승인된 제안 |
| `eng:migrationTrigger`, `eng:migrationOutcome` | 지연 이전의 원인과 결과 |
| `eng:migratedBinding`, `eng:resultingBinding`, `eng:usedMapping` | 이전에 관여한 연결과 매핑 |
| `eng:triggeredBy` | 다른 활동을 일으킨 활동 |
| `eng:deprecatedIn` | 개념이 폐기된 체계 버전 |
| `eng:schemeStatus` | `current` 또는 `superseded` |

매핑 종류와 SKOS의 대응:

| 매핑 종류 | SKOS 트리플 |
|---|---|
| `eng:same`, `eng:renamed` | 원 개념 `skos:exactMatch` 대상 개념 |
| `eng:splitInto` | 원 개념 `skos:narrowMatch` 대상 개념 (각 부분은 전체보다 좁음) |
| `eng:mergedInto` | 원 개념 `skos:broadMatch` 대상 개념 (요지는 각 부분보다 넓음) |
| `eng:deprecated` | 대상 없음 |

### 피드백, 영수증, 관문 속성

| 용어 | 뜻 |
|---|---|
| `eng:feedbackAbout`, `eng:feedbackVerdict` | 피드백 대상 엔그램과 판정 (`eng:confirm`, `eng:contradict`, `eng:refine`, `eng:retire`, `eng:reactivate`) |
| `eng:trustLevel` | `eng:untrustedData`, `eng:reviewedData`, `eng:operatorData` |
| `eng:applied` | 피드백 반영 여부 |
| `eng:receiptFor`, `eng:requestDigest`, `eng:signatureAlgorithm`, `eng:signatureValue`, `eng:receiptOutcome` | 영수증 내용 |
| `eng:evaluationOf`, `eng:evaluationPassed`, `eng:metric`, `eng:baselineValue`, `eng:treatmentValue` | 평가 내용 |
| `eng:gateSubject`, `eng:usedEvaluation`, `eng:gateDecision`, `eng:promotionPath` | 평가 관문 내용 |
| `eng:driftDetected`, `eng:checkedSubject` | 도출 검사 내용 |

### 근거 구절과 거부된 주장

| 용어 | 뜻 |
|---|---|
| `eng:EvidenceSegment` | 원본 사건에서 인용한 구절. `prov:Entity`이자 `oa:SpecificResource` |
| `eng:EvidenceCheck` | 인용문을 원문과 대조하는 `prov:Activity` |
| `eng:RejectedClaim` | 거부 사유와 함께 보존하는 `prov:Entity`. 기억으로 인출하지 않음 |
| `eng:hasEvidenceSegment` | 엔그램을 뒷받침하는 근거 구절 |
| `eng:citedSegment` | 거부된 주장이 인용한 구절(있는 경우) |
| `eng:checkedSegment` | 근거 검사에서 대조한 구절 |
| `eng:verificationStatus`, `eng:VerificationStatus` | `eng:verbatim`(원문 일치), `eng:normalizedMatch`(정규화 후 일치), `eng:notFound`(찾지 못함), `eng:unchecked`(미검사) |
| `eng:rejectionReason`, `eng:RejectionReason` | `eng:evidenceNotFound`, `eng:sourceMissing`, `eng:schemaViolation`, `eng:conflictingClaim`, `eng:unresolvedReference` 또는 해당 클래스로 선언한 다른 사유 |
| `eng:page`, `eng:line` | 원본의 페이지와 구절 시작 줄. 각각 1부터 세며 생략 가능 |

[PROV-O](https://www.w3.org/TR/prov-o/)의 `prov:wasDerivedFrom`으로 엔그램을 원본 사건에 연결하고, `prov:wasQuotedFrom`으로 구절의 인용 출처를 기록할 수 있습니다. [웹 어노테이션 데이터 모델](https://www.w3.org/TR/annotation-model/)의 `oa:`(`http://www.w3.org/ns/oa#`)에서 `oa:hasSource`와 `oa:hasSelector`를 사용합니다. 인용 선택자는 `oa:exact`에 인용문을 담고 앞뒤 문맥을 `oa:prefix`와 `oa:suffix`로 덧붙일 수 있습니다. 위치 선택자는 유니코드 코드 포인트를 0부터 세며, `oa:start`는 포함하고 `oa:end`는 포함하지 않습니다. 인용문이 원문에 있다는 사실은 그 인용문이 주장을 뒷받침한다는 보장은 아닙니다.

`ontology/engram.ttl` 의 모든 용어에는 `rdfs:comment` 가 있고, 시험이 이를 확인합니다.

## SHACL 규칙

`shapes/engram.shacl.ttl` 은 다음을 포함해 검사합니다.

- 원본 사건은 `eng:immutable true` 로 표시되고 테넌트에 속한다.
- 모든 엔그램은 원본 사건 하나 이상에서 도출되고, 강도는 0과 1 사이이며, 상태가 유효하다.
- 활성 엔그램은 자신을 승격한 평가 관문을 기록한다.
- 라벨과 연결은 자기 체계 버전의 개념을 쓴다(미분류 개념은 예외).
- 모든 개념 매핑은 서로 다른 두 체계 버전을 잇고, 대상 버전은 원 버전의 개정판이며, 출처가 있고, SKOS 매핑 관계가 매핑 종류와 맞는다.
- 완료된 지연 이전은 사용한 매핑과, 이전 연결을 대체하는 새 연결을 기록한다.
- 신뢰하지 않는 피드백은 반영됨으로 표시되지 않는다.
- 영수증은 서명되어 있고 발급자를 밝힌다.
- 평가 관문은 같은 엔그램에 대해 통과한 평가를 사용했을 때만 승격한다.
- 근거 구절은 원본 사건 하나와 인용 또는 위치 선택자를 가져야 한다. 엔그램에 구절은 필수가 아니지만, `eng:notFound`로 표시되거나 도출에 쓰이지 않은 사건의 구절을 연결할 수 없다.
- 거부된 주장은 테넌트에 속하고 사유 하나와 주장 내용 또는 인용 구절을 가져야 하며, 엔그램으로도 분류될 수 없다.

시간 흐름 속의 불변성은 RDF 스냅숏 하나로는 검사할 수 없습니다. 규칙은 명시적 표시를 요구하고, 수정·삭제를 거부하는 데이터베이스 트리거 등으로 추가 전용을 강제하는 일은 저장소가 맡습니다.

## 예제

모든 예제는 **합성** 입니다.

- [`examples/support-agent.ttl`](examples/support-agent.ttl): 일반적인 고객 지원 에이전트. 포착 시 라벨링(미분류 사건과 개념 후보 포함), 사건에서 도출한 엔그램, 평가 관문 승격, "refund request" 개념의 분할과 매핑, 인출 시 지연 이전(정상 이전 하나와 검토로 보낸 모호한 분할 하나), 이전 버전을 남기는 재공고화, 신뢰하지 않는 자료로 표시된 고객사 피드백과 서명 영수증을 보여 줍니다.
- [`examples/coding-agent.ttl`](examples/coding-agent.ttl): 일반적인 코딩 에이전트. 두 개념을 요지 개념으로 병합, 구성원 엔그램을 가진 요지 엔그램, 예약 실행 지연 이전, 보관된 엔그램을 보여 줍니다.
- [`examples/evidence-grounding.ttl`](examples/evidence-grounding.ttl): 원문 그대로 일치하는 근거와 정규화 후 일치하는 근거, 검사 기록, 사유와 함께 남긴 거부된 주장을 보여 줍니다. [SPARQL 질의](examples/queries/)로 인용과 거부된 주장을 조회하고 검토가 필요한 인용을 찾을 수 있습니다.

## 도구

[tools/README.md](tools/README.md) 를 보십시오.

```bash
pip install -e ".[test]"
python -m engram_ontology validate examples/*.ttl
python -m engram_ontology check-evidence examples/evidence-grounding.ttl
python -m engram_ontology export path/to/store.db -o export.ttl
python -m pytest -q
```

## 관련 연구와 프로젝트

| 대상 | 내용 | 이 어휘와의 관계 |
|---|---|---|
| [PROV-O](https://www.w3.org/TR/prov-o/) (W3C 권고) | 개체, 활동, 행위자의 출처 | 그대로 재사용: 사건과 엔그램은 `prov:Entity`, 기억 과정은 `prov:Activity`, 개정은 `prov:wasRevisionOf` |
| [SKOS](https://www.w3.org/TR/skos-reference/) (W3C 권고) | 개념 체계와 매핑 관계 | 그대로 재사용: 개념, 체계 버전, `skos:exactMatch`, `skos:broadMatch`, `skos:narrowMatch` |
| [SHACL](https://www.w3.org/TR/shacl/) (W3C 권고) | RDF 제약 언어 | 이 저장소의 규칙에 사용 |
| [Session Graph](https://ceur-ws.org/Vol-4293/paper34.pdf) (Shimizu, CEUR-WS Vol-4293, paper 34) | PROV-O, SKOS 등 기존 표준을 조합한, AI 보조 개발용 출처 인식 의미 메모리 계층. SPARQL로 검색 | 에이전트 메모리에 표준을 조합한다는 접근을 공유합니다. 이 어휘는 기억의 변화와 개념 버전 관리를 더합니다. |
| [DORY SKOS 기억 정의 시소러스](https://arxiv.org/abs/2612.26458) | 인간, 조직, 에이전트의 기억 정의를 모은 SKOS 시소러스 | 용어 자원입니다. 이 어휘의 용어를 여기에 대응시킬 수 있습니다. |
| [AgentO](https://agentic-patterns.github.io/) | PROV-O, P-Plan 등을 바탕으로 한 에이전트 AI 시스템 OWL 온톨로지. `Memory` 클래스를 "past information for reasoning support"로 설명 | 기억을 클래스 하나로 다룹니다. 이 어휘는 기억 기록의 내부 구조와 생애 주기를 기술합니다. |
| [Graphiti](https://github.com/getzep/graphiti) | 시간 지식 그래프를 만드는 프레임워크라고 스스로를 설명 | 시간 유효성을 다룹니다. |
| [TrustGraph](https://github.com/trustgraph-ai/trustgraph) | 온톨로지 중심 AI 인프라 | 이 어휘를 올릴 수 있는 후보입니다. |

우리가 아는 한, 이 가운데 **기억 강도, 공고화와 재공고화, 인출 시 지연 이전, 온톨로지 버전 사이의 개념 매핑을 함께** 모델링한 것은 없습니다. 이 어휘는 그 빈자리를 채우려 합니다. 이 비교는 위에 링크한 공개 설명을 바탕으로 합니다.

## 연동 (계획)

아래 어댑터는 향후 과제이며 아직 구현하지 않았습니다.

- **Graphiti**: Graphiti 그래프와 이 어휘 사이의 내보내기·가져오기
- **TrustGraph**: 이 어휘와 규칙을 TrustGraph에 적재
- **DORY 매핑**: 이 어휘의 용어를 DORY 시소러스에 대응

제안과 기여를 환영합니다. 이 저장소에 이슈를 남겨 주십시오.

## 라이선스

이 저장소는 두 라이선스를 씁니다.

- **온톨로지, 규칙, 예제** (`ontology/`, `shapes/`, `examples/`): [CC BY 4.0](LICENSE-CC-BY-4.0.txt). 출처를 밝히면 상업적 이용을 포함해 공유하고 수정할 수 있습니다.
- **코드** (`tools/`, `tests/`, `.github/`): [Apache License 2.0](LICENSE).

문서 파일은 CC BY 4.0을 따릅니다.

## 인용

[CITATION.cff](CITATION.cff) 를 보십시오. 저자: 장진우 (Jinwoo Jang), GitHub [Kairose-master](https://github.com/Kairose-master).

## 상태

0.2.0 초안입니다. 1.0 전에 용어가 바뀔 수 있습니다.

## 엔진

참조 구현(SQLite 저장소, 공고화, 개념 변화 처리, stdio MCP 서버)은 [`engine/`](engine/)에 있습니다. Apache-2.0 라이선스입니다.
