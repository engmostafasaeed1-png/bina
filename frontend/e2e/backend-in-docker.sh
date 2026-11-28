#!/usr/bin/env bash
# Local e2e only: run the backend API and the scripted e2e worker in Linux containers, for
# hosts where the backend's compiled Python wheels cannot run (for example Windows with Smart
# App Control). CI runs both on the runner instead (.github/workflows/ci.yml, job e2e).
#
#   bash frontend/e2e/backend-in-docker.sh up     # migrate, build the e2e files, start API + worker
#   bash frontend/e2e/backend-in-docker.sh logs   # API and worker logs
#   bash frontend/e2e/backend-in-docker.sh down   # stop both
#
# Needs `docker compose up -d db s3 keycloak mail` first. The containers join the compose
# network; the API is published on localhost:8000, where playwright.config.ts finds and reuses
# it. Settings come from the repo-root .env, with localhost service URLs mapped to the compose
# service names; the Anthropic key is never passed in, and BINA_AI_BACKEND is forced to fake.
set -euo pipefail
if command -v cygpath >/dev/null; then # Git Bash on Windows
  export MSYS_NO_PATHCONV=1 PATH="${LOCALAPPDATA:-}/Programs/DockerDesktop/resources/bin:$PATH"
fi
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
REPO_MOUNT="$REPO"
command -v cygpath >/dev/null && REPO_MOUNT="$(cygpath -w "$REPO")"
IMAGE=ghcr.io/astral-sh/uv:0.9-python3.12-bookworm-slim
NETWORK=ai-construction_default
API=bina-e2e-api
WORKER=bina-e2e-worker
ENVF="$REPO/frontend/e2e/.notices/docker.env"

write_env() {
  mkdir -p "$(dirname "$ENVF")"
  grep -E '^[A-Za-z_][A-Za-z0-9_]*=' "$REPO/.env" | grep -v -e '^BINA_ANTHROPIC_API_KEY=' -e '^BINA_AI_BACKEND=' \
    | sed -e 's#@localhost:5432#@db:5432#g' -e 's#http://localhost:9000#http://s3:8333#g' \
          -e 's#^BINA_SMTP_HOST=localhost$#BINA_SMTP_HOST=mail#' \
          -e 's#http://localhost:8025#http://mail:8025#g' > "$ENVF"
  echo "BINA_AI_BACKEND=fake" >> "$ENVF"
}

# docker run with the shared uv cache and the repo mounted at /repo (cwd /repo/backend).
run() {
  local envf="$ENVF"
  command -v cygpath >/dev/null && envf="$(cygpath -w "$ENVF")"
  docker run --network "$NETWORK" --env-file "$envf" \
    -e UV_PROJECT_ENVIRONMENT=/tmp/venv -e UV_LINK_MODE=copy -e UV_CACHE_DIR=/uvcache \
    -v bina-uv-cache:/uvcache -v "$REPO_MOUNT:/repo" -w /repo/backend "$@"
}

case "${1:-}" in
  up)
    write_env
    trap 'rm -f "$ENVF"' EXIT # docker reads it when each container is created
    docker rm -f "$API" "$WORKER" >/dev/null 2>&1 || true
    run --rm "$IMAGE" sh -c 'uv sync --locked -q && uv run --no-sync python -m alembic upgrade head \
      && uv run --no-sync python ../frontend/e2e/notices_harness.py pdfs       && uv run --no-sync python ../frontend/e2e/pmo_fixtures.py \
      && uv run --no-sync python ../frontend/e2e/speed_fixtures.py'
    # The issuer stays the browser's http://localhost:8080 (it must match the tokens' iss), so
    # each container forwards its own localhost:8080 to the keycloak service.
    forward='(uv run --no-sync python ../frontend/e2e/notices_harness.py forward 8080 keycloak:8080 &)'
    run -d --name "$API" -p 8000:8000 "$IMAGE" sh -c "uv sync --locked -q && $forward \
      && exec uv run --no-sync python -m uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000"
    run -d --name "$WORKER" "$IMAGE" sh -c "uv sync --locked -q && $forward \
      && exec uv run --no-sync python ../frontend/e2e/notices_harness.py worker"
    for _ in $(seq 1 60); do
      if curl -fsS -m 2 http://localhost:8000/health >/dev/null 2>&1; then
        echo "API up on http://localhost:8000; worker container $WORKER started"
        exit 0
      fi
      sleep 2
    done
    echo "API did not come up; see: bash $0 logs" >&2
    exit 1
    ;;
  logs)
    docker logs --tail 100 "$API" || true
    docker logs --tail 100 "$WORKER" || true
    ;;
  down)
    docker rm -f "$API" "$WORKER" >/dev/null 2>&1 || true
    ;;
  *)
    echo "usage: $0 up|logs|down" >&2
    exit 2
    ;;
esac
