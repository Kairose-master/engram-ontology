# SPDX-License-Identifier: Apache-2.0
"""Compare evidence segments with the text of their source raw events."""

import argparse
from pathlib import Path
from unicodedata import normalize as unicode_normalize

from rdflib import Graph, Literal, Namespace
from rdflib.namespace import RDF, RDFS, XSD
from rdflib.util import guess_format

from . import ENG

E = Namespace(ENG)
OA = Namespace("http://www.w3.org/ns/oa#")
PROV = Namespace("http://www.w3.org/ns/prov#")
TYPE = RDF.type / (RDFS.subClassOf * "*")


def normalize(text):
    return " ".join(unicode_normalize("NFC", text).casefold().split())


def match_status(source, quote):
    if quote in source:
        return E.verbatim
    normalized_quote = normalize(quote)
    if normalized_quote and normalized_quote in normalize(source):
        return E.normalizedMatch
    return E.notFound


def is_text(value):
    return isinstance(value, Literal) and value.datatype in (None, XSD.string, RDF.langString)


def position_matches(graph, selector, source, quotes):
    offsets = []
    for prop in (OA.start, OA.end):
        values = list(graph.objects(selector, prop))
        value = values[0].toPython() if len(values) == 1 and isinstance(values[0], Literal) else None
        if type(value) is not int:
            return False
        offsets.append(value)
    start, end = offsets
    return 0 <= start <= end <= len(source) and source[start:end] in quotes


def check_segment(graph, segment, strict_missing):
    """Yield (failure, message) pairs for one segment."""
    recorded = set(graph.objects(segment, E.verificationStatus))
    unchecked = not recorded or recorded == {E.unchecked}
    if unchecked:
        yield False, "unchecked (no verified status recorded)"

    sources = set(graph.objects(segment, OA.hasSource | PROV.wasQuotedFrom))
    if len(sources) > 1:
        yield True, "multiple source events"
        return
    event = next(iter(sources), None)
    if event is None or (event, TYPE, E.RawEvent) not in graph:
        yield strict_missing, "source text unavailable"
        return
    texts = list(graph.objects(event, E.summary)) or list(graph.objects(event, E.content))
    if len(texts) > 1:
        yield True, "multiple source text values"
        return
    if not texts or not is_text(texts[0]):
        yield strict_missing, "source text unavailable"
        return
    source = str(texts[0])

    selectors = set(graph.objects(segment, OA.hasSelector))
    quotes = set()
    for selector in sorted(selectors, key=str):
        if (selector, TYPE, OA.TextQuoteSelector) not in graph:
            continue
        values = list(graph.objects(selector, OA.exact))
        if len(values) != 1 or not is_text(values[0]) or not str(values[0]):
            yield True, f"expected one non-empty oa:exact on {selector.n3()}"
        else:
            quotes.add(str(values[0]))
    if not quotes:
        yield False, "no quote to check"
        return

    computed = {match_status(source, quote) for quote in quotes}
    for status in sorted(computed, key=str):
        if not unchecked and recorded != {status}:
            values = ", ".join(value.n3(graph.namespace_manager) for value in sorted(recorded, key=str))
            yield True, f"status mismatch: computed {status.n3(graph.namespace_manager)}, recorded {values}"
        else:
            yield False, f"computed {status.n3(graph.namespace_manager)}"
    for selector in sorted(selectors, key=str):
        if (selector, TYPE, OA.TextPositionSelector) in graph and not position_matches(graph, selector, source, quotes):
            yield True, f"position mismatch on {selector.n3()}"
    if E.notFound in computed:
        for engram in sorted(set(graph.subjects(E.hasEvidenceSegment, segment)), key=str):
            yield True, f"engram {engram.n3(graph.namespace_manager)} cites a quote computed as eng:notFound"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path, metavar="FILE", help="local RDF files to check together")
    parser.add_argument("--strict-missing", action="store_true", help="fail if source text is unavailable")
    args = parser.parse_args(argv)

    graph = Graph()
    for path in args.files:
        with path.open("rb") as stream:
            graph.parse(stream, publicID=path.resolve().as_uri(), format=guess_format(path.name) or "turtle")
    graph.bind("eng", E)
    segments = sorted(set(graph.subjects(TYPE, E.EvidenceSegment)), key=str)
    issues = 0
    for segment in segments:
        for failure, message in check_segment(graph, segment, args.strict_missing):
            print(f"{segment.n3(graph.namespace_manager)}: {message}")
            issues += failure
    print(f"Evidence check: {len(segments)} segment(s), {issues} issue(s).")
    return int(issues > 0)
