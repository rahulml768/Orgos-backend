# restart-backend.ps1
# Kills EVERY OrgOS backend process (port holders + any run.py / uvicorn, venv or
# system python) and starts exactly ONE clean server. No --reload, so there is
# never a duplicate reload-worker fighting for the port — one process, one server.
# Edit code -> run this script -> fresh clean server with the new code.

$ErrorActionPreference = 'SilentlyContinue'
$port   = 8000
$root   = Split-Path -Parent $MyInvocation.MyCommand.Path
$venvPy = Join-Path $root 'venv\Scripts\python.exe'

if (-not (Test-Path $venvPy)) {
    Write-Host "venv python not found at $venvPy — create it with: python -m venv venv" -ForegroundColor Red
    exit 1
}

function Kill-Tree($procId) {
    # kill children first (uvicorn --reload spawns a multiprocessing worker whose
    # cmdline says only 'spawn_main' — the parent match below would miss it)
    Get-CimInstance Win32_Process -Filter "ParentProcessId=$procId" -EA SilentlyContinue |
        ForEach-Object { Kill-Tree $_.ProcessId }
    Stop-Process -Id $procId -Force -EA SilentlyContinue
}

Write-Host "Stopping existing backend processes..." -ForegroundColor Yellow
# 1) whoever owns the port (and its whole tree)
Get-NetTCPConnection -LocalPort $port -State Listen -EA SilentlyContinue |
    Select-Object -ExpandProperty OwningProcess -Unique |
    ForEach-Object { Kill-Tree $_ }
# 2) any python running this app by command line (and its tree)
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -match 'run\.py' -or $_.CommandLine -match 'uvicorn' } |
    ForEach-Object { Kill-Tree $_.ProcessId }

Start-Sleep -Seconds 2

# make sure the port is really free before we bind — sweep the owner + any leftover
# multiprocessing worker until it clears (max ~6s)
for ($t = 0; $t -lt 6; $t++) {
    $held = Get-NetTCPConnection -LocalPort $port -State Listen -EA SilentlyContinue
    if (-not $held) { break }
    Write-Host "Port $port still held by pid $($held.OwningProcess) — force killing" -ForegroundColor Red
    Kill-Tree $held.OwningProcess
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
        Where-Object { $_.CommandLine -match 'spawn_main|multiprocessing-fork' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -EA SilentlyContinue }
    Start-Sleep -Seconds 1
}

# UTF-8 so emoji/unicode in logs (the monitoring heartbeat) don't crash on the
# Windows cp1252 console. Inherited by the child process below.
$env:PYTHONUTF8       = '1'
$env:PYTHONIOENCODING = 'utf-8'

Write-Host "Starting ONE clean backend on http://127.0.0.1:$port ..." -ForegroundColor Green
Start-Process -FilePath $venvPy `
    -ArgumentList '-m','uvicorn','app.main:app','--host','127.0.0.1','--port',"$port" `
    -WorkingDirectory $root

# wait for it to come up
$up = $null
for ($i = 0; $i -lt 25; $i++) {
    Start-Sleep -Seconds 1
    $up = Get-NetTCPConnection -LocalPort $port -State Listen -EA SilentlyContinue
    if ($up) { break }
}

if ($up) {
    Write-Host "Backend UP  ->  http://127.0.0.1:$port   (pid $($up.OwningProcess))" -ForegroundColor Green
    Write-Host "Logs are in the new window. Close it (or re-run this script) to stop." -ForegroundColor DarkGray
} else {
    Write-Host "Backend did NOT come up in time — check the new window for errors." -ForegroundColor Red
    exit 1
}
