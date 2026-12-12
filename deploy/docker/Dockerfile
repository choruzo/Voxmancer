# syntax=docker/dockerfile:1.7

# Bases pinned by digest (M7.2). Update these deliberately and record why.
ARG PYTHON_IMAGE=python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
ARG NODE_IMAGE=node:22-bookworm-slim@sha256:bb1bfa8eeb0ecbb463fc52f1b689d147b73f53cc57ab6cf0d22eb27504e27070
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.13.14@sha256:c27ad011934a5ce853963fef628d402706dac38f6621bf9ccdae416e8fb225e8

# 1. Build the SPA once; Node never reaches the runtime image.
FROM ${NODE_IMAGE} AS web
WORKDIR /build/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/index.html web/tsconfig.json web/vite.config.ts ./
COPY web/public ./public
COPY web/src ./src
RUN npm run build

# 2. Install the locked runtime and build the wheel with the SPA and migrations.
FROM ${UV_IMAGE} AS uv

FROM ${PYTHON_IMAGE} AS builder
ARG SOURCE_DATE_EPOCH=0
COPY --from=uv /uv /uvx /bin/
ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never \
    SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH}
WORKDIR /build
COPY deploy/requirements/release.lock deploy/requirements/release.lock
RUN uv venv /opt/venv \
 && uv pip install --python /opt/venv/bin/python --require-hashes \
      -r deploy/requirements/release.lock
COPY pyproject.toml README.md LICENSE THIRD_PARTY_NOTICES.md ./
COPY alembic.ini ./
COPY migrations ./migrations
COPY src ./src
COPY --from=web /build/web/dist ./web/dist
RUN uv build --wheel --out-dir /dist \
 && uv pip install --python /opt/venv/bin/python --no-deps /dist/voxmancer-*.whl

# 3. Runtime: Python + ffmpeg, no compilers, no Node, non-root, tini as PID 1.
FROM ${PYTHON_IMAGE} AS runtime
ARG SOURCE_REVISION=unknown
LABEL org.opencontainers.image.title="Voxmancer" \
      org.opencontainers.image.description="Self-hosted, privacy-first speech-to-text engine" \
      org.opencontainers.image.version="0.1.0a0" \
      org.opencontainers.image.licenses="Apache-2.0" \
      org.opencontainers.image.revision="${SOURCE_REVISION}"

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg tini \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --gid 10001 voxmancer \
 && useradd --uid 10001 --gid 10001 --no-create-home \
      --home-dir /nonexistent --shell /usr/sbin/nologin voxmancer \
 && mkdir -p /data /models /opt/crispasr \
 && chown 10001:10001 /data

COPY --from=builder /opt/venv /opt/venv
COPY deploy/docker/entrypoint.sh /usr/local/bin/voxmancer-entrypoint
RUN chmod 0755 /usr/local/bin/voxmancer-entrypoint

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    VOXMANCER_DATA_DIR=/data \
    VOXMANCER_HOST=0.0.0.0 \
    VOXMANCER_PORT=8080

WORKDIR /app
USER 10001:10001
EXPOSE 8080
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=3 \
    CMD python -c "import os,urllib.request;urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('VOXMANCER_PORT','8080') + '/health', timeout=3)"

ENTRYPOINT ["/usr/bin/tini", "-g", "-e", "143", "--", "/usr/local/bin/voxmancer-entrypoint"]
CMD ["serve"]
