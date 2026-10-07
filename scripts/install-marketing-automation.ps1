param(
    [Parameter(Mandatory = $true)]
    [Guid]$CompanyId
)

$ErrorActionPreference = 'Stop'
$launcherPath = Join-Path $PSScriptRoot 'start-marketing-automation.ps1'
$backendRoot = Split-Path -Parent $PSScriptRoot
$taskUser = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$taskName = "Zavorik-Marketing-$CompanyId"
$powershellPath = (Get-Command powershell.exe).Source
$taskArguments = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{0}" -CompanyId {1}' -f $launcherPath, $CompanyId
$action = New-ScheduledTaskAction -Execute $powershellPath -Argument $taskArguments -WorkingDirectory $backendRoot
$periodicTrigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(30) -RepetitionInterval (New-TimeSpan -Minutes 30)
$logonTrigger = New-ScheduledTaskTrigger -AtLogOn -User $taskUser
$principal = New-ScheduledTaskPrincipal -UserId $taskUser -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 5) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

Register-ScheduledTask -TaskName $taskName -Action $action `
    -Trigger @($periodicTrigger, $logonTrigger) -Principal $principal -Settings $settings `
    -Description 'Runs Marketing review and due preparation every 30 minutes while this user is logged in. Publishing remains with the production backend.' `
    -Force | Out-Null
Start-ScheduledTask -TaskName $taskName
Get-ScheduledTask -TaskName $taskName | Select-Object TaskName, State
