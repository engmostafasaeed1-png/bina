"""Fixtures for the status summary job tests: the escalation ones again (two fresh tenants, the
object store, the patched sign-in)."""

from tests.escalation.conftest import oidc_patched, pmo_tenants, store, tenants

__all__ = ["oidc_patched", "pmo_tenants", "store", "tenants"]
