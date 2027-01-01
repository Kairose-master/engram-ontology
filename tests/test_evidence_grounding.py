# SPDX-License-Identifier: Apache-2.0
from pathlib import Path

import pytest
from rdflib import Graph, Literal, Namespace
from rdflib.namespace import RDF, XSD

from engram_ontology import ENG
from engram_ontology.__main__ import main
from engram_ontology.validate import validate_files

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "evidence-grounding.ttl"
E = Namespace(ENG)
OA = Namespace("http://www.w3.org/ns/oa#")
PROV = Namespace("http://www.w3.org/ns/prov#")
DEMO = Namespace("https://kairose-master.github.io/engram-ontology/examples/evidence#")
TRACKING = DEMO["tracking-segment"]
MEMORY = DEMO["tracking-memory"]
QUOTE = DEMO["tracking-quote"]
POSITION = DEMO["tracking-position"]


@pytest.fixture
def data():
    return Graph().parse(EXAMPLE)


def save(data, path):
    data.serialize(destination=path, format="turtle")
    return path


def test_evidence_example_conforms():
    conforms, report = validate_files([EXAMPLE])
    assert conforms, report


@pytest.mark.parametrize("remove, add, message", [
    ([(TRACKING, OA.hasSource, None), (TRACKING, PROV.wasQuotedFrom, None)],
     [], "exactly one raw event"),
    ([(TRACKING, OA.hasSource, None), (TRACKING, PROV.wasQuotedFrom, None)],
     [(TRACKING, OA.hasSource, DEMO.team)], "exactly one raw event"),
    ([(TRACKING, OA.hasSource, None)], [(TRACKING, OA.hasSource, DEMO.invoice)],
     "exactly one raw event"),
    ([(TRACKING, OA.hasSelector, None)], [], "at least one text quote or text position selector"),
    ([(QUOTE, OA.exact, None)], [], "one non-empty string"),
    ([(QUOTE, OA.exact, None)], [(QUOTE, OA.exact, Literal(""))], "one non-empty string"),
    ([(POSITION, OA.start, None)], [(POSITION, OA.start, Literal(34))], "start at or before end"),
    ([(POSITION, OA.start, None)], [(POSITION, OA.start, Literal(-1))], "non-negative integer"),
    ([(TRACKING, E.verificationStatus, None)], [(TRACKING, E.verificationStatus, E.notFound)],
     "not marked eng:notFound"),
    ([(MEMORY, PROV.wasDerivedFrom, DEMO.dispatch)], [(MEMORY, PROV.wasDerivedFrom, DEMO.invoice)],
     "derived from the source raw event"),
    ([(DEMO["rejected-refund"], E.rejectionReason, None)], [], "exactly one rejection reason"),
    ([], [(MEMORY, RDF.type, E.RejectedClaim), (MEMORY, E.rejectionReason, E.schemaViolation)],
     "must not also be an engram"),
], ids=["no-source", "wrong-source-class", "two-sources", "no-selector", "missing-exact", "empty-exact",
        "reversed-offsets", "negative-offset", "not-found-citation", "unrelated-event", "no-reason", "dual-type"])
def test_evidence_shape_violations(data, tmp_path, remove, add, message):
    for triple in remove:
        data.remove(triple)
    for triple in add:
        data.add(triple)
    conforms, report = validate_files([save(data, tmp_path / "case.ttl")])
    assert not conforms
    assert message in report


def test_checker_accepts_example(data, capsys):
    source = str(data.value(DEMO.dispatch, E.summary))
    start, end = (int(data.value(POSITION, prop)) for prop in (OA.start, OA.end))
    assert source[start:end] == str(data.value(QUOTE, OA.exact))
    assert main(["check-evidence", str(EXAMPLE)]) == 0
    output = capsys.readouterr().out
    assert all(f"computed eng:{status}" in output for status in ("verbatim", "normalizedMatch", "notFound"))
    assert "3 segment(s), 0 issue(s)" in output


@pytest.mark.parametrize("change, messages", [
    ((QUOTE, OA.exact, Literal("refunds are automatic")),
     ("status mismatch", "position mismatch", "cites a quote computed as eng:notFound")),
    ((POSITION, OA.start, Literal(12)), ("position mismatch",)),
    ((TRACKING, E.verificationStatus, E.normalizedMatch), ("status mismatch",)),
], ids=["tampered-quote", "wrong-offset", "wrong-status"])
def test_checker_detects_mismatches(data, tmp_path, capsys, change, messages):
    data.set(change)
    assert main(["check-evidence", str(save(data, tmp_path / "case.ttl"))]) == 1
    output = capsys.readouterr().out
    for message in messages:
        assert message in output


def test_checker_reads_multiple_files_and_falls_back_to_content(data, tmp_path, capsys):
    source = data.value(DEMO.dispatch, E.summary)
    data.remove((DEMO.dispatch, E.summary, None))
    first = save(data, tmp_path / "segments.ttl")
    second = save(Graph().add((DEMO.dispatch, E.content, source)), tmp_path / "source.ttl")
    assert main(["check-evidence", str(first)]) == 0
    assert "source text unavailable" in capsys.readouterr().out
    assert main(["check-evidence", str(first), "--strict-missing"]) == 1
    assert "source text unavailable" in capsys.readouterr().out
    assert main(["check-evidence", str(first), str(second), "--strict-missing"]) == 0
    assert "computed eng:verbatim" in capsys.readouterr().out


def test_checker_unchecked_status_does_not_hide_unsupported_citation(data, tmp_path, capsys):
    data.set((TRACKING, E.verificationStatus, E.unchecked))
    path = tmp_path / "case.ttl"
    assert main(["check-evidence", str(save(data, path))]) == 0
    assert "unchecked" in capsys.readouterr().out
    data.set((QUOTE, OA.exact, Literal("refunds are automatic")))
    assert main(["check-evidence", str(save(data, path))]) == 1
    assert "cites a quote computed as eng:notFound" in capsys.readouterr().out


def test_checker_normalizes_unicode_case_and_whitespace(data, tmp_path, capsys):
    data.set((DEMO.invoice, E.summary, Literal("Attach the Straße café receipt.")))
    invoice = DEMO["invoice-segment"]
    data.set((data.value(invoice, OA.hasSelector), OA.exact, Literal("STRASSE\tCAFE\u0301")))
    assert main(["check-evidence", str(save(data, tmp_path / "case.ttl"))]) == 0
    assert ":invoice-segment: computed eng:normalizedMatch" in capsys.readouterr().out


def query(data, name):
    path = EXAMPLE.parent / "queries" / f"{name}.rq"
    return [tuple(row) for row in data.query(path.read_text(encoding="utf-8"))]


def test_evidence_queries(data):
    one = Literal(1, datatype=XSD.positiveInteger)
    assert query(data, "evidence-segments") == [
        (DEMO["invoice-memory"], DEMO["invoice-segment"], Literal("ATTACH   THE INVOICE"),
         DEMO.invoice, None, None, E.normalizedMatch),
        (MEMORY, TRACKING, Literal("send the tracking link"), DEMO.dispatch, one, one, E.verbatim),
    ]
    assert query(data, "rejected-claims") == [
        (DEMO["rejected-refund"], E.evidenceNotFound, Literal("Issue all refunds automatically."),
         Literal("refunds are automatic"), DEMO.invoice),
        (DEMO["rejected-status"], E.schemaViolation, Literal("Store the candidate with lifecycle status urgent."),
         None, None),
    ]
    assert query(data, "unsupported-citations") == []


@pytest.mark.parametrize("status, related", [(E.unchecked, True), (E.notFound, True), (None, False)])
def test_review_query_finds_unsupported_citations(data, status, related):
    data.remove((TRACKING, E.verificationStatus, None))
    if status is not None:
        data.add((TRACKING, E.verificationStatus, status))
    if not related:
        data.set((MEMORY, PROV.wasDerivedFrom, DEMO.invoice))
    assert query(data, "unsupported-citations") == [(MEMORY, TRACKING, DEMO.dispatch, status)]
