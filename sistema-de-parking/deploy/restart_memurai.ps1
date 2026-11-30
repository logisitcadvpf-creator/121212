<#
.SYNOPSIS
    Reinicia el servicio Memurai (Redis para Windows).

.DESCRIPTION
    Memurai en su edición Developer solo corre ~10 días seguidos antes de
    detenerse. Esta acción reinicia el servicio para resetear ese contador.
    Pensado para correr como tarea programada los domingos a las 04:00
    (ventana de bajo tráfico; 4 AM para no pisar las limpiezas de Celery de
    las 3:00/3:30), registrada por deploy\register_tasks.ps1.

    Al reiniciar Memurai se cae la conexión Redis de los procesos del parking;
    todos tienen reconexión / health-checks, así que se reconectan solos. Por eso
    se elige la madrugada del domingo.
#>

$ErrorActionPreference = 'Stop'

$logDir = 'C:\parking_logs'
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir | Out-Null }
$logFile = Join-Path $logDir 'memurai_restart.log'
$ts = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'

function Log($msg) { "$ts - $msg" | Out-File -Append -Encoding utf8 $logFile }

try {
    $svc = Get-Service -Name 'Memurai*' -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $svc) {
        Log "ERROR: no se encontró el servicio Memurai."
        exit 1
    }
    Log "Reiniciando servicio '$($svc.Name)' (estado actual: $($svc.Status))..."
    Restart-Service -Name $svc.Name -Force
    Start-Sleep -Seconds 3
    $svc.Refresh()
    if ($svc.Status -eq 'Running') {
        Log "OK: '$($svc.Name)' reiniciado correctamente (Running)."
    } else {
        Log "AVISO: '$($svc.Name)' quedó en estado $($svc.Status). Intentando Start-Service..."
        Start-Service -Name $svc.Name
        Log "Estado final: $((Get-Service -Name $svc.Name).Status)"
    }
} catch {
    Log "ERROR al reiniciar Memurai: $_"
    exit 1
}
