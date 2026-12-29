#!/bin/sh
# Run Image Studio as a single container behind an existing reverse proxy (no bundled Caddy).
# Usage: run-shared-host.sh <public-host> [port]   e.g. run-shared-host.sh v1nay.duckdns.org 8110
# Creates .env with a fresh API key on first run (mode 600). The key is never printed.
set -eu

HOST="${1:?usage: run-shared-host.sh <public-host> [port]}"
PORT="${2:-8110}"
IMAGE="${STUDIO_IMAGE:-image-studio:latest}"
MEM="${STUDIO_MEMORY:-600m}"
cd "$(dirname "$0")/.."

if [ ! -f .env ]; then
  umask 077
  KEY="sk_$(python3 -c 'import secrets;print(secrets.token_urlsafe(32))')"
  {
    echo "STUDIO_API_KEYS=$KEY"
    echo "STUDIO_MCP_ALLOWED_HOSTS=localhost:*,127.0.0.1:*,$HOST"
    echo "STUDIO_MAX_PARALLEL_RENDERS=1"
  } > .env
  chmod 600 .env
fi

docker rm -f image-studio >/dev/null 2>&1 || true
docker run -d --name image-studio --restart unless-stopped \
  --memory "$MEM" --memory-swap "$MEM" --cpus 1.5 --shm-size 256m \
  -p "127.0.0.1:$PORT:8000" -v image-studio-data:/data --env-file .env "$IMAGE"

for _ in $(seq 1 30); do
  if curl -fsS "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then
    echo "healthy on 127.0.0.1:$PORT"
    exit 0
  fi
  sleep 2
done
echo "not healthy; recent logs:" >&2
docker logs --tail 20 image-studio >&2
exit 1
