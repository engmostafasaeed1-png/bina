# Backend image. BINA_BUILD=release (the default) produces an image that trusts only the vendor's
# production public keys: the dev public key, and the code path that trusts it, are removed.
# Dev, CI and tests run from the source tree, whose app/licensing/_build.py says BUILD = "dev".
#
# Two stages so the dev key never reaches a layer of the final image: stage `src` copies the
# source and strips it; the final stage copies only the stripped result from `src`.
FROM ghcr.io/astral-sh/uv:0.9-python3.12-bookworm-slim AS src

ARG BINA_BUILD=release
WORKDIR /app
COPY app ./app
COPY alembic ./alembic
COPY alembic.ini ./

# Only the application source is scanned: third-party packages (in /opt/venv) legitimately
# mention "PRIVATE KEY". No .pem file may be in /app at all.
RUN set -e; \
    case "$BINA_BUILD" in \
      release) ;; \
      dev) exit 0 ;; \
      *) echo "BINA_BUILD must be 'release' or 'dev', got '$BINA_BUILD'" >&2; exit 1 ;; \
    esac; \
    rm -f app/licensing/dev_keys.py; \
    printf '%s\n' \
      '"""Build flavour, written by the release image build."""' \
      '' \
      'from typing import Literal' \
      '' \
      'BUILD: Literal["dev", "release"] = "release"' \
      > app/licensing/_build.py; \
    if grep -rIl -e 'dev-1' -e 'PRIVATE KEY' app alembic; then exit 1; fi; \
    test -z "$(find /app -name '*.pem')"

FROM ghcr.io/astral-sh/uv:0.9-python3.12-bookworm-slim

ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 \
    PATH="/opt/venv/bin:$PATH" PYTHONUNBUFFERED=1

# Take the Debian security fixes released since the base image was built (the image scan in
# release.yml fails on fixed CRITICAL ones).
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml uv.lock ./
# No uv cache left in the image.
RUN uv sync --locked --no-dev --no-install-project --no-cache

COPY --from=src /app/app ./app
COPY --from=src /app/alembic ./alembic
COPY --from=src /app/alembic.ini ./

RUN useradd --system --uid 10001 bina && chown -R bina /app
USER bina

# The api: app.main builds the app with a factory. Behind the proxy (Caddy, then the load
# balancer): X-Forwarded-* are trusted only from BINA_FORWARDED_ALLOW_IPS (comma-separated
# addresses or networks; default 127.0.0.1, i.e. no proxy is trusted). BINA_WEB_WORKERS
# processes (default 2). The worker container overrides the command: python -m app.worker.
ENV BINA_WEB_WORKERS=2 BINA_FORWARDED_ALLOW_IPS=127.0.0.1
EXPOSE 8000
CMD ["sh", "-c", "exec uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000 --workers \"${BINA_WEB_WORKERS:-2}\" --proxy-headers --forwarded-allow-ips \"${BINA_FORWARDED_ALLOW_IPS:-127.0.0.1}\" --no-server-header --timeout-graceful-shutdown 20"]
