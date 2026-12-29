import hashlib
import sqlite3
from pathlib import Path

import pytest
from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import RDF, XSD

from engram_ontology import ENG
from engram_ontology.export_sqlite import export
from engram_ontology.validate import validate_files
from synthetic_store import build

ROOT = Path(__file__).resolve().parents[1]
E = Namespace(ENG)
EXAMPLES = sorted((ROOT / "examples").glob("*.ttl"))


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# ---------- ontology and shapes ----------

def test_ontology_parses():
    g = Graph().parse(ROOT / "ontology" / "engram.ttl")
    assert len(g) > 0


def test_shapes_parse():
    g = Graph().parse(ROOT / "shapes" / "engram.shacl.ttl")
    assert len(g) > 0


def test_every_term_has_comment():
    g = Graph().parse(ROOT / "ontology" / "engram.ttl")
    from rdflib.namespace import OWL, RDFS
    types = [OWL.Class, OWL.ObjectProperty, OWL.DatatypeProperty]
    missing = []
    for t in types:
        for s in g.subjects(RDF.type, t):
            if str(s).startswith(ENG) and not list(g.objects(s, RDFS.comment)):
                missing.append(str(s))
    # vocabulary individuals in the eng namespace
    for s in set(g.subjects()):
        if str(s).startswith(ENG) and (s, RDF.type, None) in g and not list(g.objects(s, RDFS.comment)):
            missing.append(str(s))
    assert not sorted(set(missing)), sorted(set(missing))


def test_examples_exist():
    assert len(EXAMPLES) >= 2


@pytest.mark.parametrize("example", EXAMPLES, ids=lambda p: p.name)
def test_examples_conform(example):
    conforms, text = validate_files([example])
    assert conforms, text


# ---------- shapes catch violations ----------

PREFIX = f"""
@prefix eng: <{ENG}> .
@prefix : <http://example.org/t#> .
@prefix prov: <http://www.w3.org/ns/prov#> .
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
"""


def check(tmp_path, body):
    f = tmp_path / "case.ttl"
    f.write_text(PREFIX + body, encoding="utf-8")
    return validate_files([f])[0]


BASE_ENGRAM = """
:t a eng:Tenant .
:ev a eng:RawEvent ; eng:immutable true ; eng:tenant :t .
:m a eng:Engram ; eng:tenant :t ; prov:wasDerivedFrom :ev ; eng:strength 0.5 ; eng:status eng:candidate .
"""


def test_valid_minimal_engram(tmp_path):
    assert check(tmp_path, BASE_ENGRAM)


def test_strength_out_of_range(tmp_path):
    assert not check(tmp_path, BASE_ENGRAM.replace("eng:strength 0.5", "eng:strength 1.5"))


def test_engram_without_provenance(tmp_path):
    assert not check(tmp_path, BASE_ENGRAM.replace("prov:wasDerivedFrom :ev ;", ""))


def test_raw_event_not_marked_immutable(tmp_path):
    assert not check(tmp_path, BASE_ENGRAM.replace("eng:immutable true ; ", ""))


def test_active_without_gate(tmp_path):
    assert not check(tmp_path, BASE_ENGRAM.replace("eng:status eng:candidate", "eng:status eng:active"))


def test_unknown_status(tmp_path):
    assert not check(tmp_path, BASE_ENGRAM.replace("eng:status eng:candidate", "eng:status eng:deleted"))


SCHEMES = """
:v1 a eng:ConceptSchemeVersion ; <http://www.w3.org/2002/07/owl#versionInfo> "v1" .
:v2 a eng:ConceptSchemeVersion ; <http://www.w3.org/2002/07/owl#versionInfo> "v2" ; prov:wasRevisionOf :v1 .
:a a eng:Concept ; skos:prefLabel "a" ; skos:inScheme :v1 ; skos:narrowMatch :b .
:b a eng:Concept ; skos:prefLabel "b" ; skos:inScheme :v2 .
:map a eng:ConceptMapping ; eng:mappingSource :a ; eng:sourceSchemeVersion :v1 ;
     eng:mappingTarget :b ; eng:targetSchemeVersion :v2 ; eng:mappingKind eng:splitInto ;
     prov:wasAttributedTo :who .
:who a eng:Tenant .
"""


def test_valid_mapping(tmp_path):
    assert check(tmp_path, SCHEMES)


def test_mapping_within_one_version(tmp_path):
    body = SCHEMES.replace("eng:targetSchemeVersion :v2", "eng:targetSchemeVersion :v1").replace(
        "skos:inScheme :v2", "skos:inScheme :v1")
    assert not check(tmp_path, body)


def test_mapping_without_provenance(tmp_path):
    assert not check(tmp_path, SCHEMES.replace("prov:wasAttributedTo :who .", "."))


def test_split_mapping_needs_narrow_match(tmp_path):
    assert not check(tmp_path, SCHEMES.replace("skos:narrowMatch :b", "skos:broadMatch :b"))


def test_untrusted_feedback_applied(tmp_path):
    fb = ":f a eng:Feedback ; eng:tenant :t ; eng:feedbackVerdict eng:refine ; eng:trustLevel eng:untrustedData ; eng:applied %s ."
    assert check(tmp_path, ":t a eng:Tenant . " + fb % "false")
    assert not check(tmp_path, ":t a eng:Tenant . " + fb % "true")


def test_receipt_must_be_signed(tmp_path):
    rc = ":r a eng:Receipt ; eng:receiptFor :f ; eng:requestDigest \"d\" ; eng:signatureAlgorithm \"Ed25519\" ; prov:wasAttributedTo :s ."
    assert not check(tmp_path, rc)
    assert check(tmp_path, rc + ' :r eng:signatureValue "sig" .')


def test_gate_promotion_requires_passed_evaluation(tmp_path):
    gate = BASE_ENGRAM + """
:eval a eng:Evaluation ; eng:evaluationOf :m ; eng:evaluationPassed %s .
:g a eng:EvalGate ; eng:gateSubject :m ; eng:usedEvaluation :eval ; eng:gateDecision eng:promoted .
"""
    assert check(tmp_path, gate % "true")
    assert not check(tmp_path, gate % "false")


# ---------- exporter ----------

@pytest.fixture
def db(tmp_path):
    return build(tmp_path / "synthetic.db")


def test_export_is_read_only(db):
    before = sha(db)
    export(db)
    assert sha(db) == before


def test_export_opens_read_only(db, tmp_path):
    # a read-only connection must refuse writes
    from engram_ontology.export_sqlite import Store
    st = Store(db)
    with pytest.raises(sqlite3.OperationalError):
        st.con.execute("DELETE FROM events")


def test_export_conforms_to_shapes(db, tmp_path):
    g = export(db, include_text=True)
    out = tmp_path / "export.ttl"
    out.write_text(g.serialize(format="turtle"), encoding="utf-8")
    conforms, text = validate_files([out])
    assert conforms, text


def test_export_contents(db):
    g = export(db)
    base = "https://kairose-master.github.io/engram-ontology/data/"
    events = set(g.subjects(RDF.type, E.RawEvent))
    assert len(events) == 4
    assert all((e, E.immutable, Literal(True)) in g for e in events)
    m1 = URIRef(base + "engram/m1")
    assert (m1, E.status, E.active) in g
    assert (URIRef(base + "engram/m4"), E.status, E.archived) in g
    assert len(list(g.objects(m1, E.hasEvidence))) == 2
    assert (m1, E.promotedBy, None) in g
    # unclassified label
    assert (URIRef(base + "label/4"), E.labeledWith, E.unclassified) in g
    # relabel supersedes
    assert (URIRef(base + "label/5"), E.supersedes, URIRef(base + "label/1")) in g
    # split mappings expressed with skos:narrowMatch
    splits = [m for m in g.subjects(E.mappingKind, E.splitInto)]
    assert len(splits) == 2
    assert all((m, E.skosMappingRelation, URIRef("http://www.w3.org/2004/02/skos/core#narrowMatch")) in g for m in splits)
    # scheme revision chain
    assert (URIRef(base + "scheme/v2"), URIRef("http://www.w3.org/ns/prov#wasRevisionOf"), URIRef(base + "scheme/v1")) in g
    # lazy migrations
    assert len(set(g.subjects(RDF.type, E.LazyMigration))) == 2
    # feedback trust
    assert (URIRef(base + "feedback/f1"), E.trustLevel, E.untrustedData) in g
    assert (URIRef(base + "feedback/f2"), E.trustLevel, E.operatorData) in g
    # receipt
    assert (URIRef(base + "receipt/r1"), E.signatureAlgorithm, Literal("Ed25519")) in g


def test_export_omits_text_by_default(db):
    g = export(db)
    assert not list(g.triples((None, E.summary, None)))
    assert not list(g.triples((None, E.content, None)))
    assert not list(g.triples((None, E.feedbackNote, None)))
    g2 = export(db, include_text=True)
    assert list(g2.triples((None, E.summary, None)))


def test_export_partial_schema(tmp_path):
    p = tmp_path / "partial.db"
    con = sqlite3.connect(p)
    con.executescript("CREATE TABLE events (event_id TEXT PRIMARY KEY, tenant_id TEXT, activity TEXT, ts TEXT); INSERT INTO events VALUES ('x','t','a',NULL);")
    con.commit()
    con.close()
    g = export(p)
    assert len(set(g.subjects(RDF.type, E.RawEvent))) == 1
