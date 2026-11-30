<#
.SYNOPSIS
    Deshabilita (o reactiva con -Revert) Windows Update en el server de prod.

.DESCRIPTION
    Server mantenido a mano: se evita que Windows baje/instale/reinicie solo.
    Aplica varias capas porque en Windows 11 frenar 'wuauserv' no alcanza
    (WaaSMedicSvc lo revive). Capas:
      1. Politica GPO: NoAutoUpdate=1 (Configure Automatic Updates = Disabled)
      2. Servicio wuauserv (Windows Update)      -> Disabled + Stop
      3. Servicio WaaSMedicSvc (Update Medic)    -> Start=4 (best-effort)
      4. Servicio UsoSvc (Update Orchestrator)   -> Start=4 (best-effort)
      5. Delivery Optimization (DoSvc)           -> Manual (best-effort)

    Algunos servicios estan protegidos por el sistema; si una capa da
    'Access denied' se reporta y se sigue. Con las capas 1+2+3 ya alcanza
    en la mayoria de los casos.

    OJO: queda SIN parches de seguridad hasta reactivar. Para actualizar a mano:
      .\deploy\disable_windows_update.ps1 -Revert   # reactiva
      (actualizas por Configuracion > Windows Update)
      .\deploy\disable_windows_update.ps1           # vuelve a deshabilitar

    Texto en ASCII puro (PS 5.1 lee .ps1 como ANSI sin BOM).

.NOTES
    Correr COMO ADMINISTRADOR.
    Uso:  powershell -NoProfile -ExecutionPolicy Bypass -File .\deploy\disable_windows_update.ps1
    Rev.: powershell -NoProfile -ExecutionPolicy Bypass -File .\deploy\disable_windows_update.ps1 -Revert
#>

[CmdletBinding()]
param([switch]$Revert)

$ErrorActionPreference = 'Continue'

function Ok($m)   { Write-Host "  [OK]    $m" -ForegroundColor Green }
function Warn($m) { Write-Host "  [AVISO] $m" -ForegroundColor Yellow }
function Bad($m)  { Write-Host "  [ERROR] $m" -ForegroundColor Red }
function Info($m) { Write-Host "  $m" -ForegroundColor Gray }

function Test-Admin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    return ([Security.Principal.WindowsPrincipal]$id).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}
if (-not (Test-Admin)) {
    Bad "Ejecuta esto en PowerShell COMO ADMINISTRADOR."
    exit 1
}

$auPath = 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU'

# Setea el valor 'Start' de un servicio via registro (4=disabled, 3=manual, 2=auto).
# Devuelve $true si pudo, $false si el servicio esta protegido (Access denied).
function Set-SvcStart($name, $value) {
    $key = "HKLM:\SYSTEM\CurrentControlSet\Services\$name"
    if (-not (Test-Path $key)) { Warn "Servicio '$name' no existe en este equipo (se saltea)."; return $true }
    try {
        Set-ItemProperty -Path $key -Name 'Start' -Value $value -Type DWord -ErrorAction Stop
        return $true
    } catch {
        Warn "No se pudo cambiar '$name' (protegido por el sistema): $($_.Exception.Message)"
        return $false
    }
}

if ($Revert) {
    Write-Host "`n=== REACTIVANDO Windows Update ===" -ForegroundColor Cyan

    Write-Host "`n1. Quitando politica NoAutoUpdate..."
    if (Test-Path $auPath) {
        Remove-ItemProperty -Path $auPath -Name 'NoAutoUpdate' -ErrorAction SilentlyContinue
        Remove-ItemProperty -Path $auPath -Name 'AUOptions'    -ErrorAction SilentlyContinue
        Ok "Politica removida."
    } else { Info "No habia politica que quitar." }

    Write-Host "`n2. Reactivando servicios..."
    Set-SvcStart 'wuauserv'     3 | Out-Null   # Manual (trigger-start)
    Set-SvcStart 'WaaSMedicSvc' 3 | Out-Null   # Manual
    Set-SvcStart 'UsoSvc'       2 | Out-Null   # Automatic
    Set-SvcStart 'DoSvc'        3 | Out-Null   # Manual
    try { Set-Service -Name 'wuauserv' -StartupType Manual -ErrorAction Stop; Ok "wuauserv -> Manual" } catch { Warn $_.Exception.Message }

    Write-Host "`nListo. Reinicia el equipo o corre 'Buscar actualizaciones' para que tome efecto." -ForegroundColor White
    exit 0
}

Write-Host "`n=== DESHABILITANDO Windows Update (server manual) ===" -ForegroundColor Cyan

Write-Host "`n1. Politica GPO: Configure Automatic Updates = Disabled (NoAutoUpdate=1)"
if (-not (Test-Path $auPath)) { New-Item -Path $auPath -Force | Out-Null }
Set-ItemProperty -Path $auPath -Name 'NoAutoUpdate' -Value 1 -Type DWord
Set-ItemProperty -Path $auPath -Name 'AUOptions'    -Value 1 -Type DWord
Ok "Politica aplicada."

Write-Host "`n2. Servicio wuauserv (Windows Update) -> detener + deshabilitar"
try { Stop-Service -Name 'wuauserv' -Force -ErrorAction Stop; Ok "wuauserv detenido." } catch { Warn "No se pudo detener wuauserv: $($_.Exception.Message)" }
if (Set-SvcStart 'wuauserv' 4) { Ok "wuauserv -> Disabled (Start=4)." }

Write-Host "`n3. Servicio WaaSMedicSvc (Update Medic, el que revive wuauserv) -> deshabilitar"
if (Set-SvcStart 'WaaSMedicSvc' 4) { Ok "WaaSMedicSvc -> Disabled." }

Write-Host "`n4. Servicio UsoSvc (Update Orchestrator) -> deshabilitar"
if (Set-SvcStart 'UsoSvc' 4) { Ok "UsoSvc -> Disabled." }

Write-Host "`n5. Delivery Optimization (DoSvc) -> Manual"
Set-SvcStart 'DoSvc' 3 | Out-Null

# ---- Verificacion ----
Write-Host "`n=== VERIFICACION ===" -ForegroundColor Cyan
foreach ($s in 'wuauserv','WaaSMedicSvc','UsoSvc') {
    $svc = Get-Service -Name $s -ErrorAction SilentlyContinue
    $start = (Get-ItemProperty "HKLM:\SYSTEM\CurrentControlSet\Services\$s" -Name Start -ErrorAction SilentlyContinue).Start
    $map = @{4='Disabled';3='Manual';2='Automatic'}
    if ($svc) { Info ("{0,-14} Status={1,-8} Start={2} ({3})" -f $s, $svc.Status, $start, $map[[int]$start]) }
}
$nau = (Get-ItemProperty $auPath -Name NoAutoUpdate -ErrorAction SilentlyContinue).NoAutoUpdate
Info "NoAutoUpdate = $nau  (1 = automatico deshabilitado)"

Write-Host "`nRecomendado: reiniciar el equipo para asegurar que ningun servicio quede vivo." -ForegroundColor White
Write-Host "Si mas adelante algun servicio aparece 'Access denied', avisar: se puede forzar" -ForegroundColor DarkGray
Write-Host "tomando ownership de la clave, pero es mas invasivo y se hace aparte." -ForegroundColor DarkGray
Write-Host "`nPara actualizar a mano en el futuro:  -Revert  ->  actualizar  ->  correr de nuevo sin flag." -ForegroundColor White
