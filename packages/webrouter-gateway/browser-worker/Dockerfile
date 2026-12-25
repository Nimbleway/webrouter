# The Gateway's browser worker: one Chromium session behind a private HTTPS API. Build from the repository root:
#
#   docker build -f packages/webrouter-gateway/browser-worker/Dockerfile -t webrouter-browser-worker:local .
#
# It runs as a non-root user with Chromium's sandbox on, which needs the seccomp profile beside this file:
# --security-opt seccomp=packages/webrouter-gateway/browser-worker/seccomp.json. The image holds no key.

# The same pinned bases as the Gateway's Dockerfile; bump them together, on purpose.
ARG PYTHON_IMAGE=python:3.12-slim@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.12.1@sha256:cf4eedcaa81655197f625739489effcbe71b61ceb1506f332c3facae5deceded

FROM ${UV_IMAGE} AS uv

FROM ${PYTHON_IMAGE} AS build
COPY --from=uv /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE NOTICE ./
COPY packages/webrouter-gateway/pyproject.toml packages/webrouter-gateway/README.md \
     packages/webrouter-gateway/LICENSE packages/webrouter-gateway/NOTICE ./packages/webrouter-gateway/
RUN uv sync --frozen --no-dev --package webrouter-gateway --no-install-workspace
COPY src ./src
COPY packages/webrouter-gateway/src ./packages/webrouter-gateway/src
RUN uv sync --frozen --no-dev --package webrouter-gateway --no-editable

FROM ${PYTHON_IMAGE} AS runtime
LABEL org.opencontainers.image.source="https://github.com/Nimbleway/webrouter" \
      org.opencontainers.image.licenses="Apache-2.0" \
      org.opencontainers.image.description="Browser worker of the self-hosted WebRouter Gateway"
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/browsers \
    PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1
RUN useradd --create-home --uid 10001 webrouter
COPY --from=build /app/.venv /app/.venv
# The build Playwright was tested with, and the system libraries it names; libatomic1 is one it leaves out.
# tini takes the signals: a container's first process ignores them, and Python would until it has loaded.
RUN apt-get update -qq \
    && apt-get install -y -qq --no-install-recommends libatomic1 tini \
    && playwright install --with-deps --no-shell chromium \
    && chmod -R a+rX "$PLAYWRIGHT_BROWSERS_PATH" \
    && rm -rf /var/lib/apt/lists/*
USER webrouter
WORKDIR /home/webrouter
# HTTPS that asks for a client certificate. Never publish it: only the Gateway calls a worker.
EXPOSE 9443
ENTRYPOINT ["tini", "--", "python", "-m", "web_router_gateway.browser_worker"]
