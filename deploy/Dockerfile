# Pinned base: Playwright's image ships the exact Chromium that matches playwright==1.66.1.
# Keep this tag and the playwright pin in pyproject.toml in sync; snapshots depend on it.
# Stage 1: build the web UI (Node is not needed at runtime)
FROM node:22-alpine AS ui
WORKDIR /ui
COPY ui/package.json ui/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY ui ./
RUN npm run build

# Stage 2: runtime
FROM mcr.microsoft.com/playwright/python:v1.66.1-noble AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    STUDIO_DATA_DIR=/data \
    STUDIO_CHROMIUM_NO_SANDBOX=true

RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-noto-color-emoji python3-venv \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
RUN python3 -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Dependencies first: this layer is only rebuilt when pyproject.toml changes, so app updates build fast.
COPY pyproject.toml README.md ./
RUN python -c "import subprocess, sys, tomllib; deps = tomllib.load(open('pyproject.toml', 'rb'))['project']['dependencies']; subprocess.check_call([sys.executable, '-m', 'pip', 'install', *deps])"
COPY app ./app
# Editable install keeps the package under /app, so templates/, fonts/ and presets/ resolve relative to it.
RUN pip install --no-deps -e .

COPY templates ./templates
COPY fonts ./fonts
COPY presets ./presets
COPY --from=ui /ui/dist ./ui/dist

RUN mkdir -p /data && chown -R pwuser:pwuser /data /app
USER pwuser
VOLUME /data
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status==200 else 1)"

CMD ["python", "-m", "app.cli.main", "serve", "--host", "0.0.0.0", "--port", "8000"]
