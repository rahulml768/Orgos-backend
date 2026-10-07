param(
    [Parameter(Mandatory = $true)]
    [Guid]$CompanyId,
    [ValidateRange(1, 5)]
    [int]$Limit = 1
)

$ErrorActionPreference = 'Stop'
$backendRoot = Split-Path -Parent $PSScriptRoot
$pythonPath = Join-Path $backendRoot 'venv\Scripts\python.exe'
$workerPath = Join-Path $PSScriptRoot 'run_marketing_automation.py'
$logDirectory = Join-Path $backendRoot "storage\marketing-automation\$CompanyId"
New-Item -ItemType Directory -Path $logDirectory -Force | Out-Null
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'

# Keep the scheduled action alive for the worker's whole run. Task Scheduler's
# IgnoreNew policy plus the worker's OS file lock reject overlapping invocations.
$workerProcess = Start-Process -FilePath $pythonPath `
    -ArgumentList @('-u', ('"{0}"' -f $workerPath), '--company-id', $CompanyId.ToString(), '--limit', $Limit.ToString()) `
    -WorkingDirectory $backendRoot -WindowStyle Hidden -Wait -PassThru `
    -RedirectStandardOutput (Join-Path $logDirectory 'stdout.log') `
    -RedirectStandardError (Join-Path $logDirectory 'stderr.log')
exit $workerProcess.ExitCode
