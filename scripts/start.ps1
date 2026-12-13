# Run this from PowerShell on the Vuiz development machine with Docker in Ubuntu WSL.
$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
try {
    if (-not (Test-Path -LiteralPath '.env')) {
        python scripts/init_env.py
        if ($LASTEXITCODE -ne 0) { throw 'Cannot create .env' }
    }
    wsl.exe -d Ubuntu -- docker compose up --build --wait -d
    if ($LASTEXITCODE -ne 0) { throw 'Cannot start Getlink' }
    wsl.exe -d Ubuntu -- docker compose ps
    Write-Output 'Getlink is ready. Keep this terminal open while using Docker in WSL.'
    wsl.exe -d Ubuntu -- docker compose wait api
} finally {
    Pop-Location
}
