$ServiceName = "Memurai"
$Host = "127.0.0.1"
$Port = 6379
$BaseDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$LogFile = Join-Path $BaseDir "memurai-watchdog.log"
$Now = Get-Date -Format "yyyy-MM-dd HH:mm:ss"

function Write-Log($message) {
    Add-Content -Path $LogFile -Value "[$Now] $message"
}

Write-Host "--------------------------------------------------"
Write-Host " Memurai Watchdog - $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
Write-Host "--------------------------------------------------"

$service = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue

if ($null -eq $service) {
    Write-Host "❌ Servicio Memurai no encontrado"
    Write-Log "ERROR: Servicio Memurai no encontrado"
    exit 1
}

if ($service.Status -ne "Running") {
    Write-Host "⚠️ Memurai está DETENIDO. Intentando iniciar..."
    Write-Log "Memurai detenido. Intentando iniciar el servicio."

    try {
        Start-Service -Name $ServiceName
        Start-Sleep -Seconds 3
        Write-Host "✅ Memurai iniciado correctamente"
        Write-Log "Memurai iniciado correctamente"
    } catch {
        Write-Host "❌ ERROR al iniciar Memurai"
        Write-Log "ERROR al iniciar Memurai: $_"
        exit 1
    }

    exit 0
}

Write-Host "ℹ️ Servicio Memurai activo. Verificando puerto $Port..."

$portCheck = Test-NetConnection -ComputerName $Host -Port $Port -WarningAction SilentlyContinue

if (-not $portCheck.TcpTestSucceeded) {
    Write-Host "⚠️ Puerto $Port NO responde. Reiniciando Memurai..."
    Write-Log "Puerto $Port no responde. Reiniciando Memurai."

    try {
        Restart-Service -Name $ServiceName -Force
        Start-Sleep -Seconds 3
        Write-Host "✅ Memurai reiniciado correctamente"
        Write-Log "Memurai reiniciado correctamente"
    } catch {
        Write-Host "❌ ERROR al reiniciar Memurai"
        Write-Log "ERROR al reiniciar Memurai: $_"
        exit 1
    }
} else {
    Write-Host "✅ Memurai operativo (servicio y puerto OK)"
}
