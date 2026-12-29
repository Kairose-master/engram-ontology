"""Validate RDF data against the Engram Ontology SHACL shapes."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from rdflib import Graph

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SHAPES = ROOT / "shapes" / "engram.shacl.ttl"
DEFAULT_ONTOLOGY = ROOT / "ontology" / "engram.ttl"


def validate_files(data_files, shapes=DEFAULT_SHAPES, ontology=DEFAULT_ONTOLOGY):
    """Return (conforms, report_text) for the union of data_files."""
    from pyshacl import validate

    data = Graph()
    for f in data_files:
        data.parse(str(f))
    conforms, _, text = validate(
        data,
        shacl_graph=str(shapes),
        ont_graph=str(ontology) if ontology else None,
        inference="none",
        advanced=True,
    )
    return conforms, text


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("data", nargs="+", help="RDF files to validate (Turtle, etc.)")
    ap.add_argument("--shapes", default=str(DEFAULT_SHAPES))
    ap.add_argument("--ontology", default=str(DEFAULT_ONTOLOGY))
    args = ap.parse_args(argv)
    conforms, text = validate_files(args.data, args.shapes, args.ontology)
    print(text)
    return 0 if conforms else 1


if __name__ == "__main__":
    sys.exit(main())
