#Requires -Version 5
<#
.SYNOPSIS
    Configura los servicios base (Memurai + PostgreSQL) y deja el .env con las
    credenciales de infraestructura ya seteadas. Se corre DESPUÉS de instalar los
    paquetes y ANTES de install.ps1 (que crea la base y migra).

.DESCRIPTION
    Idempotente. Hace:
      1. Memurai: 'requirepass CAMBIAR_CLAVE' en memurai.conf + reinicia el servicio.
      2. PostgreSQL: 'max_connections' dimensionado para los 16 hilos de Waitress
         + Celery + daemons, fija el password del superusuario 'postgres', y
         reinicia el servicio.
      3. .env: crea desde el ejemplo si falta y setea DB_PASSWORD / REDIS_PASSWORD
         (= CAMBIAR_CLAVE) y un SECRET_KEY aleatorio si todavía es el placeholder.

    Las credenciales de NEGOCIO (AFIP, Mercado Pago) NO se tocan: van por el panel.

.PARAMETER Root
    Raíz del proyecto (donde está manage.py / .env). Default: padre de /deploy.

.PARAMETER RedisPassword
    requirepass de Memurai. Default: CAMBIAR_CLAVE.

.PARAMETER DbPassword
    Password del superusuario 'postgres'. Default: CAMBIAR_CLAVE.

.PARAMETER PgVersion
    Versión mayor de PostgreSQL instalada (para ubicar la carpeta). Default: 18.

.PARAMETER PgMaxConnections
    max_connections de PostgreSQL. Default: 200 (16 hilos Waitress con CONN_MAX_AGE
    + Celery worker/beat + auto_exit_barrier + pedestal + listen_hardware + holgura).
#>

[CmdletBinding()]
param(
    [string]$Root = (Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)),
    [string]$RedisPassword = 'CAMBIAR_CLAVE',
    [string]$DbPassword = 'CAMBIAR_CLAVE',
    [string]$PgVersion = '18',
    [int]$PgMaxConnections = 200
)

$ErrorActionPreference = 'Stop'

function Write-Head($t) { Write-Host "`n=== $t ===" -ForegroundColor Cyan }
function Write-Ok($t)   { Write-Host "  OK: $t" -ForegroundColor Green }
function Write-Warn2($t){ Write-Host "  AVISO: $t" -ForegroundColor Yellow }

# UTF-8 sin BOM (los parsers de .conf y python-decouple no toleran BOM)
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

function Set-ConfDirective {
    # Reemplaza (o agrega) una directiva 'clave valor' o 'clave = valor' en un
    # archivo de configuración estilo redis/postgres. $sep = ' ' o ' = '.
    param([string]$Path, [string]$Key, [string]$Value, [string]$Sep = ' ')
    $line = "$Key$Sep$Value"
    if (Test-Path $Path) {
        $text = [System.IO.File]::ReadAllText($Path)
    } else {
        $text = ''
    }
    # Coincide con la directiva esté comentada (#) o no, al principio de línea.
    $pattern = "(?m)^\s*#?\s*$([regex]::Escape($Key))\b.*$"
    if ([regex]::IsMatch($text, $pattern)) {
        $text = [regex]::Replace($text, $pattern, $line)
    } else {
        if ($text.Length -gt 0 -and -not $text.EndsWith("`n")) { $text += "`r`n" }
        $text += "$line`r`n"
    }
    [System.IO.File]::WriteAllText($Path, $text, $Utf8NoBom)
}

function Set-EnvVar {
    # Setea KEY=VALUE en el .env (reemplaza la línea o la agrega).
    param([string]$Path, [string]$Key, [string]$Value)
    $line = "$Key=$Value"
    $text = if (Test-Path $Path) { [System.IO.File]::ReadAllText($Path) } else { '' }
    $pattern = "(?m)^\s*$([regex]::Escape($Key))\s*=.*$"
    if ([regex]::IsMatch($text, $pattern)) {
        $text = [regex]::Replace($text, $pattern, $line)
    } else {
        if ($text.Length -gt 0 -and -not $text.EndsWith("`n")) { $text += "`r`n" }
        $text += "$line`r`n"
    }
    [System.IO.File]::WriteAllText($Path, $text, $Utf8NoBom)
}

function Restart-NamedService {
    param([string]$Pattern, [string]$Friendly)
    $svc = Get-Service -Name $Pattern -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $svc) { Write-Warn2 "No se encontró el servicio $Friendly ($Pattern); reinícialo a mano."; return $false }
    try {
        Restart-Service -Name $svc.Name -Force -ErrorAction Stop
        Write-Ok "$Friendly reiniciado ($($svc.Name))"
        return $true
    } catch {
        Write-Warn2 "No se pudo reiniciar $Friendly ($($svc.Name)): $($_.Exception.Message)"
        return $false
    }
}

# ----------------------------------------------------------------
# 1) Memurai (Redis)
# ----------------------------------------------------------------
Write-Head "Memurai (Redis)"
$memuraiConf = $null
foreach ($p in @(
    'C:\Program Files\Memurai\memurai.conf',
    'C:\ProgramData\Memurai\memurai.conf'
)) { if (Test-Path $p) { $memuraiConf = $p; break } }

if ($memuraiConf) {
    Set-ConfDirective -Path $memuraiConf -Key 'requirepass' -Value $RedisPassword -Sep ' '
    Write-Ok "requirepass configurado en $memuraiConf"
    Restart-NamedService -Pattern 'Memurai*' -Friendly 'Memurai' | Out-Null
} else {
    Write-Warn2 "No se encontró memurai.conf; configurá 'requirepass $RedisPassword' a mano y reiniciá Memurai."
}

# ----------------------------------------------------------------
# 2) PostgreSQL
# ----------------------------------------------------------------
Write-Head "PostgreSQL $PgVersion"
$pgConf = $null
foreach ($p in @(
    "C:\Program Files\PostgreSQL\$PgVersion\data\postgresql.conf",
    "C:\Program Files\PostgreSQL\$PgVersion\postgresql.conf"
)) { if (Test-Path $p) { $pgConf = $p; break } }
if (-not $pgConf) {
    $cand = Get-ChildItem 'C:\Program Files\PostgreSQL\*\data\postgresql.conf' -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($cand) { $pgConf = $cand.FullName }
}

if ($pgConf) {
    Set-ConfDirective -Path $pgConf -Key 'max_connections' -Value $PgMaxConnections -Sep ' = '
    Write-Ok "max_connections = $PgMaxConnections en $pgConf (16 hilos Waitress + Celery + daemons)"
} else {
    Write-Warn2 "No se encontró postgresql.conf para la versión $PgVersion; ajustá max_connections a mano."
}

# Password del superusuario 'postgres' (best-effort: si ya es CAMBIAR_CLAVE, es no-op).
$psql = Get-Command psql -ErrorAction SilentlyContinue
if ($psql) {
    $env:PGPASSWORD = $DbPassword
    & psql -h 127.0.0.1 -U postgres -tAc "ALTER USER postgres WITH PASSWORD '$DbPassword';" 2>$null | Out-Null
    if ($LASTEXITCODE -eq 0) {
        Write-Ok "Password de 'postgres' fijado en $DbPassword"
    } else {
        Write-Warn2 "No pude fijar el password de 'postgres' con la clave '$DbPassword' (puede tener otra actual). Si hace falta, cambialo a mano."
    }
    Remove-Item Env:\PGPASSWORD -ErrorAction SilentlyContinue
} else {
    Write-Warn2 "psql no está en el PATH; no pude verificar/fijar el password de 'postgres'."
}

# Reiniciar Postgres para aplicar max_connections (requiere reinicio, no reload).
Restart-NamedService -Pattern 'postgresql*' -Friendly 'PostgreSQL' | Out-Null

# ----------------------------------------------------------------
# 3) .env (credenciales de infraestructura)
# ----------------------------------------------------------------
Write-Head ".env (credenciales de infraestructura)"
$envPath = Join-Path $Root '.env'
if (-not (Test-Path $envPath)) {
    $example = Join-Path $Root '.env.production.example'
    if (Test-Path $example) {
        Copy-Item $example $envPath
        Write-Ok ".env creado desde .env.production.example"
    } else {
        Write-Warn2 "No hay .env ni .env.production.example; no pude setear credenciales."
    }
}

if (Test-Path $envPath) {
    Set-EnvVar -Path $envPath -Key 'DB_PASSWORD'    -Value $DbPassword
    Set-EnvVar -Path $envPath -Key 'REDIS_PASSWORD' -Value $RedisPassword
    Write-Ok "DB_PASSWORD y REDIS_PASSWORD seteados (CAMBIAR_CLAVE)"

    # SECRET_KEY: generar uno real solo si sigue siendo el placeholder del ejemplo.
    $envText = [System.IO.File]::ReadAllText($envPath)
    $skMatch = [regex]::Match($envText, '(?m)^\s*SECRET_KEY\s*=\s*(.*)$')
    $skValue = if ($skMatch.Success) { $skMatch.Groups[1].Value.Trim() } else { '' }
    if ($skValue -eq '' -or $skValue -match 'CAMBIAR') {
        $alphabet = 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789!@#%^&*(-_=+)'.ToCharArray()
        $secret = -join (1..50 | ForEach-Object { $alphabet[(Get-Random -Maximum $alphabet.Length)] })
        Set-EnvVar -Path $envPath -Key 'SECRET_KEY' -Value $secret
        Write-Ok "SECRET_KEY aleatorio generado"
    }

    Write-Warn2 "Revisá a mano en .env: BASE_URL (IP real del server) y, si aplica, MP_*/AFIP_*."
}

Write-Host "`n  Configuración de servicios completada." -ForegroundColor Green
