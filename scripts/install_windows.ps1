# Installs on Windows: virtual environment, the program and a desktop shortcut that starts the dashboard.
# Running it again is harmless. With -Schedule it also sets up the daily run and the market brief.
#   powershell -ExecutionPolicy Bypass -File scripts\install_windows.ps1
param(
    [string]$Python,  # path to python.exe, if the one found automatically is not the right one
    [switch]$Schedule
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$venvPython = Join-Path $root ".venv\Scripts\python.exe"

# Other programs bring their own python.exe along, so every candidate is asked whether it can do the job.
function Test-Python([string]$exe) {
    if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { return $false }
    # a MinGW Python, as shipped with some programs, builds an environment that does not work
    $check = "import sys, sysconfig, venv, ensurepip; sys.exit(sys.version_info < (3, 11) or 'mingw' in sysconfig.get_platform())"
    try { & $exe -c $check *> $null } catch { return $false }
    return $LASTEXITCODE -eq 0
}

if (-not (Test-Path $venvPython)) {
    # not every installer puts Python on the PATH, so the usual folders are searched too
    $folders = "$env:LOCALAPPDATA\Programs\Python\Python3*", "$env:ProgramFiles\Python3*",
        "$env:ProgramData\anaconda3", "$env:USERPROFILE\anaconda3"
    $installed = Get-ChildItem ($folders | ForEach-Object { "$_\python.exe" }) -ErrorAction SilentlyContinue |
        Sort-Object FullName -Descending | ForEach-Object FullName
    $candidates = if ($Python) { @($Python) } else { @("py", "python", "python3") + @($installed) }
    $found = $candidates | Where-Object { Test-Python $_ } | Select-Object -First 1
    if (-not $found) {
        throw "No Python 3.11 or newer found. Install it from https://www.python.org/downloads/ or name it with -Python C:\path\to\python.exe"
    }
    Write-Host "Creating the virtual environment with $found ..."
    & $found -m venv (Join-Path $root ".venv")
    if ($LASTEXITCODE -ne 0) {
        Remove-Item (Join-Path $root ".venv") -Recurse -Force -ErrorAction SilentlyContinue  # half built, by this run
        throw "The virtual environment could not be created."
    }
}

Write-Host "Installing the program, this takes a few minutes the first time ..."
& $venvPython -m pip install --quiet -e $root
if ($LASTEXITCODE -ne 0) { throw "The installation failed, see the messages above. If the program is still running, close it and run this again." }

$desktop = [Environment]::GetFolderPath("Desktop")
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut((Join-Path $desktop "Elliott Wave Scanner.lnk"))
$link.TargetPath = Join-Path $root ".venv\Scripts\elliott.exe"
$link.Arguments = "dashboard --bot"
$link.WorkingDirectory = $root
$link.WindowStyle = 7  # minimized, the window keeps the server running
$link.Description = "Start dashboard and Telegram bot"
$link.IconLocation = "$env:SystemRoot\System32\imageres.dll,144"
$link.Save()
Write-Host "Desktop shortcut 'Elliott Wave Scanner' created."

if ($Schedule) {
    & (Join-Path $PSScriptRoot "setup_windows.ps1")
    Write-Host "Daily run (08:00 and 18:00) and market brief (08:30) scheduled."
}
Write-Host "Done. Start it with the shortcut and click 'Update prices' once to load the prices."
