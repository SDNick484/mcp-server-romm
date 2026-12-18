# syntax=docker/dockerfile:1
# The optional container: the MCP server over Streamable HTTP, as a non-root user. The primary
# deploy is deploy/alpine/ (OpenRC). Build from the repository root:
#   docker build -f deploy/docker/Dockerfile -t mcp-server-romm .
#   docker run --rm --read-only --tmpfs /tmp:rw,nosuid,nodev,size=80m -p 127.0.0.1:8719:8719 \
#     -e ROMM_URL -e ROMM_TOKEN -e CF_ACCESS_TEAM_DOMAIN -e CF_ACCESS_AUD mcp-server-romm
# It listens on 0.0.0.0 inside the container, so shared remote.py refuses to start without
# CF_ACCESS_TEAM_DOMAIN and CF_ACCESS_AUD. See the README, "In a container".
ARG PYTHON_IMAGE=python:3.14.8-slim-bookworm@sha256:c8137f4c460908c8763f281c8f22c431eb5c538514ba9553fc3a89c06b7cfb88
FROM ${PYTHON_IMAGE} AS build
COPY --from=ghcr.io/astral-sh/uv:0.12.23@sha256:61d393e44e249f2e4b526b6c7ddcecce245946826e608e11c93ad4f5bba55b21 /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=0 UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-project --no-editable
COPY src ./src
COPY LICENSE README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable

FROM ${PYTHON_IMAGE} AS runtime
ARG VERSION
ARG VCS_REF
LABEL org.opencontainers.image.title="mcp-server-romm" \
      org.opencontainers.image.description="Compact RomM tools over stdio and Streamable HTTP" \
      org.opencontainers.image.source="https://github.com/SDNick484/mcp-server-romm" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${VCS_REF}"
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app
RUN groupadd --gid 1000 app && useradd --uid 1000 --gid 1000 --no-create-home app
# ROMM_TRANSFER_DIRECTORY must be an existing directory the container's user can write, or the
# artifact store fails at startup. It is a VOLUME so a --read-only container still gets a writable
# one (an anonymous volume copies this directory's owner), and it holds only temporary artifacts.
RUN mkdir -p /data/transfer && chown 1000:1000 /data/transfer && chmod 0700 /data/transfer
ENV ROMM_TRANSFER_DIRECTORY=/data/transfer
VOLUME /data/transfer
COPY --from=build /app/.venv /app/.venv
COPY LICENSE /app/LICENSE
USER 1000:1000
EXPOSE 8719
# `python -m`, not the console script, as everywhere else (deploy/alpine/run.sh): PATH puts the
# venv's python first.
ENTRYPOINT ["python", "-m", "romm_mcp"]
# A published port reaches the container's own interface, not its loopback, so it listens on every
# interface, and shared remote.py then refuses to start without CF_ACCESS_TEAM_DOMAIN and CF_ACCESS_AUD.
CMD ["serve", "--http", "--bind", "0.0.0.0"]
