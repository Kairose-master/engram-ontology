# Engram engine (reference implementation)

A SQLite-backed reference implementation of the Engram Ontology: immutable raw events, engrams, consolidation and reconsolidation, memory strength, versioned concepts with split/merge, feedback with trust levels, and a stdio MCP server with signed requests and receipts.

- `schema.sql`: database schema
- `engram.py`: core store and CLI (`python3 engram.py --help`)
- `tenant_guard.py`: tenant ownership checks and the promotion gate
- `bio_ext.py`: tagging, consolidation and decay (biological memory analogues)
- `concept_ext.py`: concept drift, split and merge handling
- `mcp_server.py`: stdio MCP server (`pip install -r mcp-requirements.txt`)

## Write access

The MCP server is the single writer. CLI commands that change memory are refused by default, whether or not `ENGRAM_SINGLE_WRITER=mcp` is set. An operator can authorize a direct write, including approvals and scheduled jobs such as `consolidate`, with `--allow-direct-write` or `ENGRAM_ALLOW_DIRECT_CLI_WRITE=1`. `init`, `add-tenant`, reads and dry runs need no override.

Commands act on one tenant (`--tenant`, default `default`) and fail if a row belongs to another. The exceptions are operator batches: `migrate-v2` always covers all tenants, and `consolidate` and `migrate-cold` do when run without `--tenant`, handling each row within its own tenant. `ontology-version` changes the version shared by all tenants. `--share` only accepts tenants created with `--kind shared`. New engrams always start as `candidate`; `promote` needs a passed evaluation of the same engram in the same tenant.

Keys (`keys/`) and databases (`*.db`) are created locally and must never be committed. The default tenant is `default`.

Licensed under Apache-2.0 (see `../LICENSE`).
