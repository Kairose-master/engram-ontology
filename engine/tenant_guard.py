"""Tenant boundary and promotion gate shared by engram.py, bio_ext.py, concept_ext.py and mcp_server.py.

TenantConn does not rewrite SQL. It carries the tenant a caller is bound to, and the helpers here
check row ownership. Queries on tenant data must still filter by tenant_id themselves.
"""
import sqlite3

PROMOTE_MIN_STRENGTH = 0.3


class TenantBoundaryError(PermissionError):
    """Tenant missing, or the requested row is not owned by the tenant."""


class PromotionRefused(Exception):
    """The engram is the tenant's own, but it does not meet the promotion conditions."""


def resolve_tenant(con, tenant_id=None):
    """Return the tenant to act as. A TenantConn supplies a default but can never be overridden."""
    bound = con.tenant_id if isinstance(con, TenantConn) else None
    tenant = bound if tenant_id is None else tenant_id
    if not isinstance(tenant, str) or not tenant:
        raise TenantBoundaryError("tenant_id is required")
    if bound is not None and tenant != bound:
        raise TenantBoundaryError(f"connection is bound to tenant {bound}, not {tenant}")
    return tenant


def _require(con, table, column, ident, tenant_id):
    # table and column are fixed names from this module, never caller input.
    tenant = resolve_tenant(con, tenant_id)
    row = con.execute(f"SELECT * FROM {table} WHERE {column}=? AND tenant_id=?", (ident, tenant)).fetchone()
    if row is None:
        # Same message for "missing" and "owned by someone else", so lookups do not reveal foreign ids.
        raise TenantBoundaryError(f"{table}: {ident} not found in tenant {tenant}")
    return row


def require_engram(con, engram_id, *, tenant_id=None):
    return _require(con, "engrams", "engram_id", engram_id, tenant_id)


def require_event(con, event_id, *, tenant_id=None):
    return _require(con, "events", "event_id", event_id, tenant_id)


def require_object(con, object_id, *, tenant_id=None):
    return _require(con, "objects", "object_id", object_id, tenant_id)


def require_evaluation(con, evaluation_id, *, tenant_id=None):
    return _require(con, "evaluations", "evaluation_id", evaluation_id, tenant_id)


def reject_foreign_concept(con, concept_id, *, tenant_id=None):
    """Refuse to change a concept another tenant owns. A concept that does not exist yet is allowed."""
    tenant = resolve_tenant(con, tenant_id)
    row = con.execute("SELECT tenant_id FROM ontology_nodes WHERE node_id=?", (concept_id,)).fetchone()
    if row is not None and row[0] != tenant:
        raise TenantBoundaryError(f"concept {concept_id} is not owned by tenant {tenant}")


def promote_engram(con, engram_id, evaluation_id, *, tenant_id=None):
    """The only candidate -> active transition. Checks and update share one write transaction.

    The caller commits on success and rolls back on failure.
    """
    tenant = resolve_tenant(con, tenant_id)
    if not con.in_transaction:
        con.execute("BEGIN IMMEDIATE")
    e = require_engram(con, engram_id, tenant_id=tenant)
    if e["status"] != "candidate":
        raise PromotionRefused(f"status is {e['status']}, not candidate")
    ev = require_evaluation(con, evaluation_id, tenant_id=tenant)
    if ev["engram_id"] != engram_id:
        raise PromotionRefused("evaluation is for a different engram")
    if ev["passed"] != 1:
        raise PromotionRefused("evaluation did not pass")
    if not e["strength"] >= PROMOTE_MIN_STRENGTH:
        raise PromotionRefused(f"strength {e['strength']:.2f} < {PROMOTE_MIN_STRENGTH}")
    cur = con.execute("""UPDATE engrams SET status='active', promoted_by=?
                         WHERE engram_id=? AND tenant_id=? AND status='candidate' AND strength>=?""",
                      (evaluation_id, engram_id, tenant, PROMOTE_MIN_STRENGTH))
    if cur.rowcount != 1:
        raise PromotionRefused("engram changed during promotion")
    return e


class TenantConn:
    """A sqlite3 connection bound to one existing tenant.

    As a context manager it commits on success, rolls back on any error, and always closes.
    """
    def __init__(self, con, tenant_id):
        self._con = con
        self._tenant_id = None
        try:
            tenant = resolve_tenant(con, tenant_id)
            if con.execute("SELECT 1 FROM tenants WHERE tenant_id=?", (tenant,)).fetchone() is None:
                raise TenantBoundaryError(f"unknown tenant: {tenant}")
        except (TenantBoundaryError, sqlite3.Error):
            con.close()
            raise
        self._tenant_id = tenant

    @property
    def tenant_id(self):
        return self._tenant_id

    def __getattr__(self, name):
        return getattr(self._con, name)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is None:
                self._con.commit()
            else:
                self._con.rollback()
        finally:
            self._con.close()
        return False
