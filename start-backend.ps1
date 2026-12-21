param([ValidateRange(1024, 65535)][int]$Port = 8000)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$pythonPath = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonPath)) {
    throw 'Python environment is missing. Run: py -m venv .venv, then .\.venv\Scripts\python.exe -m pip install -r requirements.txt'
}
$env:JOB_TRACKER_GOOGLE_REDIRECT_URI = "http://localhost:$Port/legacy/api/google/callback"
Write-Host "Starting this project backend at http://127.0.0.1:$Port"
Write-Host 'Python source changes reload automatically. Keep this terminal open; Ctrl+C stops it.'
& $pythonPath -m uvicorn backend.main:app --app-dir $PSScriptRoot --host 127.0.0.1 --port $Port --reload --reload-dir (Join-Path $PSScriptRoot 'jobtracker') --reload-dir (Join-Path $PSScriptRoot 'backend')
exit $LASTEXITCODE
