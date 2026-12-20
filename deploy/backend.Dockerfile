# syntax=docker/dockerfile:1
#
# Backend image: the FastAPI API, and also the standalone worker (same image, `python -m app.worker`).
# Build from the project root (docker-compose.yml does this for you):
#   docker build -f deploy/backend.Dockerfile -t dubbing-backend .
# Local GPU models (Demucs, faster-whisper; see docker-compose.yml):
#   docker build -f deploy/backend.Dockerfile --build-arg INSTALL_LOCAL_MODELS=1 -t dubbing-backend .

FROM python:3.12-slim

# 1 = also install backend/requirements-local.txt (torch, demucs, faster-whisper; several GB).
ARG INSTALL_LOCAL_MODELS=0

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DATA_DIR=/data \
    XDG_CACHE_HOME=/data/cache \
    HF_HOME=/data/cache/huggingface \
    TORCH_HOME=/data/cache/torch

# ffmpeg / ffprobe: audio extraction, cutting, muxing and burned-in subtitles (Debian's build has
#   libass with HarfBuzz and FriBidi, so Arabic is shaped and laid out right-to-left).
# fonts-noto-core, fonts-noto-ui-core: Noto Naskh / Noto Sans Arabic plus Latin and Cyrillic, found
#   through fontconfig when subtitles are burned into the picture. fonts-dejavu-core is the fallback.
# glib: opencv-python-headless (face detection) needs libgthread from it; Debian 13 (trixie) renamed
#   the package libglib2.0-0t64, Debian 12 (bookworm) calls it libglib2.0-0, so pick whichever exists.
#   The headless OpenCV build needs no libGL; add libgl1 only if you switch to opencv-python.
RUN set -eux; \
    apt-get update; \
    glib=libglib2.0-0t64; \
    if ! apt-cache show "$glib" >/dev/null 2>&1; then glib=libglib2.0-0; fi; \
    apt-get install -y --no-install-recommends \
        ffmpeg fontconfig fonts-noto-core fonts-noto-ui-core fonts-dejavu-core "$glib"; \
    fc-cache -f; \
    rm -rf /var/lib/apt/lists/*

# Unprivileged user; only /data (jobs, jobs.db, model caches) is writable by it.
RUN set -eux; \
    groupadd --system --gid 10001 app; \
    useradd --system --uid 10001 --gid app --home-dir /home/app --create-home --shell /usr/sbin/nologin app; \
    mkdir -p /data/cache; \
    chown -R app:app /data

WORKDIR /app

# Dependencies first, so code changes don't reinstall them.
COPY backend/requirements*.txt ./
RUN set -eux; \
    pip install -r requirements.txt; \
    if [ "$INSTALL_LOCAL_MODELS" = "1" ]; then \
        if [ ! -f requirements-local.txt ]; then \
            echo "INSTALL_LOCAL_MODELS=1 but backend/requirements-local.txt is missing" >&2; exit 1; \
        fi; \
        pip install -r requirements-local.txt; \
    fi

# The code (backend/.env, backend/data and backend/.venv are kept out by .dockerignore).
COPY backend/ ./

USER app
VOLUME ["/data"]
EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
