# Install Desktop Agent for this user only, or remove it with -Uninstall.
param([switch]$Uninstall)
$ErrorActionPreference = "Stop"
$app = Join-Path $env:LOCALAPPDATA "DesktopAgent"
$shortcut = Join-Path ([Environment]::GetFolderPath("Programs")) "Desktop Agent.lnk"
$run = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"

if ($Uninstall) {
    if (Test-Path "$app\venv") { Remove-Item -Recurse -Force "$app\venv" }
    if (Test-Path $shortcut) { Remove-Item $shortcut }
    Remove-ItemProperty -Path $run -Name "desktop-agent" -ErrorAction SilentlyContinue
    Write-Host "Removed. Your settings and keys are still in $HOME\.config\desktop-agent"
    exit 0
}

if (-not (Get-Command py -ErrorAction SilentlyContinue)) {
    Write-Error "Install Python 3.11 or later from https://www.python.org first."
}
New-Item -ItemType Directory -Force $app | Out-Null
py -3 -m venv "$app\venv"
if ($LASTEXITCODE) { throw "Couldn't create the Python environment." }
if (Get-Process desktop-agent-app -ErrorAction SilentlyContinue) {
    throw "Quit Desktop Agent from its tray icon first, then run this again."
}
& "$app\venv\Scripts\python.exe" -m pip install --quiet --upgrade --force-reinstall --no-deps $PSScriptRoot
if ($LASTEXITCODE) { throw "Couldn't install the app." }
& "$app\venv\Scripts\python.exe" -m pip install --quiet $PSScriptRoot
if ($LASTEXITCODE) { throw "Couldn't install the app's packages." }
$link = (New-Object -ComObject WScript.Shell).CreateShortcut($shortcut)
$link.TargetPath = "$app\venv\Scripts\desktop-agent-app.exe"
$link.Save()
Write-Host "Installed. Open Desktop Agent from the Start menu."
