#Requires -Version 5
<#
.SYNOPSIS
    Bootstrap de máquina nueva para parking-rottec: instala los prerrequisitos y
    deja todo configurado y desplegado.

.DESCRIPTION
    Se corre DESDE el repo ya clonado (git es prerrequisito previo: hace falta para
    traer este mismo repo). Pensado para una Windows recién formateada. Hace:
      1. Instala Chocolatey (gestor de paquetes) si falta.
      2. Instala VERSIONES FIJAS: PostgreSQL 18, Python 3.12, Node LTS 22 (trae
         npm) y Memurai (Redis). Las versiones NO se eligen: están en el bloque
         $Pin. Subir de mayor = nueva versión 2.x del proyecto.
      3. Configura servicios (Memurai requirepass + Postgres max_connections +
         password 'postgres' + .env con credenciales) vía configure_services.ps1.
      4. Ejecuta deploy\install.ps1 (DB + Django + npm + tareas programadas).

    Idempotente: Chocolatey saltea lo ya instalado. Se puede re-ejecutar.
    Requiere PowerShell COMO ADMINISTRADOR y conexión a internet.

.PARAMETER DbPassword
    Password del superusuario 'postgres'. Default: CAMBIAR_CLAVE.

.PARAMETER RedisPassword
    requirepass de Memurai. Default: CAMBIAR_CLAVE.

.PARAMETER SkipDeploy
    Solo instala prerrequisitos y configura servicios; no corre install.ps1.

.EXAMPLE
    .\deploy\bootstrap.ps1
.EXAMPLE
    .\deploy\bootstrap.ps1 -DbPassword "otra" -RedisPassword "otra"
#>

[CmdletBinding()]
param(
    [string]$DbPassword = 'CAMBIAR_CLAVE',
    [string]$RedisPassword = 'CAMBIAR_CLAVE',
    [switch]$SkipDeploy
)

$ErrorActionPreference = 'Stop'

# ----------------------------------------------------------------
# Versiones FIJAS de la pila (no se eligen en runtime).
# Este es el set estable y validado para parking-rottec 2.0.0.
# Se pinea la LÍNEA MAYOR (lo que importa para compatibilidad):
#   - Django 5.1.5 ya está clavado en requirements.txt -> Python 3.12.
#   - PostgreSQL 18 (paquete versionado de choco).
#   - Node LTS 22 (línea LTS actual).
# Choco resuelve el último PARCHE de cada línea (trae fixes de seguridad).
# Para subir a PG 20 / Django 6 / Python 3.13 se crea una versión 2.x y se
# edita SOLO este bloque.
# ----------------------------------------------------------------
$Pin = @{
    PythonPackage   = 'python312'        # línea Python 3.12 (Django 5.1 soportado)
    PostgresPackage = 'postgresql18'     # línea PostgreSQL 18
    NodeLtsVersion  = '22.13.1'          # línea Node LTS 22 ("Jod")
}

function Write-Head($t) { Write-Host "`n=== $t ===" -ForegroundColor Cyan }
function Write-Ok($t)   { Write-Host "  OK: $t" -ForegroundColor Green }
function Write-Warn2($t){ Write-Host "  AVISO: $t" -ForegroundColor Yellow }
function Fail($t)       { Write-Host "  ERROR: $t" -ForegroundColor Red; exit 1 }

function Test-Admin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    return ([Security.Principal.WindowsPrincipal]$id).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Refresh-Path {
    # Recarga PATH en la sesión actual tras instalar paquetes
    $env:Path = [System.Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' +
                [System.Environment]::GetEnvironmentVariable('Path', 'User')
}

function Has-Cmd($name) { return [bool](Get-Command $name -ErrorAction SilentlyContinue) }

Write-Host "==================================================" -ForegroundColor White
Write-Host "  Bootstrap parking-rottec (máquina nueva)" -ForegroundColor White
Write-Host "==================================================" -ForegroundColor White

if (-not (Test-Admin)) {
    Fail "Abrí PowerShell COMO ADMINISTRADOR y volvé a ejecutar."
}

# El repo ya tiene que estar clonado (git fue el prerrequisito para traerlo).
$ProjectDir = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
if (-not (Test-Path (Join-Path $ProjectDir 'manage.py'))) {
    Fail "No se encontró manage.py en $ProjectDir. Cloná el repo y corré el bootstrap desde adentro: .\deploy\bootstrap.ps1"
}
Write-Ok "Repo detectado: $ProjectDir"

# ----------------------------------------------------------------
# 0) ExecutionPolicy a nivel máquina
# ----------------------------------------------------------------
# Una máquina recién formateada suele venir en 'Restricted', que bloquea TODOS
# los .ps1 — incluido el shim npm.ps1 de Node (npm no arranca).
# El -Scope Process no alcanza: no persiste ni cubre los logins/servicios futuros.
# RemoteSigned permite los scripts locales (repo, npm) y exige firma solo a
# los bajados de internet. Idempotente.
Write-Head "0) ExecutionPolicy"
$curPolicy = Get-ExecutionPolicy -Scope LocalMachine
if ($curPolicy -in @('Restricted','AllSigned','Undefined')) {
    Set-ExecutionPolicy -Scope LocalMachine -ExecutionPolicy RemoteSigned -Force
    Write-Ok "ExecutionPolicy (LocalMachine) -> RemoteSigned (era $curPolicy)"
} else {
    Write-Ok "ExecutionPolicy (LocalMachine) ya es $curPolicy"
}

# ----------------------------------------------------------------
# 1) Chocolatey
# ----------------------------------------------------------------
Write-Head "1) Chocolatey"
if (-not (Has-Cmd 'choco')) {
    Set-ExecutionPolicy Bypass -Scope Process -Force
    [System.Net.ServicePointManager]::SecurityProtocol = [System.Net.ServicePointManager]::SecurityProtocol -bor 3072
    Invoke-Expression ((New-Object System.Net.WebClient).DownloadString('https://community.chocolatey.org/install.ps1'))
    Refresh-Path
    Write-Ok "Chocolatey instalado"
} else {
    Write-Ok "Chocolatey ya estaba instalado"
}

# ----------------------------------------------------------------
# 2) Prerrequisitos vía Chocolatey (versiones fijas, ver $Pin)
# ----------------------------------------------------------------
Write-Head "2) Instalando prerrequisitos (PostgreSQL, Python, Node, Memurai)"

# Python — línea fija 3.12 (Django 5.1.5)
choco install $Pin.PythonPackage -y --no-progress
# Node.js LTS — línea fija 22 (incluye npm)
choco install nodejs-lts -y --no-progress --version=$($Pin.NodeLtsVersion)
# PostgreSQL — línea fija 18 (setea el password del superusuario 'postgres')
choco install $Pin.PostgresPackage -y --no-progress --params "/Password:$DbPassword"
# Memurai (Redis para Windows) — edición Developer (última estable)
choco install memurai-developer -y --no-progress

Refresh-Path
Write-Ok "Paquetes instalados (los que ya estaban se saltearon)"

# Verificación rápida
foreach ($c in 'python','node','npm','psql') {
    if (Has-Cmd $c) { Write-Ok "$c disponible" } else { Write-Warn2 "$c NO quedó en el PATH (puede necesitar reabrir la consola)" }
}

# ----------------------------------------------------------------
# 3) Configurar servicios (Memurai + Postgres + .env)
# ----------------------------------------------------------------
Write-Head "3) Configurando servicios (Memurai / PostgreSQL / .env)"
$configScript = Join-Path $ProjectDir 'deploy\configure_services.ps1'
if (Test-Path $configScript) {
    & $configScript -Root $ProjectDir -DbPassword $DbPassword -RedisPassword $RedisPassword -PgVersion '18'
} else {
    Write-Warn2 "No se encontró $configScript; configurá Memurai/Postgres/.env a mano."
}

# ----------------------------------------------------------------
# 4) Deploy
# ----------------------------------------------------------------
$installScript = Join-Path $ProjectDir 'deploy\install.ps1'
if (-not (Test-Path $installScript)) { Fail "No se encontró $installScript" }

if ($SkipDeploy) {
    Write-Head "4) Deploy (omitido por -SkipDeploy)"
    Write-Host "  Prerrequisitos y servicios listos. Para desplegar: cd $ProjectDir; .\deploy\install.ps1" -ForegroundColor White
} else {
    Write-Head "4) Desplegando la app (install.ps1)"
    Set-Location $ProjectDir
    & $installScript
}

Write-Host "`n==================================================" -ForegroundColor Green
Write-Host "  Bootstrap completado" -ForegroundColor Green
Write-Host "==================================================" -ForegroundColor Green
Write-Host @"

Quedó configurado automáticamente:
  - Memurai con requirepass y Postgres con password (= $RedisPassword) + max_connections.
  - .env con DB_PASSWORD / REDIS_PASSWORD y un SECRET_KEY aleatorio.
  - Tareas: reinicio de Memurai (domingos 04:00) y autostart de parking.ps1.

Falta SOLO lo de cada negocio:
  - En .env: BASE_URL (IP real del server) y, si aplica, MP_*/AFIP_*.
  - Desde el panel: /settings/setup (datos, tarifas, ticket, AFIP).
  - Si algún comando 'no se reconoce', cerrá y reabrí la consola (PATH).
"@ -ForegroundColor White
