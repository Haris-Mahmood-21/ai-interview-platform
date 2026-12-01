# syntax=docker/dockerfile:1

FROM python:3.11-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    VIRTUAL_ENV=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    UV_LINK_MODE=copy

ARG UV_DEFAULT_INDEX=https://pypi.org/simple
ENV UV_DEFAULT_INDEX=${UV_DEFAULT_INDEX} \
    PIP_INDEX_URL=${UV_DEFAULT_INDEX}

WORKDIR /app

# Copy uv binary directly (~1s instead of pip installing Poetry)
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

# Create isolated virtualenv (--seed includes pip for `spacy download`)
RUN uv venv --seed /opt/venv

# Pre-install CPU-only PyTorch from PyTorch's fast CDN (avoids 2-3GB CUDA bloat)
RUN --mount=type=cache,target=/root/.cache/uv \
    uv pip install --index-url https://download.pytorch.org/whl/cpu "torch>=2.4,<3.0"

# Install project dependencies directly from pyproject.toml with persistent wheel cache
COPY pyproject.toml ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv pip install -r pyproject.toml

# Pre-download spaCy model and SentenceTransformer model (cached across rebuilds)
RUN --mount=type=cache,target=/root/.cache/pip \
    python -m spacy download en_core_web_sm

RUN --mount=type=cache,target=/tmp/hf-cache \
    HF_HOME=/tmp/hf-cache python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('all-MiniLM-L6-v2')" && \
    mkdir -p /app/.cache/huggingface && \
    cp -r /tmp/hf-cache/. /app/.cache/huggingface/

# Final slim runtime image (no gcc, no uv, no build caches)
FROM python:3.11-slim AS runner

ARG DEBIAN_MIRROR=deb.debian.org

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    VIRTUAL_ENV=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    HF_HOME=/app/.cache/huggingface

WORKDIR /app

RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    sed -i "s|deb.debian.org|${DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources 2>/dev/null || true; \
    sed -i "s|deb.debian.org|${DEBIAN_MIRROR}|g" /etc/apt/sources.list 2>/dev/null || true; \
    apt-get update && apt-get install -y --no-install-recommends \
    curl \
    libpq5

COPY --from=builder /opt/venv /opt/venv
COPY --from=builder /app/.cache/huggingface /app/.cache/huggingface
COPY . .

RUN mkdir -p /app/uploads && chmod +x /app/entrypoint.sh

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=5 \
    CMD curl -f http://localhost:8000/health || exit 1

ENTRYPOINT ["/app/entrypoint.sh"]
