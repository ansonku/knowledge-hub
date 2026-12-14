# Sourced by security/html-run/run.sh and tests/ui/run.sh: Playwright's image and its Python package.
# The package is kept in $PLAYWRIGHT_WHEELS (default ~/.cache/knowledge-hub/playwright) for the next run.
playwright=1.49.0
playwright_image=mcr.microsoft.com/playwright/python:v$playwright-noble
wheels=${PLAYWRIGHT_WHEELS:-$HOME/.cache/knowledge-hub/playwright}/playwright-$playwright-$(uname -m)
# Run in the container before the tests, with $wheels mounted at /wheels.
playwright_install="pip install -q --no-index --find-links /wheels --root-user-action ignore --disable-pip-version-check playwright==$playwright"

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

fetch_playwright() {
    step "fetching Playwright's image"
    docker image inspect "$playwright_image" >/dev/null 2>&1 || retry pull_image
    step "fetching Playwright's Python package"
    if [[ -d "$wheels" ]]; then
        echo "    kept from an earlier run"
        return 0
    fi
    mkdir -p "$(dirname "$wheels")"
    partial=$(mktemp -d "$wheels.XXXXXX")
    retry download_wheels || { rm -rf "$partial"; echo "could not download playwright==$playwright from PyPI" >&2; exit 1; }
    chmod 755 "$partial"
    mv "$partial" "$wheels"  # only a complete download gets the final name
}
