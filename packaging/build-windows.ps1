$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if (-not (Test-Path .venv\Scripts\python.exe)) {
    py -3.12 -m venv .venv
}

& .\.venv\Scripts\python.exe -m pip install --upgrade pip
& .\.venv\Scripts\pip.exe install -r requirements-dev.txt
npm ci
New-Item -ItemType Directory -Force node-runtime | Out-Null
$NodeSource = (Get-Command node.exe).Source
Copy-Item $NodeSource node-runtime\node.exe
& .\.venv\Scripts\pyinstaller.exe --clean --noconfirm icomshare.spec

if (-not (Test-Path dist\IcomShare.exe)) {
    throw "IcomShare.exe was not produced"
}

Write-Host "Windows build complete: $Root\dist\IcomShare.exe"
