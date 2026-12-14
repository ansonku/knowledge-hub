# Sourced by security/html-run/run.sh and tests/ui/run.sh: Playwright's image and its Python package.
# The package is kept in ~/.cache/knowledge-hub/playwright for the next run. On GitHub, where every run starts on an
# empty machine, the image (about 900 MB) is kept there too: from its registry it can take 20 minutes on a bad day.
playwright=1.49.0
playwright_image=mcr.microsoft.com/playwright/python:v$playwright-noble
playwright_cache=${PLAYWRIGHT_CACHE:-$HOME/.cache/knowledge-hub/playwright}
wheels=$playwright_cache/playwright-$playwright-$(uname -m)
kept_image=$playwright_cache/image-$playwright-$(uname -m).tar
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
#   retry "<limits in seconds>" command ...     the command gets the limit as its last argument
retry() {
    local limit limits=$1
    shift
    for limit in $limits; do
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
    if docker image inspect "$playwright_image" >/dev/null 2>&1; then
        echo "    already here"
    elif [[ -f "$kept_image" ]] && docker load -q -i "$kept_image"; then
        echo "    loaded from the cache"
    else
        # Finished layers are kept between rounds.
        retry "180 300 420" pull_image || { echo "could not pull $playwright_image" >&2; exit 1; }
        if [[ -n "${GITHUB_ACTIONS:-}" ]]; then
            mkdir -p "$playwright_cache"
            docker save -o "$kept_image.part" "$playwright_image" && mv "$kept_image.part" "$kept_image" \
                || rm -f "$kept_image.part"
        fi
    fi
    step "fetching Playwright's Python package"
    if [[ -d "$wheels" ]]; then
        echo "    kept from an earlier run"
        return 0
    fi
    mkdir -p "$(dirname "$wheels")"
    partial=$(mktemp -d "$wheels.XXXXXX")
    retry "60 120 240" download_wheels || { rm -rf "$partial"; echo "could not download playwright==$playwright from PyPI" >&2; exit 1; }
    chmod 755 "$partial"
    mv "$partial" "$wheels"  # only a complete download gets the final name
}
