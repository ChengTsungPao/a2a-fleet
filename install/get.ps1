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

# Edit the user PATH in the registry directly: [Environment]::SetEnvironmentVariable would turn
# a REG_EXPAND_SZ value into REG_SZ and freeze every %VARIABLE% in it.
$key = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey("Environment", $true)
try {
    $userPath = $key.GetValue("Path", "", [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
    $kind = if ($key.GetValueNames() -contains "Path") { $key.GetValueKind("Path") } else { [Microsoft.Win32.RegistryValueKind]::ExpandString }
    $entries = @($userPath -split ";" | Where-Object { $_ -ne "" })
    if ($entries -notcontains $dir) {
        $key.SetValue("Path", ((@($entries) + $dir) -join ";"), $kind)
        # tell running programs (Explorer, new terminals) that the environment changed
        [Environment]::SetEnvironmentVariable("A2A_FLEET_PATH_REFRESH", "1", "User")
        [Environment]::SetEnvironmentVariable("A2A_FLEET_PATH_REFRESH", $null, "User")
        Write-Host "Added $dir to your PATH (open a new terminal to use it)."
    }
} finally {
    $key.Close()
}
& $exe setup @args
if ($LASTEXITCODE -ne 0) { throw "fleet setup failed (exit $LASTEXITCODE)." }
Write-Host ""
Write-Host 'Next: open a new terminal and run "fleet up".'
