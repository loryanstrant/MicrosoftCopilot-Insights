# Shared base image for API and worker. Pinned by digest so a rebuild uses
# exactly this image; refresh the digest deliberately (developer guide).
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Take every Debian security update available at build time. curl isn't
# installed: health checks use Python, and curl brings libraries with their own
# advisories.
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

# Install Python deps first for better layer caching. requirements.lock pins
# every package, including transitive ones, to an exact version and hash, so
# the image installs exactly what was tested and a tampered download fails.
# It is compiled from pyproject.toml (developer guide).
COPY requirements.lock ./
RUN pip install --require-hashes --no-deps -r requirements.lock \
    # pip isn't needed at run time, and its bundled libraries carry advisories.
    && pip uninstall -y pip setuptools wheel

COPY . .

# Run as an unprivileged user. The app only reads its files, so they can stay
# root-owned; the port is above 1024.
RUN useradd --system --uid 10001 --no-create-home --home-dir /app --shell /usr/sbin/nologin cowork \
    # Neither service needs privileged login or mount helpers at runtime.
    && find /usr /bin /sbin -xdev -type f -perm /6000 -exec chmod a-s '{}' +
# ---- Frontend build (produces the static SPA bundle) ----
# Node 22 (LTS): Node 20 left support in April 2026. Pinned by digest, as above.
FROM node:22-alpine@sha256:fe4f6d74e20370acb04ad889077d14d0f64a9c8ea6a42bc60cddf1e844699914 AS frontend-build
WORKDIR /app/frontend
# The lockfile comes with it, and `npm ci` installs exactly that. `npm install`
# with no lockfile resolved the tree fresh on every build, so the image could
# differ from what CI type-checked and tested — and on a sibling repo adding one
# devDependency stopped that resolution working at all, failing the image
# publish with npm's "Cannot read properties of null (reading 'edgesOut')".
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# ---- API image ----
FROM base AS api
# Bake the built SPA into the image so FastAPI serves it in production.
COPY --from=frontend-build /app/frontend/dist ./frontend/dist
# Build stamp, injected by release/build-package.ps1. Left unset for
# local builds so the About page says "development build" instead of quoting a
# date nobody chose.
ARG BUILD_DATE
ARG BUILD_TIME
ENV BUILD_DATE=$BUILD_DATE \
    BUILD_TIME=$BUILD_TIME
# Compose can override environment variables, but not this baked image stamp.
RUN python -c 'import json, os; from pathlib import Path; Path("shared/build.json").write_text(json.dumps({"date": os.environ.get("BUILD_DATE"), "time": os.environ.get("BUILD_TIME")}))'

EXPOSE 8000
USER 10001
# Ask the app the same question a monitor would: /health answers 200 only when
# the database is reachable, so an API that is running but cut off from its
# database reports unhealthy rather than "Up". Python rather than curl, which
# is deliberately absent from the image (see the base stage). The start period
# covers migrations on a cold start, which run before the app serves anything.
HEALTHCHECK --interval=30s --timeout=10s --start-period=180s --retries=3 \
    CMD ["python", "-m", "api.healthcheck"]
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]

# ---- Worker image ----
FROM base AS worker
# Build stamp, injected by release/build-package.ps1. Left unset for
# local builds so the About page says "development build" instead of quoting a
# date nobody chose.
ARG BUILD_DATE
ARG BUILD_TIME
ENV BUILD_DATE=$BUILD_DATE \
    BUILD_TIME=$BUILD_TIME
# Compose can override environment variables, but not this baked image stamp.
RUN python -c 'import json, os; from pathlib import Path; Path("shared/build.json").write_text(json.dumps({"date": os.environ.get("BUILD_DATE"), "time": os.environ.get("BUILD_TIME")}))'

USER 10001
# The worker has no port to probe, so it leaves a heartbeat instead: its
# supervisor tick writes a file every five minutes, and this fails once that
# file is a quarter of an hour stale. Without it a scheduler that has stopped
# firing is indistinguishable from one that is idle between daily runs.
HEALTHCHECK --interval=60s --timeout=10s --start-period=120s --retries=3 \
    CMD ["python", "-m", "worker.heartbeat"]
CMD ["python", "-m", "worker.main"]
