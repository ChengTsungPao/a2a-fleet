# Installs, updates and removes the built installer for real. For a throwaway machine (CI):
# it changes the user's PATH, Start menu and login programs.
param([string]$Setup = "dist\fleet-windows-x86_64-setup.exe")
$ErrorActionPreference = "Stop"
$app = "$env:LOCALAPPDATA\Programs\a2a-fleet"
$home_ = $env:FLEET_HOME
$run = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
$uninstall = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*"
$link = "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\a2a-fleet.lnk"

function Assert-That($what, $ok) { if (-not $ok) { throw "FAILED: $what" }; Write-Host "ok: $what" }
function Wait-Until($what, [scriptblock]$test) {
    foreach ($i in 1..60) { if (& $test) { Write-Host "ok: $what"; return }; Start-Sleep 1 }
    throw "FAILED (60 s): $what"
}
function Get-UserPath { (Get-Item HKCU:\Environment).GetValue("Path", "", "DoNotExpandEnvironmentNames") }
function Get-Node { Get-CimInstance Win32_Process -Filter "Name='fleet.exe'" | Where-Object { $_.CommandLine -match " serve" } }
function Test-Node {
    try {
        $port = [regex]::Match((Get-Content "$home_\fleet.toml" -Raw), '(?m)^port = (\d+)').Groups[1].Value
        (Invoke-RestMethod "http://127.0.0.1:$port/healthz" -TimeoutSec 2).status -eq "ok"
    } catch { $false }
}
function Invoke-Setup($file, $arguments) {
    $p = Start-Process $file -ArgumentList $arguments -PassThru   # -Wait would also wait for the tray
    if (-not $p.WaitForExit(120000)) { throw "$file did not finish" }
    if ($p.ExitCode -ne 0) { throw "$file ended with $($p.ExitCode)" }
}

$before = Get-UserPath
try {
    Invoke-Setup $Setup "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /TASKS=autostart /LOG=$env:TEMP\install.log"
    Assert-That "Start menu shortcut" (Test-Path $link)
    Assert-That "listed in Installed apps" (Get-ItemProperty $uninstall | Where-Object DisplayName -like "a2a-fleet*")
    Assert-That "starts at login" ((Get-ItemProperty $run)."a2a-fleet" -eq "`"$app\fleet-tray.exe`"")
    Assert-That "on PATH once" (@((Get-UserPath) -split ";" | Where-Object { $_ -eq $app }).Count -eq 1)
    Wait-Until "first run sets up and serves" { Test-Node }
    Assert-That "the tray icon program stays running" (Get-Process fleet-tray -ErrorAction SilentlyContinue)
    & "$app\fleet.exe" nodes; Assert-That "fleet nodes" ($LASTEXITCODE -eq 0)

    $old = (Get-Node | Select-Object -First 1).ProcessId
    Stop-Process -Id $old -Force
    Wait-Until "a node that ended is started again" { (Test-Node) -and (Get-Node).ProcessId -ne $old }

    $config = Get-FileHash "$home_\fleet.toml"
    $old = (Get-Node | Select-Object -First 1).ProcessId
    Invoke-Setup $Setup "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /MERGETASKS=!autostart /LOG=$env:TEMP\update.log"
    Wait-Until "updated while running, and serving again" { (Test-Node) -and (Get-Node).ProcessId -ne $old }
    Assert-That "config kept" ((Get-FileHash "$home_\fleet.toml").Hash -eq $config.Hash)
    Assert-That "still on PATH once" (@((Get-UserPath) -split ";" | Where-Object { $_ -eq $app }).Count -eq 1)

    Invoke-Setup "$app\unins000.exe" "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART"
    Wait-Until "program folder removed" { -not (Test-Path $app) }
    Assert-That "nothing left running" (-not (Get-Process fleet, fleet-tray -ErrorAction SilentlyContinue))
    Assert-That "shortcut removed" (-not (Test-Path $link))
    Assert-That "login entry removed" (-not (Get-ItemProperty $run)."a2a-fleet")
    Assert-That "PATH as before" ((Get-UserPath) -eq $before)
    Assert-That "the user's config is left alone" (Test-Path "$home_\fleet.toml")
} catch {
    Get-Content "$home_\serve.log", "$env:TEMP\install.log", "$env:TEMP\update.log" -Tail 40 -ErrorAction SilentlyContinue
    throw
}
