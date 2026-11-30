# =============================================================================
# Monitor de memoria del proceso OCR
# =============================================================================
# Ejecutar este script en segundo plano para monitorear el consumo de memoria
# del proceso OCR y reiniciarlo automáticamente si excede un límite
# =============================================================================

param(
    [int]$MaxMemoryMB = 4096,        # Límite de memoria en MB (4GB por defecto)
    [int]$CheckIntervalSeconds = 300  # Verificar cada 5 minutos
)

$logFile = "C:\parking_logs\ocr_memory_monitor.log"

# Crear directorio de logs si no existe
$logDir = "C:\parking_logs"
if (-not (Test-Path $logDir)) {
    New-Item -ItemType Directory -Path $logDir | Out-Null
}

Write-Host "==================================================================="
Write-Host "MONITOR DE MEMORIA DEL PROCESO OCR"
Write-Host "==================================================================="
Write-Host "Límite de memoria: $MaxMemoryMB MB"
Write-Host "Intervalo de verificación: $CheckIntervalSeconds segundos"
Write-Host "Presiona Ctrl+C para detener"
Write-Host "==================================================================="

while ($true) {
    $timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"

    # Buscar procesos python.exe en carpeta OCR
    $ocrProcesses = Get-Process python -ErrorAction SilentlyContinue | Where-Object {
        $_.Path -like "*\OCR\*"
    }

    if ($ocrProcesses) {
        foreach ($proc in $ocrProcesses) {
            $pid = $proc.Id
            $memoryMB = [math]::Round($proc.WorkingSet64 / 1MB, 2)
            $virtualMemoryGB = [math]::Round($proc.VirtualMemorySize64 / 1GB, 2)
            $runtime = (Get-Date) - $proc.StartTime
            $cpuPercent = [math]::Round($proc.CPU, 2)

            $status = "✓ OK"
            $action = "ninguna"

            # Verificar si excede el límite
            if ($memoryMB -gt $MaxMemoryMB) {
                $status = "⚠️  CRÍTICO"
                $action = "REINICIANDO PROCESO"

                $message = "$timestamp - $status - PID $pid excedió límite de memoria"
                $message += "`n  Memoria física: ${memoryMB}MB (límite: ${MaxMemoryMB}MB)"
                $message += "`n  Memoria virtual: ${virtualMemoryGB}GB"
                $message += "`n  Uptime: $runtime"
                $message += "`n  Acción: $action"

                Write-Host $message -ForegroundColor Red
                Write-Output $message | Out-File -Append $logFile

                # Matar el proceso
                try {
                    Stop-Process -Id $pid -Force
                    Write-Host "  ✓ Proceso $pid terminado" -ForegroundColor Yellow
                    Write-Output "$timestamp - Proceso $pid terminado exitosamente" | Out-File -Append $logFile

                    # Esperar 5 segundos
                    Start-Sleep -Seconds 5

                    # Reiniciar OCR
                    $ocrPath = "C:\Users\Administrador\OCR"
                    $ocrScript = "main.py"

                    Set-Location $ocrPath
                    Start-Process -FilePath ".\.venv\Scripts\python.exe" -ArgumentList $ocrScript -WindowStyle Hidden

                    Write-Host "  ✓ Proceso OCR reiniciado" -ForegroundColor Green
                    Write-Output "$timestamp - Proceso OCR reiniciado exitosamente" | Out-File -Append $logFile

                } catch {
                    Write-Host "  ✗ Error: $_" -ForegroundColor Red
                    Write-Output "$timestamp - ERROR: $_" | Out-File -Append $logFile
                }

            } elseif ($memoryMB -gt ($MaxMemoryMB * 0.7)) {
                # Advertencia al 70% del límite
                $status = "⚠️  ADVERTENCIA"
                Write-Host "$timestamp - $status - PID $pid usando ${memoryMB}MB (${virtualMemoryGB}GB virtual) - Uptime: $runtime" -ForegroundColor Yellow
            } else {
                # Normal
                Write-Host "$timestamp - $status - PID $pid usando ${memoryMB}MB (${virtualMemoryGB}GB virtual) - Uptime: $runtime" -ForegroundColor Green
            }

            # Log periódico cada 30 minutos (6 iteraciones de 5 min)
            if (((Get-Date).Minute % 30) -eq 0) {
                $logMessage = "$timestamp - Estado: $status - PID $pid - Memoria: ${memoryMB}MB - Virtual: ${virtualMemoryGB}GB - CPU: ${cpuPercent}s - Uptime: $runtime"
                Write-Output $logMessage | Out-File -Append $logFile
            }
        }
    } else {
        Write-Host "$timestamp - ⚠️  No se encontró proceso OCR corriendo" -ForegroundColor Yellow

        # Log cada 30 minutos
        if (((Get-Date).Minute % 30) -eq 0) {
            Write-Output "$timestamp - ADVERTENCIA: No se encontró proceso OCR corriendo" | Out-File -Append $logFile
        }
    }

    # Esperar antes de la siguiente verificación
    Start-Sleep -Seconds $CheckIntervalSeconds
}

# =============================================================================
# INSTRUCCIONES DE USO:
# =============================================================================
# Ejecutar manualmente:
#   .\monitor_ocr_memory.ps1
#
# Con límite personalizado (2GB):
#   .\monitor_ocr_memory.ps1 -MaxMemoryMB 2048
#
# Verificar cada 2 minutos:
#   .\monitor_ocr_memory.ps1 -CheckIntervalSeconds 120
#
# Ejecutar como servicio de Windows:
#   1. Usar NSSM (Non-Sucking Service Manager)
#   2. nssm install OCRMemoryMonitor
#   3. Path: powershell.exe
#   4. Arguments: -ExecutionPolicy Bypass -File "C:\ruta\monitor_ocr_memory.ps1"
# =============================================================================
