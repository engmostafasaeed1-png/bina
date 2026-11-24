# Contributing

Everything CI runs can be run locally. Commands are shown for Linux/macOS (bash) and Windows (PowerShell) where they differ.

## Prerequisites

Docker, [uv](https://docs.astral.sh/uv/) (Python 3.12), Node 24 and pnpm (version pinned in `frontend/package.json`).

## Services

```
cp .env.example .env          # PowerShell: Copy-Item .env.example .env
docker compose up -d --wait
```

Starts Postgres (pgvector) on 5432, S3-compatible storage on 9000 and Keycloak on 8080.
Object storage is SeaweedFS: MinIO stopped publishing images, so it replaced MinIO. The S3 API and the `BINA_S3_*` settings are unchanged.
Never run `docker compose down -v` unless you want to wipe the local database and bucket.

## Backend

```
cd backend
uv sync
uv run python -m alembic upgrade head      # migrations (uses BINA_DATABASE_OWNER_URL)
uv run ruff format --check . && uv run ruff check . && uv run mypy
uv run pytest -m "not live"
```

On Windows, if the `uv` launcher executables are blocked, use `uv run python -m pytest`, `python -m ruff`, `python -m mypy`.

### `BINA_REQUIRE_DB`

Database and S3 tests skip when the services are unreachable, so a laptop without Docker still gets a green run. Set `BINA_REQUIRE_DB=1` to make them fail instead (CI does this):

```
BINA_REQUIRE_DB=1 uv run pytest -m "not live"          # bash
$env:BINA_REQUIRE_DB = "1"; uv run pytest -m "not live"  # PowerShell
```

The `live` marker is the one test that calls the real Claude API; it needs `BINA_ANTHROPIC_API_KEY` and is skipped otherwise.

## Evaluations

```
cd backend
uv run python -m evals.run --backend fake --min-pass 1.0      # plumbing check, no API key
uv run python -m evals.run --backend claude --min-pass 0.95   # live, needs BINA_ANTHROPIC_API_KEY
```

CI runs the fake backend on every change as the `evals-plumbing` job. It is a plumbing check with a scripted backend (the run prints a banner saying so), not a measure of model accuracy; both runs send the production prompt `app.qa.prompts.SYSTEM_INSTRUCTIONS`. The live run is the manual `evals-live` workflow (repository secret `BINA_ANTHROPIC_API_KEY`).

## Frontend

```
cd frontend
pnpm install
pnpm lint && pnpm typecheck && pnpm test && pnpm build
pnpm dev                                  # http://localhost:3000/en and /ar
```

## End-to-end (Playwright)

Needs the Compose services running and migrations applied. Copy `frontend/.env.example` to `frontend/.env.local` once.

```
cd frontend
pnpm exec playwright install chromium
pnpm e2e
```

Playwright starts the backend (fake AI backend, port 8000) and the frontend (port 3000) itself, and signs in as `ali@tenant-a.test` using `ALI_PASSWORD` from the repo-root `.env` (or `E2E_PASSWORD`). Screenshots are written to `frontend/e2e/screenshots/`.
Locally, a backend or frontend already running on those ports is reused (in CI they are always started fresh). The run refuses to start unless `BINA_AI_BACKEND` is `fake` in both the environment and the repo-root `.env`, so a reused backend can never call the real Claude API.
`PLAYWRIGHT_BROWSERS_PATH` is optional: set it only if you want the browsers somewhere other than the default cache (for example another drive).

## Runtime requirements

- `BINA_AI_BACKEND` has no default: set `fake` or `claude`. With `claude` the backend refuses to start unless `BINA_ANTHROPIC_API_KEY` is set. `BINA_EDITION` (`saas` or `on_premise`) has no default either. `BINA_S3_ACCESS_KEY` and `BINA_S3_SECRET_KEY` are required too.
- The backend refuses to start if `BINA_DATABASE_URL` connects as a role that is a superuser or has `BYPASSRLS` (tenant isolation relies on row-level security). Use `bina_app`.
- A question is answered in one request that sends nothing until the model has finished, which can take minutes. The Next.js `/api` proxy waits up to 10 minutes (`experimental.proxyTimeout` in `frontend/next.config.ts`; Next's default is 30 seconds). Any load balancer, ingress or reverse proxy in front of the frontend or backend must allow at least the same idle/read timeout, or long answers fail in the browser while the backend still records them.

## Security checks

```
cd backend  && uv run pip-audit
cd frontend && pnpm audit --audit-level high
docker run --rm -v "$PWD:/repo" ghcr.io/gitleaks/gitleaks:v8.30.1 git /repo --config /repo/.gitleaks.toml --redact
```

On Windows PowerShell use `${PWD}` in place of `"$PWD"`; add `dir` instead of `git` to scan the working tree rather than history.
`.gitleaks.toml` extends the default rules and adds one for Anthropic keys (`sk-ant-...`). Never commit real keys; `.env` is git-ignored.

## CI

Pull requests and pushes to `main` run `backend`, `evals-plumbing`, `frontend`, `e2e` and `security`. A new push to a pull request cancels that pull request's previous run; runs on `main` always finish.
Requiring all five to pass before merging takes effect once branch protection is enabled for `main` on GitHub, after the first push; until then a red run does not block a merge.
