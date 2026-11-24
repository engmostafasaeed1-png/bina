"""Fixtures for tenant settings tests: real Postgres and the Compose S3 store."""

from tests.documents.conftest import oidc_patched, store, tenants

__all__ = ["oidc_patched", "store", "tenants"]
