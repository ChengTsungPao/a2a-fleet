#!/usr/bin/env sh
# Install a2a-fleet on macOS or Linux and set this computer up as a node.
#
#   git clone https://github.com/ChengTsungPao/a2a-fleet && cd a2a-fleet && ./install.sh
#
# What it does: installs uv if missing, installs the `fleet` and `pc-remote`
# commands for your user, and runs `fleet setup`. Safe to run again to upgrade.
set -eu
repo="$(cd "$(dirname "$0")" && pwd)"

if ! command -v uv >/dev/null 2>&1; then
    echo "Installing uv..."
    # download first, then run: `curl | sh` would hide a failed download (sh has no pipefail)
    uv_installer="$(mktemp)"
    if ! curl -LsSf https://astral.sh/uv/install.sh -o "$uv_installer"; then
        rm -f "$uv_installer"
        echo "Could not download the uv installer from astral.sh. Install uv yourself (https://docs.astral.sh/uv/), then run this again." >&2
        exit 1
    fi
    sh "$uv_installer" || { rm -f "$uv_installer"; echo "The uv installer failed." >&2; exit 1; }
    rm -f "$uv_installer"
    PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
    command -v uv >/dev/null 2>&1 || { echo "uv was installed but is not on PATH; open a new terminal and run this again." >&2; exit 1; }
fi

echo "Installing fleet from $repo ..."
uv tool install --force --python 3.12 "$repo" || {
    echo "Install failed. If a fleet node is running, stop it first." >&2
    exit 1
}
uv tool update-shell >/dev/null 2>&1 || true

"$(uv tool dir --bin)/fleet" setup "$@"
printf '\nOpen a new terminal so `fleet` is on your PATH.\n'
