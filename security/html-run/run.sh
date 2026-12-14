#!/usr/bin/env bash
# P27d security gate: hostile HTML against the preview sandbox, on a throwaway copy of the NAS setup behind TLS.
#   security/html-run/run.sh [browsers]     default chromium,firefox
# Builds the images from this checkout, starts deploy/nas/compose.yaml as project "kmgate" on 127.0.0.1:18095
# with a TLS front (Caddy, https://hub.test:8443, CF-Connecting-IP like cloudflared), turns HTML running on in that
# copy only, and runs test_attacks.py in Playwright's image. Everything is removed afterwards.
# Needs Docker without sudo, ports 18095 and 8443 free, and network access to pull caddy and Playwright images.
# Playwright's Python package is kept in $GATE_WHEELS (default ~/.cache/knowledge-hub/gate-wheels) for the next run.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
browsers=${1:-chromium,firefox}
project=kmgate
port=18095
playwright=1.49.0
playwright_image=mcr.microsoft.com/playwright/python:v$playwright-noble
wheels=${GATE_WHEELS:-$HOME/.cache/knowledge-hub/gate-wheels}/playwright-$playwright-$(uname -m)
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

# Each step says how long the one before it took, so a slow run shows where the time went.
step_name="" step_start=0
step() {
    [[ -z "$step_name" ]] || echo "    $step_name: $((SECONDS - step_start))s"
    step_name=$1 step_start=$SECONDS
    [[ -z "$step_name" ]] || echo "==> $step_name"
}

# A download can crawl for many minutes without failing: stop it and connect again, with more time each round.
# The command gets the limit in seconds as its last argument.
retry() {
    local limit
    for limit in 60 120 240; do
        "$@" "$limit" && return 0
        echo "    not finished within ${limit}s, or failed"
    done
    return 1
}
pull_image() { timeout -k 10 "$1" docker pull -q "$playwright_image"; }
# The limit is inside the container: stopping the docker client would leave the container running.
download_wheels() {
    docker run --rm --user "$(id -u):$(id -g)" -v "$partial:/wheels" "$playwright_image" timeout -k 5 "$1" \
        pip download -q --no-cache-dir --disable-pip-version-check -d /wheels "playwright==$playwright"
}

step "fetching Playwright's image"
docker image inspect "$playwright_image" >/dev/null 2>&1 || retry pull_image

step "fetching Playwright's Python package"
if [[ -d "$wheels" ]]; then
    echo "    kept from an earlier run"
else
    mkdir -p "$(dirname "$wheels")"
    partial=$(mktemp -d "$wheels.XXXXXX")
    retry download_wheels || { rm -rf "$partial"; echo "could not download playwright==$playwright from PyPI" >&2; exit 1; }
    chmod 755 "$partial"
    mv "$partial" "$wheels"  # only a complete download gets the final name
fi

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
    bash -c "pip install -q --no-index --find-links /wheels --root-user-action ignore --disable-pip-version-check playwright==$playwright && python /gate/test_attacks.py /work $browsers"
step ""
