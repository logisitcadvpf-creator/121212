<#
.SYNOPSIS
    Diagnostico READ-ONLY del entorno de produccion de parking-rottec.

.DESCRIPTION
    NO reinicia servicios, NO cambia configuracion, NO escribe nada.
    Solo consulta y reporta el estado de:
      1. Memurai (Redis)  - servicio, edicion/version, uptime vs limite de 10 dias
      2. Tareas programadas - reinicio semanal de Memurai (domingos 04:00) + autostart
      3. Consumidores de Redis - los 5 procesos del parking y sus conexiones vivas
      4. PostgreSQL - max_connections vs uso, dimensionado para 16 hilos Waitress

    Correr en la MAQUINA DE PRODUCCION, preferentemente como Administrador
    (para ver todas las tareas y procesos). Pegar toda la salida de vuelta.

    Texto en ASCII puro a proposito: evita problemas de encoding en Windows
    PowerShell 5.1 (que lee .ps1 como ANSI si no hay BOM).

.NOTES
    Uso:  powershell -NoProfile -ExecutionPolicy Bypass -File .\deploy\diagnose_prod.ps1
#>

[CmdletBinding()]
param([string]$Root)

$ErrorActionPreference = 'Continue'   # que un fallo no aborte el resto del diagnostico

if (-not $Root) { $Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path) }

function Section($n, $t) { Write-Host "`n============================================================" -ForegroundColor Cyan; Write-Host " $n. $t" -ForegroundColor Cyan; Write-Host "============================================================" -ForegroundColor Cyan }
function Item($t)        { Write-Host "`n--- $t ---" -ForegroundColor Yellow }
function Ok($m)          { Write-Host "  [OK]    $m" -ForegroundColor Green }
function Warn($m)        { Write-Host "  [AVISO] $m" -ForegroundColor Yellow }
function Bad($m)         { Write-Host "  [FALTA] $m" -ForegroundColor Red }

Write-Host "Diagnostico parking-rottec  |  equipo: $env:COMPUTERNAME  |  root: $Root"

# Leer .env de prod (si existe) para password de Redis y datos de Postgres
$envMap = @{}
$envFile = Join-Path $Root '.env'
if (Test-Path $envFile) {
    Get-Content $envFile | ForEach-Object {
        if ($_ -match '^\s*([A-Z0-9_]+)\s*=\s*(.*)\s*$') { $envMap[$Matches[1]] = $Matches[2].Trim('"').Trim("'") }
    }
    Write-Host "(.env leido: $envFile)"
} else {
    Write-Host "(no se encontro .env en $Root - se usan defaults)"
}

$redisPass = $envMap['REDIS_PASSWORD']
$redisPort = if ($envMap['REDIS_PORT']) { $envMap['REDIS_PORT'] } else { '6379' }
$pgPort    = if ($envMap['DB_PORT'])    { $envMap['DB_PORT'] }    else { '5432' }
$pgName    = if ($envMap['DB_NAME'])    { $envMap['DB_NAME'] }    else { 'parking' }
$pgUser    = if ($envMap['DB_USER'])    { $envMap['DB_USER'] }    else { 'postgres' }
$pgPass    = $envMap['DB_PASSWORD']

# ============================================================
Section 1 'MEMURAI (Redis)'
# ============================================================
$svc = Get-Service -Name 'Memurai*' -ErrorAction SilentlyContinue | Select-Object -First 1
if ($svc) {
    Ok "Servicio '$($svc.Name)' - Status: $($svc.Status), StartType: $($svc.StartType)"
    if ($svc.StartType -ne 'Automatic') { Warn "StartType no es Automatic: no levanta solo tras reboot." }
} else {
    Bad "No se encontro el servicio Memurai."
}

Item 'Uptime del proceso (edicion Developer se frena a ~10 dias)'
$mp = Get-Process -Name 'memurai*' -ErrorAction SilentlyContinue | Select-Object -First 1
if ($mp) {
    # StartTime/Path pueden ser inaccesibles si el proceso corre como SYSTEM y el
    # script no esta elevado. En ese caso caemos a uptime_in_days de INFO (mas abajo).
    $start = $null
    try { $start = $mp.StartTime } catch { $start = $null }
    if ($start) {
        $days = [math]::Round(((Get-Date) - $start).TotalDays, 2)
        Write-Host "  PID $($mp.Id) arranco $start  -> hace $days dias"
        if ($days -ge 9) { Warn "Cerca del limite de 10 dias. El reinicio de domingo deberia resetearlo." }
    } else {
        Write-Host "  PID $($mp.Id) (StartTime inaccesible sin Admin; ver uptime_in_days de INFO abajo)"
    }
    try { if ($mp.Path) { Write-Host "  Ejecutable: $($mp.Path)" } } catch {}
} else {
    Warn "No se encontro el proceso memurai en ejecucion."
}

Item 'PING + edicion/version (via memurai-cli)'
$cli = @(
    "$env:ProgramFiles\Memurai\memurai-cli.exe",
    "${env:ProgramFiles(x86)}\Memurai\memurai-cli.exe"
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $cli) { $cli = (Get-Command memurai-cli.exe -ErrorAction SilentlyContinue).Source }
if ($cli) {
    $authArgs = @('-p', $redisPort)
    if ($redisPass) { $authArgs += @('-a', $redisPass); Write-Host "  (usando REDIS_PASSWORD del .env)" }
    Write-Host "  PING: " -NoNewline; & $cli @authArgs ping 2>&1 | Write-Host
    Write-Host "  --- INFO server / clients ---"
    & $cli @authArgs INFO server  2>&1 | Select-String 'redis_version|memurai_edition|uptime_in_days|executable' | ForEach-Object { Write-Host "  $_" }
    & $cli @authArgs INFO clients 2>&1 | Select-String 'connected_clients'                                       | ForEach-Object { Write-Host "  $_" }
    Write-Host "  requirepass configurado?: " -NoNewline
    $rp = & $cli @authArgs CONFIG GET requirepass 2>&1 | Select-Object -Last 1
    if ($rp -and "$rp" -ne '') { Write-Host 'SI' } else { Write-Host 'NO (sin password)' }
} else {
    Warn "No se encontro memurai-cli.exe; salteando PING/INFO."
}

# ============================================================
Section 2 'TAREAS PROGRAMADAS'
# ============================================================
foreach ($tn in @('Parking Memurai Restart', 'Parking Autostart')) {
    Item $tn
    $t = Get-ScheduledTask -TaskName $tn -ErrorAction SilentlyContinue
    if (-not $t) {
        Bad "NO EXISTE la tarea '$tn'. (registrar con deploy\register_tasks.ps1 como Admin)"
        continue
    }
    Ok "Existe - State: $($t.State)"
    $t.Triggers | ForEach-Object {
        Write-Host "  Trigger: $($_.CimClass.CimClassName)  DaysOfWeek=$($_.DaysOfWeek)  StartBoundary=$($_.StartBoundary)"
    }
    $info = Get-ScheduledTaskInfo -TaskName $tn -ErrorAction SilentlyContinue
    if ($info) { Write-Host "  LastRun: $($info.LastRunTime)  LastResult: 0x$('{0:X}' -f $info.LastTaskResult)  NextRun: $($info.NextRunTime)" }
    if ($tn -eq 'Parking Memurai Restart') {
        $trig = $t.Triggers | Select-Object -First 1
        if ("$($trig.DaysOfWeek)" -notmatch 'Sunday|^1$' -and "$($trig.StartBoundary)" -notmatch 'T04:') { Warn "Revisa que el trigger sea domingo 04:00." }
    }
}

Item 'Log del reinicio de Memurai (C:\parking_logs\memurai_restart.log)'
$rlog = 'C:\parking_logs\memurai_restart.log'
if (Test-Path $rlog) {
    Get-Content $rlog -Tail 8 | ForEach-Object { Write-Host "  $_" }
} else {
    Warn "No existe $rlog (todavia no corrio el reinicio, o nunca se registro la tarea)."
}

# ============================================================
Section 3 'CONSUMIDORES DE REDIS (los 5 servicios del parking)'
# ============================================================
Item 'Procesos Python del parking en ejecucion'
$py = Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -ErrorAction SilentlyContinue
$expected = @(
    @{ label='1. Django/Waitress (:8000, 16 threads)'; pat='waitress' },
    @{ label='2. Pedestal Frecuentes';                 pat='pedestal_frecuentes' },
    @{ label='3. Auto Exit Barrier';                   pat='auto_exit_barrier' },
    @{ label='4. Celery Worker';                       pat='worker' },
    @{ label='5. Celery Beat';                         pat='beat' }
)
foreach ($e in $expected) {
    $hit = $py | Where-Object { $_.CommandLine -match $e.pat }
    if ($hit) {
        Ok "$($e.label)  -> PID(s): $(($hit.ProcessId) -join ', ')"
    } else {
        Bad "$($e.label)  -> NO se encontro corriendo."
    }
}

Item "Conexiones vivas contra Redis (puerto $redisPort)"
$conns = Get-NetTCPConnection -State Established -RemotePort $redisPort -ErrorAction SilentlyContinue
if (-not $conns) { $conns = Get-NetTCPConnection -State Established -LocalPort $redisPort -ErrorAction SilentlyContinue }
if ($conns) {
    Ok "$($conns.Count) conexiones establecidas a Redis (prueba de que los consumidores estan escuchando)."
} else {
    Warn "0 conexiones establecidas al puerto $redisPort (consumidores caidos?)."
}

Item 'Puerto 8000 (Waitress) escuchando?'
if (Get-NetTCPConnection -State Listen -LocalPort 8000 -ErrorAction SilentlyContinue) {
    Ok "Puerto 8000 en LISTEN."
} else {
    Bad "Puerto 8000 NO esta escuchando."
}

# ============================================================
Section 4 'POSTGRESQL (dimensionado de conexiones / hilos)'
# ============================================================
$pg = Get-Service -Name 'postgresql*' -ErrorAction SilentlyContinue | Select-Object -First 1
if ($pg) {
    Ok "Servicio '$($pg.Name)' - Status: $($pg.Status), StartType: $($pg.StartType)"
} else {
    Bad "No se encontro servicio postgresql*."
}

Item 'max_connections + uso actual (via psql)'
$psql = Get-ChildItem 'C:\Program Files\PostgreSQL\*\bin\psql.exe' -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -First 1
if (-not $psql) { $psql = (Get-Command psql.exe -ErrorAction SilentlyContinue) }
if ($psql) {
    if ($pgPass) { $env:PGPASSWORD = $pgPass }
    $psqlExe = if ($psql.FullName) { $psql.FullName } else { $psql.Source }
    $q = "SELECT current_setting('max_connections') AS max_conn, (SELECT count(*) FROM pg_stat_activity) AS en_uso, (SELECT count(*) FROM pg_stat_activity WHERE datname='$pgName') AS en_parking;"
    Write-Host "  Ejecutando psql contra $pgName@localhost:$pgPort ..."
    & $psqlExe -U $pgUser -h localhost -p $pgPort -d $pgName -c $q 2>&1 | ForEach-Object { Write-Host "  $_" }
    Remove-Item Env:\PGPASSWORD -ErrorAction SilentlyContinue
} else {
    Warn "No se encontro psql.exe. Fallback: leyendo postgresql.conf"
    $conf = Get-ChildItem 'C:\Program Files\PostgreSQL\*\data\postgresql.conf' -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($conf) {
        Get-Content $conf.FullName | Select-String 'max_connections' | ForEach-Object { Write-Host "  $_" }
    } else {
        Bad "Tampoco se encontro postgresql.conf."
    }
}

Write-Host "`n--- Referencia de dimensionado esperado ---" -ForegroundColor DarkGray
Write-Host "  Waitress: 16 hilos (cada uno puede tomar 1 conexion, CONN_MAX_AGE=60s)" -ForegroundColor DarkGray
Write-Host "  + Celery worker + Celery beat + pedestal + barrier + admin" -ForegroundColor DarkGray
Write-Host "  -> configure_services.ps1 setea max_connections=200 por defecto." -ForegroundColor DarkGray
Write-Host "  Si 'en_uso' se acerca a 'max_conn', ahi estuvo el problema de hilos." -ForegroundColor DarkGray

Write-Host "`n============================================================" -ForegroundColor Cyan
Write-Host " FIN DEL DIAGNOSTICO - pega toda esta salida de vuelta." -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
