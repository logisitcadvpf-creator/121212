# =============================================================================
# Script PowerShell para reiniciar el proceso OCR automáticamente
# =============================================================================
# Este script debe ejecutarse como Tarea Programada en Windows
# Programar para ejecutar cada 2-3 horas
# =============================================================================

$logFile = "C:\parking_logs\ocr_restart.log"
$timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"

# Crear directorio de logs si no existe
$logDir = "C:\parking_logs"
if (-not (Test-Path $logDir)) {
    New-Item -ItemType Directory -Path $logDir | Out-Null
}

Write-Output "$timestamp - Iniciando reinicio de proceso OCR..." | Out-File -Append $logFile

# Buscar procesos python.exe que estén en la carpeta OCR
$ocrProcesses = Get-Process python -ErrorAction SilentlyContinue | Where-Object {
    $_.Path -like "*\OCR\*"
}

if ($ocrProcesses) {
    Write-Output "$timestamp - Encontrados $($ocrProcesses.Count) procesos OCR" | Out-File -Append $logFile

    foreach ($proc in $ocrProcesses) {
        $pid = $proc.Id
        $memory = [math]::Round($proc.WorkingSet64 / 1MB, 2)
        $runtime = (Get-Date) - $proc.StartTime

        Write-Output "$timestamp - PID $pid - Memoria: ${memory}MB - Uptime: $runtime" | Out-File -Append $logFile

        # Matar el proceso
        try {
            Stop-Process -Id $pid -Force
            Write-Output "$timestamp - PID $pid terminado exitosamente" | Out-File -Append $logFile
        } catch {
            Write-Output "$timestamp - ERROR al terminar PID $pid : $_" | Out-File -Append $logFile
        }
    }

    # Esperar 5 segundos
    Start-Sleep -Seconds 5

    # Reiniciar el proceso OCR
    # AJUSTA ESTA RUTA según dónde está tu aplicación OCR
    $ocrPath = "C:\Users\Administrador\OCR"
    $ocrScript = "main.py"  # o el nombre de tu script principal

    try {
        # Cambiar al directorio OCR
        Set-Location $ocrPath

        # Iniciar el proceso en background
        # AJUSTA EL COMANDO según cómo inicias tu OCR
        Start-Process -FilePath ".\.venv\Scripts\python.exe" -ArgumentList $ocrScript -WindowStyle Hidden

        Write-Output "$timestamp - Proceso OCR reiniciado exitosamente" | Out-File -Append $logFile
    } catch {
        Write-Output "$timestamp - ERROR al reiniciar OCR: $_" | Out-File -Append $logFile
    }
} else {
    Write-Output "$timestamp - No se encontraron procesos OCR corriendo" | Out-File -Append $logFile
    Write-Output "$timestamp - Considera iniciar el proceso OCR manualmente" | Out-File -Append $logFile
}

Write-Output "$timestamp - Script completado`n" | Out-File -Append $logFile

# =============================================================================
# INSTRUCCIONES PARA CONFIGURAR TAREA PROGRAMADA:
# =============================================================================
# 1. Abrir "Programador de tareas" (Task Scheduler)
# 2. Crear tarea básica
# 3. Nombre: "Reiniciar OCR cada 3 horas"
# 4. Desencadenador: Diariamente, repetir cada 3 horas
# 5. Acción: Iniciar programa
#    - Programa: powershell.exe
#    - Argumentos: -ExecutionPolicy Bypass -File "C:\ruta\a\restart_ocr_scheduled.ps1"
# 6. Configurar para ejecutar con privilegios más altos
# 7. Ejecutar aunque el usuario no haya iniciado sesión
# =============================================================================
