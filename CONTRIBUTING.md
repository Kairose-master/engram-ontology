# Contributing

Thank you for your interest in the Engram Ontology.

## Before you open a pull request

1. Install the tools: `pip install -e ".[test]"`.
2. Run the tests: `python -m pytest -q`.
3. Validate the examples: `python -m engram_ontology validate examples/*.ttl`.

## Guidelines

- Reuse PROV-O and SKOS terms where they fit. Add a new term only when the standard vocabularies do not express the idea.
- Give every new class, property and vocabulary individual an `rdfs:label` and an `rdfs:comment`.
- When you add or change a term, update the term table in `README.md` and `README.ko.md`, and add or adjust a SHACL shape if the term has constraints.
- Examples must be synthetic. Do not contribute real user data, real customer data, personal information, credentials or private logs.
- Keep changes small and explain the motivation in the pull request.

## Licensing of contributions

By contributing, you agree that your contributions to `tools/`, `tests/` and `.github/` are licensed under Apache-2.0, and that your contributions to `ontology/`, `shapes/` and `examples/` are licensed under CC BY 4.0.
