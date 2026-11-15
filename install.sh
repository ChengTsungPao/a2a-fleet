#!/usr/bin/env sh
# Install a2a-fleet on macOS or Linux and set this computer up as a node.
#
#   gh repo clone ChengTsungPao/a2a-fleet && cd a2a-fleet && ./install.sh
#
# What it does: installs uv if missing, installs the `fleet` and `pc-remote`
# commands for your user, and runs `fleet setup`. Safe to run again to upgrade.
set -eu
repo="$(cd "$(dirname "$0")" && pwd)"

if ! command -v uv >/dev/null 2>&1; then
    echo "Installing uv..."
    curl -LsSf https://astral.sh/uv/install.sh | sh
    PATH="$HOME/.local/bin:$PATH"
fi

echo "Installing fleet from $repo ..."
uv tool install --force --python 3.12 "$repo" || {
    echo "Install failed. If a fleet node is running, stop it first." >&2
    exit 1
}
uv tool update-shell >/dev/null 2>&1 || true

"$(uv tool dir --bin)/fleet" setup "$@"
printf '\nOpen a new terminal so `fleet` is on your PATH.\n'
