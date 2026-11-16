#!/usr/bin/env sh
# Download the standalone fleet executable for macOS or Linux and set it up. No Python needed.
#
#   curl -fsSL https://github.com/ChengTsungPao/a2a-fleet/releases/latest/download/get.sh | sh
#
# Installs to ~/.local/bin/fleet and runs `fleet setup`. Run it again to upgrade
# (stop a running node first).
set -eu
repo="${FLEET_REPO:-ChengTsungPao/a2a-fleet}"
case "$(uname -s)-$(uname -m)" in
    Linux-x86_64) asset="fleet-linux-x86_64" ;;
    Darwin-arm64) asset="fleet-macos-arm64" ;;
    *) echo "No prebuilt executable for $(uname -s) $(uname -m). Build from source with ./install.sh." >&2; exit 1 ;;
esac
dir="$HOME/.local/bin"
mkdir -p "$dir"
echo "Downloading $asset ..."
curl -fL "https://github.com/$repo/releases/latest/download/$asset" -o "$dir/fleet.new"
chmod +x "$dir/fleet.new"
mv -f "$dir/fleet.new" "$dir/fleet"
case ":$PATH:" in
    *":$dir:"*) ;;
    *) echo "Add $dir to your PATH to run \`fleet\` from anywhere." ;;
esac
"$dir/fleet" setup "$@"
printf '\nNext: run "fleet up".\n'
