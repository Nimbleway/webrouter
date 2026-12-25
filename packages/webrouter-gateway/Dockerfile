# The self-hosted WebRouter Gateway: the `webrouter-gateway` command and nothing else. Build from the
# repository root, so the image installs the same two wheels `uv build --all-packages` makes there:
#
#   docker build -f packages/webrouter-gateway/Dockerfile -t webrouter-gateway:local .
#
# It runs as a non-root user and its default command is `up`. The image holds no key and reads no .env.

# The same pinned bases as the repository's Dockerfile; bump both together, on purpose.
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
# Dependencies first, from the lockfile, so a code change reuses this layer.
RUN uv sync --frozen --no-dev --package webrouter-gateway --no-install-workspace
COPY src ./src
COPY packages/webrouter-gateway/src ./packages/webrouter-gateway/src
# --no-editable builds both workspace packages as wheels and installs them, as pip would from PyPI.
RUN uv sync --frozen --no-dev --package webrouter-gateway --no-editable
# A release image names a library version on PyPI and holds that wheel, not this checkout's library.
ARG LIBRARY_VERSION=""
RUN [ -z "$LIBRARY_VERSION" ] || { \
      uv pip install --no-deps --reinstall-package webrouter "webrouter==$LIBRARY_VERSION" && uv pip check; }

FROM ${PYTHON_IMAGE} AS runtime
LABEL org.opencontainers.image.source="https://github.com/Nimbleway/webrouter" \
      org.opencontainers.image.licenses="Apache-2.0" \
      org.opencontainers.image.description="Self-hosted WebRouter Gateway; bring your own keys"
ENV WEB_ROUTER_GATEWAY_DATA_DIR=/var/lib/webrouter-gateway
RUN useradd --create-home --uid 10001 webrouter \
    && install -d -o webrouter -g webrouter -m 0700 "$WEB_ROUTER_GATEWAY_DATA_DIR"
COPY --from=build /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1
USER webrouter
WORKDIR /home/webrouter
# The data listener. The admin listener (4001) is meant to stay unpublished.
EXPOSE 4000
ENTRYPOINT ["webrouter-gateway"]
CMD ["up"]
