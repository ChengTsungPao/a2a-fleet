# Install a2a-fleet on Windows and set this computer up as a node.
#
#   git clone https://github.com/ChengTsungPao/a2a-fleet; cd a2a-fleet; .\install.ps1
#
# What it does: installs uv if missing, installs the `fleet` and `pc-remote`
# commands for your user, and runs `fleet setup`. Safe to run again to upgrade.
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $MyInvocation.MyCommand.Path

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "Installing uv..."
    Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
    $env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
}

Write-Host "Installing fleet from $repo ..."
uv tool install --force --python 3.12 $repo
if ($LASTEXITCODE -ne 0) { throw "Install failed. If a fleet node is running, stop it first: its files are in use." }
uv tool update-shell | Out-Null

$fleet = Join-Path (uv tool dir --bin) "fleet.exe"
& $fleet setup @args
if ($LASTEXITCODE -ne 0) { throw "fleet setup failed" }
Write-Host ""; Write-Host 'Open a new terminal so that "fleet" is on your PATH.'
