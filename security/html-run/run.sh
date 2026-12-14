#!/usr/bin/env bash
# P27d security gate: hostile HTML against the preview sandbox, on a throwaway copy of the NAS setup behind TLS.
#   security/html-run/run.sh [browsers]     default chromium,firefox
# Builds the images from this checkout, starts deploy/nas/compose.yaml as project "kmgate" on 127.0.0.1:18095
# with a TLS front (Caddy, https://hub.test:8443, CF-Connecting-IP like cloudflared), turns HTML running on in that
# copy only, and runs test_attacks.py in Playwright's image. Everything is removed afterwards.
# Needs Docker without sudo, ports 18095 and 8443 free, and network access to pull caddy and Playwright images.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
browsers=${1:-chromium,firefox}
project=kmgate
port=18095
source "$repo/scripts/playwright.sh"
work=$(mktemp -d "${TMPDIR:-/tmp}/kmgate.XXXXXX")
compose() { docker compose -p "$project" --project-directory "$work" -f "$work/compose.yaml" "$@"; }

cleanup() {
    set +e
    docker rm -f kmgate-caddy >/dev/null 2>&1
    compose down -v >/dev/null 2>&1
    # The data folders belong to container users; remove them from a container.
    docker run --rm -v "$work:/work" alpine:3 sh -c 'rm -rf /work/* /work/.env' >/dev/null 2>&1
    rmdir "$work" 2>/dev/null
    docker image rm ghcr.io/ansonku/knowledge-hub-backend:gate ghcr.io/ansonku/knowledge-hub-nginx:gate >/dev/null 2>&1
}
trap cleanup EXIT

fetch_playwright

step "building images"
docker build -q -t ghcr.io/ansonku/knowledge-hub-backend:gate "$repo/backend" >/dev/null
docker build -q -t ghcr.io/ansonku/knowledge-hub-nginx:gate -f "$repo/nginx/Dockerfile" "$repo" >/dev/null

step "starting the throwaway site"
cp "$repo/deploy/nas/compose.yaml" "$work/"
cat > "$work/.env" <<EOF
HUB_REGISTRY=ghcr.io/ansonku
HUB_VERSION=gate
HUB_PORT=$port
HUB_SUBNET=172.31.251.0/24
POSTGRES_PASSWORD=gate-$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n')
DJANGO_SECRET_KEY=gate-$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n')
MFA_ENCRYPTION_KEY=$(head -c 32 /dev/urandom | base64 | tr '+/' '-_')
PUBLIC_ORIGIN=https://hub.test:8443
DJANGO_ALLOWED_HOSTS=hub.test,localhost,127.0.0.1
EOF
docker run --rm -v "$work:/work" alpine:3 sh -c '
    install -d -m 700 -o 70 -g 70 /work/postgres
    install -d -m 700 -o 999 -g 2101 /work/documents
    install -d -m 750 -o 999 -g 2101 /work/documents/videos
    install -d -m 700 /work/caddy'
# Only what serves pages. The others are not needed, and a container that starts or stops meanwhile changes the
# host's network interfaces, which makes Chromium drop a request in flight (ERR_NETWORK_CHANGED).
services=(db backend nginx)
compose up -d --wait --wait-timeout 300 "${services[@]}" >/dev/null
# Run HTML in this copy whatever the checkout says, then make the fixtures.
compose exec -T -u 0 backend sed -i 's/^GATE_PASSED = False$/GATE_PASSED = True/' documents/htmlrun.py
compose restart backend >/dev/null
compose up -d --wait --wait-timeout 120 "${services[@]}" >/dev/null
compose exec -T backend python manage.py shell < "$here/fixtures.py"

step "starting the TLS front"
docker run -d --name kmgate-caddy --network host -e HUB_PORT="$port" \
    -v "$here/Caddyfile:/etc/caddy/Caddyfile:ro" -v "$work/caddy:/data" caddy:2 >/dev/null
for _ in $(seq 1 30); do
    curl -ksf --resolve hub.test:8443:127.0.0.1 https://hub.test:8443/api/health >/dev/null && break
    sleep 1
done

step "attacking ($browsers)"
docker run --rm --network host --ipc=host --add-host hub.test:127.0.0.1 -v "$here:/gate:ro" -v "$work:/work" -v "$wheels:/wheels:ro" "$playwright_image" \
    bash -c "$playwright_install && python /gate/test_attacks.py /work $browsers"
step ""
