"""Fixtures for QA tests: reuse the document fixtures (real Postgres, S3 store, test OIDC)."""

from tests.documents.conftest import make_user, oidc_patched, store, tenants

__all__ = ["make_user", "oidc_patched", "store", "tenants"]
