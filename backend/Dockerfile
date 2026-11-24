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

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

COPY --from=src /app/app ./app
COPY --from=src /app/alembic ./alembic
COPY --from=src /app/alembic.ini ./

RUN useradd --system --uid 10001 bina && chown -R bina /app
USER bina

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
