param([switch]$Stop, [switch]$NoBrowser)

$ErrorActionPreference = 'Stop'
$ProjectRoot = $PSScriptRoot
$FrontendDir = Join-Path $ProjectRoot 'frontend'
$RuntimeDir = Join-Path $ProjectRoot 'data\launcher'
$StateFile = Join-Path $RuntimeDir 'processes.json'
$DashboardUrl = 'http://127.0.0.1:3001'
$HealthUrl = 'http://127.0.0.1:8001/healthz'

function Test-Backend {
    try {
        $health = Invoke-RestMethod -Uri $HealthUrl -TimeoutSec 2
        return ($health.status -eq 'ok' -and $health.service -eq 'job-agent-api')
    } catch { return $false }
}
function Test-Dashboard {
    try {
        $page = Invoke-WebRequest -Uri $DashboardUrl -UseBasicParsing -TimeoutSec 3
        return ($page.StatusCode -eq 200 -and $page.Content -match 'Job Agent|jobagent')
    } catch { return $false }
}
function Test-Port($Port) {
    return [bool](Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
}
function Read-Records {
    if (Test-Path -LiteralPath $StateFile) {
        try { return @(Get-Content -LiteralPath $StateFile -Raw | ConvertFrom-Json) } catch { throw 'Launcher state could not be read. Inspect data\launcher before continuing.' }
    }
    return @()
}
function Test-OwnedProcess($Record) {
    $process = Get-CimInstance Win32_Process -Filter "ProcessId=$($Record.pid)" -ErrorAction SilentlyContinue
    if (-not $process) { return $false }
    return ($process.CreationDate.ToUniversalTime().Ticks.ToString() -eq [string]$Record.started -and
            $process.ExecutablePath -eq $Record.executable -and $Record.project -eq $ProjectRoot)
}
function Process-Record($Process, $Service) {
    $live = Get-CimInstance Win32_Process -Filter "ProcessId=$($Process.Id)"
    if (-not $live -or -not $live.ExecutablePath) { throw "Could not record the identity of the new $Service process." }
    return @{service=$Service;pid=$Process.Id;started=$live.CreationDate.ToUniversalTime().Ticks.ToString();executable=$live.ExecutablePath;project=$ProjectRoot}
}
function Save-Records($Records) {
    ConvertTo-Json -InputObject @($Records) -Depth 4 | Set-Content -LiteralPath $StateFile -Encoding UTF8
}

New-Item -ItemType Directory -Path $RuntimeDir -Force | Out-Null
$records = @(Read-Records | Where-Object { $_ -and (Test-OwnedProcess $_) })

if ($Stop) {
    # Never kill arbitrary owners of 8001/3001. Only our recorded process trees,
    # with executable + creation time checks to protect against PID reuse.
    if ($records | Where-Object { $_.service -eq 'backend' }) {
        try {
            $snapshot = Invoke-RestMethod 'http://127.0.0.1:8001/legacy/api/system/status' -TimeoutSec 3
            Invoke-RestMethod 'http://127.0.0.1:8001/legacy/api/system/scanner' -Method Post -ContentType 'application/json' -Body '{"action":"stop"}' -TimeoutSec 3 | Out-Null
            if ($snapshot.active_worker) {
                Invoke-RestMethod ("http://127.0.0.1:8001/legacy/api/optimization/" + $snapshot.active_worker.run_id + '/cancel') -Method Post -TimeoutSec 3 | Out-Null
                Start-Sleep -Seconds 2
            }
        } catch { Write-Warning 'Backend was unavailable for the stop request; stopping the recorded process.' }
    }
    foreach ($record in $records) {
        if (Test-OwnedProcess $record) {
            & taskkill.exe /PID $record.pid /T /F | Out-Null
            Write-Host "Stopped launcher-owned $($record.service)."
        }
    }
    Save-Records @()
    Write-Host 'Launcher-owned services stopped. Independently started services were left running.'
    exit 0
}

$pythonPath = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
$nextCli = Join-Path $FrontendDir 'node_modules\next\dist\bin\next'
if (-not (Test-Path -LiteralPath $pythonPath)) { throw 'Create .venv and install requirements.txt first. See PROJECT_STATUS_AND_START_GUIDE.md.' }
if (-not (Test-Path -LiteralPath $nextCli)) { throw 'Run npm ci in frontend first.' }
$nodePath = (Get-Command node -ErrorAction Stop).Source

if (-not (Test-Backend)) {
    if (Test-Port 8001) { throw 'Port 8001 is occupied by a service that is not the expected healthy backend. Stop it from its own terminal.' }
    $env:JOB_TRACKER_UI_ORIGIN = $DashboardUrl
    $env:JOB_TRACKER_GOOGLE_REDIRECT_URI = 'http://localhost:8001/legacy/api/google/callback'
    $process = Start-Process -FilePath $pythonPath -ArgumentList @('-m', 'uvicorn', 'backend.main:app', '--app-dir', ('"' + $ProjectRoot + '"'), '--host', '127.0.0.1', '--port', '8001', '--workers', '1') -WorkingDirectory $ProjectRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $RuntimeDir 'backend.out.log') -RedirectStandardError (Join-Path $RuntimeDir 'backend.err.log')
    $records += Process-Record $process 'backend'
    Save-Records $records
} else { Write-Host 'Reusing the healthy backend on 8001.' }

if (-not (Test-Dashboard)) {
    if (Test-Port 3001) { throw 'Port 3001 is occupied, but the dashboard is not ready. Wait or inspect that process; the launcher will not terminate it.' }
    $env:NEXT_PUBLIC_API_BASE = 'http://127.0.0.1:8001/legacy'
    $process = Start-Process -FilePath $nodePath -ArgumentList @(('"' + $nextCli + '"'), 'dev', '--hostname', '127.0.0.1', '--port', '3001') -WorkingDirectory $FrontendDir -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $RuntimeDir 'frontend.out.log') -RedirectStandardError (Join-Path $RuntimeDir 'frontend.err.log')
    $records += Process-Record $process 'frontend'
    Save-Records $records
} else { Write-Host 'Reusing the dashboard on 3001. Check its API address in Connections.' }

$ready = $false
Write-Host 'Waiting for backend and dashboard...'
for ($attempt = 0; $attempt -lt 15; $attempt++) {
    if ((Test-Backend) -and (Test-Dashboard)) { $ready = $true; break }
    Start-Sleep -Milliseconds 500
}
if (-not $ready) { throw 'Services did not become ready. Inspect data\launcher logs; do not start duplicate instances.' }
if (-not $NoBrowser) { Start-Process $DashboardUrl }
Write-Host "Ready: $DashboardUrl"
Write-Host 'Stop launcher-owned services with .\start-app.ps1 -Stop. Logs: data\launcher (may contain private application data).'
