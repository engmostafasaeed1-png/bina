# Project 3D AI - AI construction platform

FastAPI backend (`backend/`), Next.js frontend (later), local services via Docker Compose.

## Local services

```
cp .env.example .env
docker compose up -d
```

- Postgres (pgvector) on 5432, S3-compatible storage (SeaweedFS) on 9000, Keycloak on 8080 (realm `bina`, imported from `keycloak/realm-bina.json`).
- Dev users: `ali@tenant-a.test` and `sara@tenant-b.test` (passwords in `.env.example`).

## Backend

```
cd backend
uv sync
uv run pytest
```
