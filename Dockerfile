# syntax=docker/dockerfile:1

FROM node:22-bookworm-slim AS frontend-builder

WORKDIR /build/frontend
COPY src/frontend/package.json src/frontend/package-lock.json ./
RUN npm ci
COPY src/frontend/ ./
ARG VITE_MAC_RELEASE
RUN npm run build


# uv only reads uv.lock during the build (mounted below); it does not ship in
# the image.
FROM ghcr.io/astral-sh/uv:0.11.26 AS uv


FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000 \
    BRNRD_ENABLE_DEV=0 \
    BRNRD_FRONTEND_DIR=/app/frontend \
    BRNRD_INSTALLER=/app/install.sh

WORKDIR /app

ARG BRNRD_BUILD_COMMIT=""

COPY pyproject.toml uv.lock README.md LICENSE LICENSE-OVERVIEW.md ./
COPY packaging/pypi/README.md ./packaging/pypi/README.md
COPY src/brr ./src/brr
COPY src/brnrd ./src/brnrd
COPY scripts/stamp_build_info.py ./scripts/stamp_build_info.py
# Install exactly what uv.lock pins, hash-checked, then the project itself with
# no dependency resolution of its own. Before this, `pip install
# ".[backend,postgres]"` resolved fresh on every build: opentelemetry-api
# 1.46.0 came out at 17:20Z on 2026-12-04, the 17:59Z build took it, and
# brnrd.dev returned 500 on every path (#3020). A dependency now changes only
# when a commit changes uv.lock (`uv lock --upgrade-package <name>`), and CI's
# lock check fails when pyproject.toml and uv.lock disagree.
RUN --mount=from=uv,source=/uv,target=/usr/local/bin/uv \
    uv export --frozen --no-dev --no-emit-project \
        --extra backend --extra postgres -o /tmp/requirements.txt \
    && python -m pip install --no-cache-dir --require-hashes -r /tmp/requirements.txt \
    && python -m pip install --no-cache-dir --no-deps . \
    && python -m pip check \
    && rm -rf /app/src /tmp/requirements.txt

# Stamp the installed package with the build identity (BRNRD_BUILD_COMMIT
# build arg -> three-line build_info.txt) so /v1/stats/version can answer
# "is my merge live?" honestly. scripts/stamp_build_info.py is the one
# writer of that file: this image is the only caller left since the PaaS
# build hook that was the second one went away (2026-07-31), and an image
# built without this step reports `commit: null`.
RUN python scripts/stamp_build_info.py && rm -rf /app/scripts

COPY --from=frontend-builder /build/frontend/build /app/frontend
COPY docs/public/install.sh /app/install.sh

EXPOSE 8000

# Scaleway supplies PORT from the container's configured port; the default
# keeps the same image directly runnable elsewhere.
CMD ["sh", "-c", "exec uvicorn brnrd:create_app --factory --host 0.0.0.0 --port \"${PORT:-8000}\""]
