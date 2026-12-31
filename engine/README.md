# Engram engine (reference implementation)

A SQLite-backed reference implementation of the Engram Ontology: immutable raw events, engrams, consolidation and reconsolidation, memory strength, versioned concepts with split/merge, feedback with trust levels, and a stdio MCP server with signed requests and receipts.

- `schema.sql`: database schema
- `engram.py`: core store and CLI (`python3 engram.py --help`)
- `bio_ext.py`: tagging, consolidation and decay (biological memory analogues)
- `concept_ext.py`: concept drift, split and merge handling
- `mcp_server.py`: stdio MCP server (`pip install -r mcp-requirements.txt`)

Keys (`keys/`) and databases (`*.db`) are created locally and must never be committed. The default tenant is `default`.

Licensed under Apache-2.0 (see `../LICENSE`).
