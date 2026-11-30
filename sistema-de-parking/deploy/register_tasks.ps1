#Requires -Version 5
<#
.SYNOPSIS
    Registra las tareas programadas de parking-rottec en Windows Task Scheduler.

.DESCRIPTION
    Crea (o re-crea) dos tareas, corriendo como SYSTEM con privilegios máximos y
    aunque no haya sesión iniciada:

      1. "Parking Memurai Restart"  → domingos 04:00, ejecuta deploy\restart_memurai.ps1.
         Memurai Developer se frena a los ~10 días; este reinicio resetea el contador.
         A las 04:00 (no 03:00) para no pisar las limpiezas de Celery (domingo 3:00/3:30).

      2. "Parking Autostart"        → al iniciar el sistema, ejecuta parking.ps1.
         Levanta los 5 servicios si el server se reinicia, sin login manual.

    Idempotente: si las tareas ya existen, se eliminan y se vuelven a crear.
    Requiere PowerShell COMO ADMINISTRADOR.

.PARAMETER Root
    Raíz del proyecto. Por defecto, la carpeta padre de /deploy.
#>

[CmdletBinding()]
param(
    [string]$Root,
    [string]$RunAsUser = 'SYSTEM'   # Cuenta con la que corren las tareas
)

$ErrorActionPreference = 'Stop'

if (-not $Root) {
    $Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
}
$deploy        = Join-Path $Root 'deploy'
$memuraiScript = Join-Path $deploy 'restart_memurai.ps1'
$parkingScript = Join-Path $Root 'parking.ps1'

function Test-Admin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    return ([Security.Principal.WindowsPrincipal]$id).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}
if (-not (Test-Admin)) {
    Write-Host "ERROR: ejecutá esto en PowerShell COMO ADMINISTRADOR." -ForegroundColor Red
    exit 1
}

if (-not (Test-Path $memuraiScript)) { Write-Host "ERROR: no existe $memuraiScript" -ForegroundColor Red; exit 1 }
if (-not (Test-Path $parkingScript)) { Write-Host "ERROR: no existe $parkingScript" -ForegroundColor Red; exit 1 }

$principal = New-ScheduledTaskPrincipal -UserId $RunAsUser -LogonType ServiceAccount -RunLevel Highest

function Register-Task($name, $action, $trigger, $settings) {
    if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $name -Confirm:$false
        Write-Host "  (re-creando tarea existente '$name')" -ForegroundColor DarkGray
    }
    Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger `
        -Principal $principal -Settings $settings -Description "parking-rottec" | Out-Null
    Write-Host "  OK: tarea '$name' registrada" -ForegroundColor Green
}

# ---------------------------------------------------------------
# 1) Reinicio semanal de Memurai — domingos 04:00
#    (4 AM y no 3 AM para no pisar las limpiezas de Celery de 3:00/3:30)
# ---------------------------------------------------------------
$memuraiAction = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$memuraiScript`""
$memuraiTrigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday -At 4:00AM
$memuraiSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-Task 'Parking Memurai Restart' $memuraiAction $memuraiTrigger $memuraiSettings

# ---------------------------------------------------------------
# 2) Autostart de parking.ps1 — al iniciar el sistema
# ---------------------------------------------------------------
$parkingAction = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$parkingScript`"" `
    -WorkingDirectory $Root
$parkingTrigger = New-ScheduledTaskTrigger -AtStartup
# ExecutionTimeLimit 0 = sin límite (parking.ps1 es un supervisor que corre indefinidamente).
# Reinicia la tarea si el proceso muere.
$parkingSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
Register-Task 'Parking Autostart' $parkingAction $parkingTrigger $parkingSettings

Write-Host "`nTareas programadas listas. Verificá en 'Programador de tareas' o con:" -ForegroundColor White
Write-Host "  Get-ScheduledTask -TaskName 'Parking*'" -ForegroundColor White
Write-Host "Probar el reinicio de Memurai ahora:" -ForegroundColor White
Write-Host "  Start-ScheduledTask -TaskName 'Parking Memurai Restart'" -ForegroundColor White
