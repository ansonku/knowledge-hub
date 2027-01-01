#!/usr/bin/env bash
# The UI tests in real browsers, against a throwaway copy of the site.
#   tests/ui/run.sh [test ...]     default: all of them, e.g. tests/ui/run.sh search drafts
# Builds the images from this checkout, starts compose.yaml as project "kmuitest" on 127.0.0.1:18096 with its own
# empty data and random passwords, and removes everything afterwards. A development site is not touched.
# UI_JOBS=2 runs that many tests at once; name only tests that do not touch the same settings.
# Screenshots go to $UI_OUT (default: a new folder under /tmp, printed at the end).
# Needs Docker without sudo, port 18096 free, and network access to pull Playwright's image.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
source "$repo/scripts/playwright.sh"
port=18096
# Only what serves pages: a container that starts or stops during a test changes the host's network interfaces,
# and Chromium then drops the request in flight (ERR_NETWORK_CHANGED).
services=(db backend nginx)

tests=("$@")
if (( ! $# )); then
    for file in "$here"/*.py; do
        name=$(basename "$file" .py)
        [[ $name == harness || $name == fixtures ]] || tests+=("$name")
    done
fi
for name in "${tests[@]}"; do
    [[ -f "$here/$name.py" ]] || { echo "no such test: $name" >&2; exit 1; }
done

work=$(mktemp -d "${TMPDIR:-/tmp}/kmuitest.XXXXXX")
out=${UI_OUT:-$(mktemp -d "${TMPDIR:-/tmp}/kmuitest-out.XXXXXX")}
mkdir -p "$out"
compose() {
    docker compose -p kmuitest --env-file "$work/env" -f "$repo/compose.yaml" -f "$here/compose.yaml" "$@"
}
cleanup() {
    set +e
    compose down -v --rmi local >/dev/null 2>&1
    rm -rf "$work"
}
trap cleanup EXIT

umask 077
password=$(openssl rand -hex 16)
cat > "$work/env" <<EOF
HUB_PORT=$port
POSTGRES_PASSWORD=$(openssl rand -hex 16)
DJANGO_SECRET_KEY=$(openssl rand -hex 32)
EOF
for role in admin editor viewer; do
    echo "$role uitest-$role@example.test $password"
done > "$work/credentials"

fetch_playwright

step "building images"
compose build -q "${services[@]}"

step "starting the throwaway site"
compose up -d --wait --wait-timeout 300 "${services[@]}" >/dev/null
compose exec -T -e UI_PASSWORD="$password" backend python manage.py shell < "$here/fixtures.py"

step "testing"
status=0
docker run --rm --network host --ipc=host -v "$here:/tests:ro" -v "$work/credentials:/credentials:ro" \
    -v "$repo/extension:/extension:ro" -v "$repo/tests/clipper/pages:/pages:ro" \
    -v "$repo/backend/documents/pdf_samples.py:/samples/pdf_samples.py:ro" \
    -v "$wheels:/wheels:ro" -v "$out:/out" -e UI_BASE="http://127.0.0.1:$port" -e OWNER="$(id -u):$(id -g)" \
    -e PYTHONDONTWRITEBYTECODE=1 -e JOBS="${UI_JOBS:-1}" "$playwright_image" bash -c "$playwright_install"'
        one() {
            echo "--- $1"
            start=$SECONDS
            timeout 300 python "/tests/$1.py" /credentials /out || echo "$1" >> /tmp/failed
            echo "    $1: $((SECONDS - start))s"
        }
        for name in "$@"; do
            if (( JOBS == 1 )); then
                one "$name"
            else
                while (( $(jobs -rp | wc -l) >= JOBS )); do wait -n; done
                one "$name" > "/tmp/$name.log" 2>&1 &
            fi
        done
        wait
        (( JOBS == 1 )) || for name in "$@"; do cat "/tmp/$name.log"; done
        chown -R "$OWNER" /out
        [[ ! -s /tmp/failed ]] || { echo "FAILED: $(paste -sd" " /tmp/failed)"; exit 1; }
        echo "all $# tests passed"' tests "${tests[@]}" || status=$?
(( status == 0 )) || compose logs --no-color --tail 200 backend > "$out/backend.log" 2>&1
step ""
echo "screenshots: $out"
exit "$status"
