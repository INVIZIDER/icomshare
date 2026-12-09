$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if (-not (Test-Path .venv\Scripts\python.exe)) {
    py -3.12 -m venv .venv
}

& .\.venv\Scripts\python.exe -m pip install --upgrade pip
& .\.venv\Scripts\pip.exe install -r requirements-dev.txt
& .\.venv\Scripts\pyinstaller.exe --clean --noconfirm soundshare.spec

if (-not (Test-Path dist\SoundShare.exe)) {
    throw "SoundShare.exe was not produced"
}

Write-Host "Windows build complete: $Root\dist\SoundShare.exe"
