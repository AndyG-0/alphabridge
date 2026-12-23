# syntax=docker/dockerfile:1
FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14
WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
# OCR for scanned statements (optional: the LLM vision fallback works without it)
RUN apt-get update && apt-get -y --no-install-recommends upgrade && apt-get install -y --no-install-recommends tesseract-ocr && rm -rf /var/lib/apt/lists/*
# Hash-locked (make lock): the same tag always installs the same packages
COPY requirements.txt .
RUN pip install --require-hashes -r requirements.txt
COPY . .
# Run as an unprivileged user. /data (database, backups) is the only writable path and a fresh named volume inherits
# its ownership; /app/data is bundled reference data (tax tables, rules) and must never be mounted over.
RUN useradd --system --uid 10001 --home /app app && mkdir -p /data && chown app /data

ARG APP_VERSION=""
ARG GIT_SHA=""
ARG BUILD_DATE=""
ARG RELEASE_CHANNEL="dev"
LABEL org.opencontainers.image.title="AlphaBridge backend" \
      org.opencontainers.image.description="AlphaBridge API, planner engines and scheduler" \
      org.opencontainers.image.source="https://github.com/AndyG-0/alphabridge" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.version="${APP_VERSION}" \
      org.opencontainers.image.revision="${GIT_SHA}" \
      org.opencontainers.image.created="${BUILD_DATE}"
# ALPHABRIDGE_ENV=production makes the app refuse to start without real secrets (config.check_production_config)
ENV ALPHABRIDGE_ENV=production \
    DATABASE_URL=sqlite:////data/alphabridge.db \
    APP_VERSION=${APP_VERSION} \
    GIT_SHA=${GIT_SHA} \
    BUILD_DATE=${BUILD_DATE} \
    RELEASE_CHANNEL=${RELEASE_CHANNEL}

USER app
EXPOSE 5000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD ["python", "-m", "scripts.start", "health"]
# Checks secrets, backs up and migrates the database, then execs gunicorn as PID 1 (see scripts/start.py)
ENTRYPOINT ["python", "-m", "scripts.start"]
CMD ["serve"]
