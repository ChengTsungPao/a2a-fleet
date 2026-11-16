# Download the standalone fleet executable for Windows and start it. No Python needed.
#
#   irm https://github.com/ChengTsungPao/a2a-fleet/releases/latest/download/get.ps1 | iex
#
# Installs to %LOCALAPPDATA%\a2a-fleet\fleet.exe, adds that folder to your user PATH,
# and runs `fleet setup`. Run it again to upgrade (stop a running node first).
$ErrorActionPreference = "Stop"
$repo = if ($env:FLEET_REPO) { $env:FLEET_REPO } else { "ChengTsungPao/a2a-fleet" }
$dir = Join-Path $env:LOCALAPPDATA "a2a-fleet"
$exe = Join-Path $dir "fleet.exe"
$url = "https://github.com/$repo/releases/latest/download/fleet-windows-x86_64.exe"

New-Item -ItemType Directory -Force $dir | Out-Null
Write-Host "Downloading $url ..."
try {
    Invoke-WebRequest $url -OutFile "$exe.new"
} catch {
    throw "Download failed. If a fleet node is running, that is fine; if the release does not exist yet, build from source with install.ps1. ($_)"
}
try {
    Move-Item -Force "$exe.new" $exe
} catch {
    throw "Could not replace $exe. Stop the running fleet node first, then run this again."
}

$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
if (($userPath -split ";") -notcontains $dir) {
    [Environment]::SetEnvironmentVariable("Path", "$userPath;$dir", "User")
    Write-Host "Added $dir to your PATH (open a new terminal to use it)."
}
& $exe setup @args
Write-Host ""
Write-Host 'Next: open a new terminal and run "fleet up".'
