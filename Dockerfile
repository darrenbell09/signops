# SignOps production image: multi-stage, non-root, hash-pinned dependencies.
# Build: docker build -t signops .
# Run:   see docker-compose.yml

# --- builder: install hashed deps into a venv ---------------------------------
FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /build

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY requirements.lock ./
RUN pip install --upgrade pip \
 && pip install --no-cache-dir --require-hashes -r requirements.lock

# --- runtime: copy venv + app, run as non-root --------------------------------
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    # Keep freed password-hash buffers from sitting in one arena per worker thread.
    MALLOC_ARENA_MAX=2 \
    # Default SQLite path under the writable data volume.
    DATABASE_URL=sqlite:////app/data/signops.db

# Dedicated service account (UID/GID 10001). No login shell.
RUN groupadd --gid 10001 signops \
 && useradd --uid 10001 --gid 10001 --home-dir /app --shell /usr/sbin/nologin --no-create-home signops

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv

# Application code only (secrets and data stay out via .dockerignore).
COPY app ./app
COPY static ./static
COPY addin ./addin
COPY scripts ./scripts

# Writable data dir for SQLite + local asset uploads (compose mounts ./data here).
RUN mkdir -p /app/data/assets \
 && chown -R signops:signops /app/data

USER signops:signops

EXPOSE 8742

# Stdlib urllib only (nothing else installed for the probe).
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8742/api/health', timeout=4)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8742"]
