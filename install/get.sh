#!/usr/bin/env sh
# Download the standalone fleet executable for macOS or Linux and set it up. No Python needed.
#
#   curl -fsSL https://github.com/ChengTsungPao/a2a-fleet/releases/latest/download/get.sh | sh
#
# Installs to ~/.local/bin/fleet and runs `fleet setup`. Run it again to upgrade
# (stop a running node first).
set -eu
repo="${FLEET_REPO:-ChengTsungPao/a2a-fleet}"
os="$(uname -s)"
arch="$(uname -m)"
# A shell running under Rosetta reports x86_64 on an Apple Silicon Mac: use the native build.
if [ "$os" = Darwin ] && [ "$arch" = x86_64 ] && [ "$(sysctl -n sysctl.proc_translated 2>/dev/null || echo 0)" = 1 ]; then
    arch=arm64
fi
case "$os-$arch" in
    Linux-x86_64) asset="fleet-linux-x86_64" ;;
    Darwin-arm64) asset="fleet-macos-arm64" ;;
    *)
        echo "There is no prebuilt fleet executable for $os $arch (only Linux x86_64 and Apple Silicon macOS)." >&2
        echo "Install from source instead (needs no Python; it installs uv, which fetches one):" >&2
        echo "  git clone https://github.com/$repo && cd a2a-fleet && ./install.sh" >&2
        exit 1 ;;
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
# Under `curl | sh` our stdin is this script: give setup the terminal so it can offer to install ZeroTier.
if [ ! -t 0 ] && (exec </dev/tty) 2>/dev/null; then
    "$dir/fleet" setup "$@" </dev/tty
else
    "$dir/fleet" setup "$@"
fi
printf '\nNext: run "fleet up".\n'
