#!/usr/bin/env bash
# The browser extension (extension/) in a real Chromium, on the made-up pages in pages/. Needs Docker without sudo.
# It does not touch any site. Screenshots go to $UI_OUT (default: a new folder under /tmp, printed at the end).
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
source "$repo/scripts/playwright.sh"
out=${UI_OUT:-$(mktemp -d "${TMPDIR:-/tmp}/kmclipper-out.XXXXXX")}
mkdir -p "$out"
fetch_playwright
step "testing"
status=0
docker run --rm --network none --ipc=host -v "$here:/tests:ro" -v "$repo/extension:/extension:ro" -v "$wheels:/wheels:ro" \
    -v "$out:/out" -e OWNER="$(id -u):$(id -g)" -e PYTHONDONTWRITEBYTECODE=1 "$playwright_image" \
    bash -c "$playwright_install"' && { timeout 240 python /tests/clipper.py /out; status=$?; chown -R "$OWNER" /out; exit $status; }' || status=$?
step ""
echo "screenshots: $out"
exit "$status"
