#!/bin/sh
# Deploy or roll back to an image tag on the server. Usage: deploy.sh <tag>
# Rollback = run this script again with the previous tag (see README "Deploy and roll back").
set -eu

TAG="${1:?usage: deploy.sh <tag>}"
DIR="${STUDIO_DIR:-/opt/image-studio}"
cd "$DIR"

PREVIOUS="$(grep '^STUDIO_IMAGE=' .deploy 2>/dev/null | cut -d= -f2- || true)"
IMAGE="ghcr.io/sayalighate/image-studio:${TAG}"

# Back up before touching anything
docker compose -f deploy/compose.yml run --rm --no-deps backup \
  sh -c "python -m app.cli.main backup" || echo "backup skipped (first deploy?)"

docker pull "$IMAGE"
printf 'STUDIO_IMAGE=%s\nSTUDIO_PREVIOUS=%s\n' "$IMAGE" "$PREVIOUS" > .deploy
STUDIO_IMAGE="$IMAGE" docker compose -f deploy/compose.yml up -d --remove-orphans

# Wait for health, roll back automatically if the new image never gets healthy
for i in $(seq 1 30); do
  if docker compose -f deploy/compose.yml exec -T studio python -c \
    "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status==200 else 1)" 2>/dev/null; then
    echo "healthy: $IMAGE"
    exit 0
  fi
  sleep 2
done

echo "new image is unhealthy" >&2
if [ -n "$PREVIOUS" ]; then
  echo "rolling back to $PREVIOUS" >&2
  STUDIO_IMAGE="$PREVIOUS" docker compose -f deploy/compose.yml up -d
fi
exit 1
