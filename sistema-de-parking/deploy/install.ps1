#Requires -Version 5
<#
.SYNOPSIS
    Instalador / puesta en marcha de parking-rottec en un servidor Windows nuevo.

.DESCRIPTION
    Instala y configura el sistema (ver deploy/README.md):
      1. Crea/configura la base de datos PostgreSQL (NO destructivo: create-if-not-exists).
      2. Configura Django: venv + dependencias (pip), migraciones, permisos, collectstatic.
      3. Instala dependencias del front (npm install) y compila assets (npm run build).
      4. Registra las tareas programadas (reinicio semanal de Memurai + autostart de parking.ps1).

    Idempotente en lo posible: se puede re-ejecutar. NO borra la base de datos.
    Requiere ejecutarse en una consola PowerShell ABIERTA COMO ADMINISTRADOR.

.NOTES
    Los valores de la base se leen del archivo .env (DB_NAME/USER/PASSWORD/HOST/PORT).
    Si no existe .env, se crea desde .env.production.example y el script se detiene
    para que edites las credenciales antes de continuar.
#>

[CmdletBinding()]
param(
    [switch]$SkipDb,          # No tocar la base de datos
    [switch]$SkipFrontend,    # No correr npm install/build
    [switch]$SkipTasks,       # No registrar tareas programadas
    [switch]$SkipSeed         # No preguntar por seed de datos iniciales
)

$ErrorActionPreference = 'Stop'

# Raíz del proyecto = carpeta padre de /deploy
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $root

function Write-Step($n, $text) { Write-Host "`n[$n] $text" -ForegroundColor Cyan }
function Write-Ok($text)       { Write-Host "  OK: $text" -ForegroundColor Green }
function Write-Warn2($text)    { Write-Host "  AVISO: $text" -ForegroundColor Yellow }
function Fail($text)           { Write-Host "  ERROR: $text" -ForegroundColor Red; exit 1 }

function Test-Admin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    return ([Security.Principal.WindowsPrincipal]$id).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Test-Cmd($name) {
    return [bool](Get-Command $name -ErrorAction SilentlyContinue)
}

function Get-PyMinor($exe) {
    # Devuelve el "minor" (10, 11, 12...) de un python.exe; $null si falla o no es Python 3.
    # ErrorActionPreference local para que un stderr nativo no corte el script (-Stop global).
    $ErrorActionPreference = 'SilentlyContinue'
    try {
        $v = & $exe -c "import sys;print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($LASTEXITCODE -ne 0 -or -not $v) { return $null }
        $p = ([string]$v).Trim().Split('.')
        if ([int]$p[0] -ne 3) { return $null }
        return [int]$p[1]
    } catch { return $null }
}

function Find-CompatiblePython {
    # Devuelve la ruta a un python.exe con versión >= 3.10, o $null.
    # ErrorActionPreference local: probar versiones de 'py' que no existen escribe en stderr
    # y con -Stop global eso abortaría el instalador.
    $ErrorActionPreference = 'SilentlyContinue'
    $candidates = New-Object System.Collections.Generic.List[string]
    if (Test-Cmd 'py') {
        foreach ($ver in '3.12','3.11','3.13','3.10') {
            try {
                $p = & py "-$ver" -c "import sys;print(sys.executable)" 2>$null
                if ($LASTEXITCODE -eq 0 -and $p) { $candidates.Add(([string]$p).Trim()) }
            } catch { }
        }
    }
    if (Test-Cmd 'python') {
        try {
            $p = & python -c "import sys;print(sys.executable)" 2>$null
            if ($p) { $candidates.Add(([string]$p).Trim()) }
        } catch { }
    }
    foreach ($d in 'Python313','Python312','Python311','Python310') {
        $candidates.Add("C:\Program Files\$d\python.exe")
    }
    foreach ($c in $candidates) {
        if (-not $c -or -not (Test-Path $c)) { continue }
        $m = Get-PyMinor $c
        if ($m -ne $null -and $m -ge 10) { return $c }
    }
    return $null
}

function Update-ProcessPath {
    # Refresca el PATH del proceso actual desde el registro (Machine + User),
    # para "ver" un Python recién instalado sin reabrir la consola.
    $machine = [System.Environment]::GetEnvironmentVariable('Path', 'Machine')
    $user    = [System.Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = (@($machine, $user) | Where-Object { $_ }) -join ';'
}

function Install-Python312 {
    # Instala Python 3.12 (winget con fallback a descarga directa de python.org).
    if (Test-Cmd 'winget') {
        Write-Host "  Instalando Python 3.12 con winget..." -ForegroundColor Yellow
        & winget install -e --id Python.Python.3.12 --scope machine `
            --accept-source-agreements --accept-package-agreements
        if ($LASTEXITCODE -eq 0) { Update-ProcessPath; return }
        Write-Warn2 "winget fallo (codigo $LASTEXITCODE); intento con descarga directa."
    } else {
        Write-Warn2 "winget no esta disponible; uso descarga directa."
    }

    $url       = "https://www.python.org/ftp/python/3.12.9/python-3.12.9-amd64.exe"
    $installer = Join-Path $env:TEMP "python-3.12.9-amd64.exe"
    Write-Host "  Descargando Python 3.12 desde python.org..." -ForegroundColor Yellow
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -Uri $url -OutFile $installer -UseBasicParsing
    } catch {
        Fail "No se pudo descargar el instalador de Python: $($_.Exception.Message)"
    }
    Write-Host "  Instalando Python 3.12 (silencioso, para todos los usuarios)..." -ForegroundColor Yellow
    $proc = Start-Process -FilePath $installer -Wait -PassThru -ArgumentList `
        '/quiet','InstallAllUsers=1','PrependPath=1','Include_launcher=1','Include_pip=1'
    Remove-Item $installer -ErrorAction SilentlyContinue
    if ($proc.ExitCode -ne 0) { Fail "El instalador de Python devolvio el codigo $($proc.ExitCode)." }
    Update-ProcessPath
}

function Find-PostgresBin {
    # Devuelve la carpeta bin de una instalación de PostgreSQL >= 13 (Django 5.1 lo exige), o $null.
    $base = 'C:\Program Files\PostgreSQL'
    if (-not (Test-Path $base)) { return $null }
    $dirs = Get-ChildItem $base -Directory -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match '^\d' } |
        Sort-Object { [double]($_.Name -split '\.')[0] } -Descending
    foreach ($d in $dirs) {
        $major = [int](($d.Name -split '\.')[0])
        $psql  = Join-Path $d.FullName 'bin\psql.exe'
        if ($major -ge 13 -and (Test-Path $psql)) { return (Split-Path $psql -Parent) }
    }
    return $null
}

function Stop-OldPostgres {
    # Detiene y deshabilita servicios viejos de PostgreSQL para liberar el puerto antes de instalar 16.
    # Solo se llama cuando NO hay PostgreSQL >= 13, así que cualquier servicio existente es obsoleto.
    $svcs = Get-Service -Name 'postgresql*' -ErrorAction SilentlyContinue
    foreach ($s in $svcs) {
        Write-Warn2 "Deteniendo y deshabilitando servicio viejo de PostgreSQL: $($s.Name)"
        try {
            Stop-Service $s.Name -Force -ErrorAction SilentlyContinue
            Set-Service  $s.Name -StartupType Disabled -ErrorAction SilentlyContinue
        } catch { }
    }
}

function Install-Postgres16($superPassword, $port) {
    # Instala PostgreSQL 16 en modo desatendido (instalador oficial de EnterpriseDB).
    # Usa $superPassword (DB_PASSWORD del .env) como clave del usuario 'postgres'.
    if ([string]::IsNullOrWhiteSpace($superPassword)) {
        Fail "DB_PASSWORD está vacío en .env. Definí una contraseña para 'postgres' antes de instalar PostgreSQL."
    }
    # Si una corrida anterior dejó una instalación parcial (carpeta sin psql válido), la limpiamos:
    # el instalador desatendido falla si el directorio de destino existe y no está vacío.
    $target = 'C:\Program Files\PostgreSQL\16'
    if ((Test-Path $target) -and -not (Test-Path (Join-Path $target 'bin\psql.exe'))) {
        Write-Warn2 "Limpio instalación parcial previa en $target"
        Remove-Item $target -Recurse -Force -ErrorAction SilentlyContinue
    }
    $ver       = '16.4-1'
    $url       = "https://get.enterprisedb.com/postgresql/postgresql-$ver-windows-x64.exe"
    $installer = Join-Path $env:TEMP "postgresql-$ver-windows-x64.exe"
    Write-Host "  Descargando PostgreSQL 16 desde EnterpriseDB..." -ForegroundColor Yellow
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -Uri $url -OutFile $installer -UseBasicParsing
    } catch {
        Fail "No se pudo descargar PostgreSQL 16: $($_.Exception.Message)"
    }
    Write-Host "  Instalando PostgreSQL 16 (silencioso, puerto $port)..." -ForegroundColor Yellow
    $trace = Join-Path $env:TEMP "pg16-install-trace.log"
    Remove-Item $trace -ErrorAction SilentlyContinue
    # Args mínimos + debugtrace para diagnóstico. Sin --enable-components (deja defaults);
    # un valor de componente inválido hace que bitrock salga con código 1 sin loguear.
    $args = @(
        '--mode','unattended',
        '--unattendedmodeui','none',
        '--superpassword', $superPassword,
        '--serverport', "$port",
        '--servicename', 'postgresql-16',
        '--debugtrace', $trace,
        '--debuglevel', '4'
    )
    $proc = Start-Process -FilePath $installer -Wait -PassThru -ArgumentList $args
    Remove-Item $installer -ErrorAction SilentlyContinue
    if ($proc.ExitCode -ne 0) {
        foreach ($lf in @($trace, (Join-Path $env:TEMP 'installbuilder_installer.log'))) {
            if (Test-Path $lf) {
                Write-Host "  ---- últimas líneas de $lf ----" -ForegroundColor DarkYellow
                Get-Content $lf -Tail 30 | ForEach-Object { Write-Host "   $_" -ForegroundColor DarkGray }
            }
        }
        Fail "El instalador de PostgreSQL 16 devolvió el código $($proc.ExitCode). Revisá el log de arriba."
    }
    Update-ProcessPath
}

function Get-DotEnv($path) {
    # Devuelve un hashtable con los pares KEY=VALUE del .env (ignora comentarios/vacíos)
    $map = @{}
    if (-not (Test-Path $path)) { return $map }
    foreach ($line in Get-Content $path) {
        $t = $line.Trim()
        if ($t -eq '' -or $t.StartsWith('#')) { continue }
        $i = $t.IndexOf('=')
        if ($i -lt 1) { continue }
        $k = $t.Substring(0, $i).Trim()
        $v = $t.Substring($i + 1).Trim().Trim('"').Trim("'")
        $map[$k] = $v
    }
    return $map
}

Write-Host "==================================================" -ForegroundColor White
Write-Host "  Instalador parking-rottec" -ForegroundColor White
Write-Host "  Raíz: $root" -ForegroundColor White
Write-Host "==================================================" -ForegroundColor White

if (-not (Test-Admin)) {
    Fail "Abrí PowerShell COMO ADMINISTRADOR y volvé a ejecutar (las tareas programadas y servicios lo requieren)."
}

# ----------------------------------------------------------------
# 0) .env
# ----------------------------------------------------------------
Write-Step "0/6" "Verificando .env"
$envPath = Join-Path $root ".env"
if (-not (Test-Path $envPath)) {
    $example = Join-Path $root ".env.production.example"
    if (Test-Path $example) {
        Copy-Item $example $envPath
        Write-Warn2 ".env no existía. Lo creé desde .env.production.example."
        Write-Host "  >> EDITÁ $envPath con las credenciales reales (DB, SECRET_KEY, Redis, AFIP, etc.) y re-ejecutá este script." -ForegroundColor Yellow
        exit 0
    } else {
        Fail "No hay .env ni .env.production.example."
    }
}
$envMap = Get-DotEnv $envPath
$DB_NAME     = if ($envMap.DB_NAME)     { $envMap.DB_NAME }     else { 'parking_prod' }
$DB_USER     = if ($envMap.DB_USER)     { $envMap.DB_USER }     else { 'postgres' }
$DB_PASSWORD = if ($envMap.DB_PASSWORD) { $envMap.DB_PASSWORD } else { '' }
$DB_HOST     = if ($envMap.DB_HOST)     { $envMap.DB_HOST }     else { 'localhost' }
$DB_PORT     = if ($envMap.DB_PORT)     { $envMap.DB_PORT }     else { '5432' }
Write-Ok ".env leído (DB=$DB_NAME @ ${DB_HOST}:$DB_PORT, user=$DB_USER)"

# ----------------------------------------------------------------
# 1) Prerrequisitos
# ----------------------------------------------------------------
Write-Step "1/6" "Verificando prerrequisitos"
$PythonExe = Find-CompatiblePython
if (-not $PythonExe) {
    Write-Warn2 "No se encontró Python >= 3.10 (este proyecto NO corre en 3.9). Instalando Python 3.12..."
    Install-Python312
    $PythonExe = Find-CompatiblePython
    if (-not $PythonExe) {
        Fail "Python 3.12 se instaló pero no se detecta en esta sesión. Cerrá y reabrí PowerShell (como admin) y re-ejecutá el instalador."
    }
}
Write-Ok ("python -> " + (& $PythonExe --version 2>&1) + "  [$PythonExe]")
if ($SkipDb) {
    $PsqlExe = $null
    Write-Ok "PostgreSQL: chequeo omitido (-SkipDb)"
} else {
    $PgBin = Find-PostgresBin
    if ($PgBin) {
        Write-Ok "PostgreSQL >= 13 detectado -> $PgBin"
    } else {
        Write-Warn2 "No hay PostgreSQL >= 13 (Django 5.1 lo requiere). Voy a instalar PostgreSQL 16."
        Stop-OldPostgres
        Install-Postgres16 $DB_PASSWORD $DB_PORT
        $PgBin = Find-PostgresBin
        if (-not $PgBin) { Fail "PostgreSQL 16 se instaló pero no se detecta en C:\Program Files\PostgreSQL\16\bin." }
        Write-Ok "PostgreSQL 16 instalado -> $PgBin"
    }
    $PsqlExe = Join-Path $PgBin 'psql.exe'
}
if (-not $SkipFrontend -and -not (Test-Cmd 'npm')) { Write-Warn2 "npm no está en el PATH; el paso de frontend se va a saltar." ; $SkipFrontend = $true }
$memurai = Get-Service -Name 'Memurai*' -ErrorAction SilentlyContinue
if ($memurai) { Write-Ok ("Servicio Memurai detectado: " + $memurai.Name) } else { Write-Warn2 "No se detectó el servicio Memurai (instalalo y configurá requirepass)." }

# ----------------------------------------------------------------
# 2) Python venv + dependencias
# ----------------------------------------------------------------
Write-Step "2/6" "Entorno virtual de Python + dependencias"
$venvPython = Join-Path $root ".venv\Scripts\python.exe"
# Si ya existe un venv pero quedó con Python < 3.10 (instalación previa fallida), lo recreamos.
if (Test-Path $venvPython) {
    $m = Get-PyMinor $venvPython
    if ($m -eq $null -or $m -lt 10) {
        Write-Warn2 "El .venv existente usa Python incompatible; lo recreo con $PythonExe"
        Remove-Item -Recurse -Force (Join-Path $root ".venv")
    }
}
if (-not (Test-Path $venvPython)) {
    & $PythonExe -m venv .venv
    if ($LASTEXITCODE -ne 0) { Fail "No se pudo crear el entorno virtual con $PythonExe" }
    Write-Ok "Entorno virtual .venv creado con $PythonExe"
} else {
    Write-Ok "Entorno virtual .venv ya existe (Python compatible)"
}
& $venvPython -m pip install --upgrade pip | Out-Null
& $venvPython -m pip install -r (Join-Path $root "requirements.txt")
if ($LASTEXITCODE -ne 0) { Fail "Falló pip install -r requirements.txt" }
Write-Ok "Dependencias de Python instaladas"

# ----------------------------------------------------------------
# 3) Base de datos (create-if-not-exists, NO destructivo)
# ----------------------------------------------------------------
if ($SkipDb) {
    Write-Step "3/6" "Base de datos (omitida por -SkipDb)"
} else {
    Write-Step "3/6" "Base de datos PostgreSQL"
    if (-not $PsqlExe) {
        Write-Warn2 "Sin psql: omito la creación de la base. Asumo que '$DB_NAME' ya existe; si no, creala a mano y re-ejecutá."
    } else {
        $psqlBin = Split-Path -Parent $PsqlExe
        $pgReady = Join-Path $psqlBin 'pg_isready.exe'
        # ErrorActionPreference local: psql/pg_isready escriben en stderr ante fallos normales
        # (p.ej. contraseña incorrecta) y con -Stop global eso abortaría con un error confuso.
        $prevEAP = $ErrorActionPreference
        $ErrorActionPreference = 'SilentlyContinue'
        try {
            if (Test-Path $pgReady) {
                & $pgReady -h $DB_HOST -p $DB_PORT 2>$null | Out-Null
                if ($LASTEXITCODE -ne 0) { Fail "PostgreSQL no responde en ${DB_HOST}:$DB_PORT (¿está corriendo el servicio?)." }
            }
            $env:PGPASSWORD = $DB_PASSWORD
            # ¿Existe la base?
            $exists = & $PsqlExe -h $DB_HOST -p $DB_PORT -U $DB_USER -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='$DB_NAME'" 2>&1
            if ($LASTEXITCODE -ne 0) {
                Fail ("No se pudo conectar a PostgreSQL como '$DB_USER'. Revisá DB_USER/DB_PASSWORD en .env. Detalle: " + (($exists | Out-String).Trim()))
            }
            if (($exists | Out-String).Trim() -eq '1') {
                Write-Ok "La base '$DB_NAME' ya existe (no se toca)"
            } else {
                $createOut = & $PsqlExe -h $DB_HOST -p $DB_PORT -U $DB_USER -d postgres -c "CREATE DATABASE `"$DB_NAME`";" 2>&1
                if ($LASTEXITCODE -ne 0) { Fail ("No se pudo crear la base '$DB_NAME'. Detalle: " + (($createOut | Out-String).Trim())) }
                Write-Ok "Base '$DB_NAME' creada"
            }
        } finally {
            Remove-Item Env:\PGPASSWORD -ErrorAction SilentlyContinue
            $ErrorActionPreference = $prevEAP
        }
    }

    # Migraciones + permisos
    & $venvPython manage.py migrate --noinput
    if ($LASTEXITCODE -ne 0) { Fail "Fallaron las migraciones" }
    Write-Ok "Migraciones aplicadas"

    & $venvPython manage.py setup_permissions_and_groups
    if ($LASTEXITCODE -ne 0) { Write-Warn2 "setup_permissions_and_groups devolvió error (revisá manualmente)" } else { Write-Ok "Grupos y permisos configurados" }

    if (-not $SkipSeed) {
        $seed = Read-Host "¿Cargar datos iniciales (seed)? Crea usuarios/datos de prueba (SI/NO) [NO]"
        if ($seed -ieq 'SI') {
            & $venvPython manage.py seed
            if ($LASTEXITCODE -ne 0) { Write-Warn2 "seed devolvió error" } else { Write-Ok "Seed ejecutado" }
        } else {
            Write-Ok "Seed omitido (creá el superusuario con: .venv\Scripts\python.exe manage.py createsuperuser)"
        }
    }
}

# ----------------------------------------------------------------
# 4) collectstatic
# ----------------------------------------------------------------
Write-Step "4/6" "Archivos estáticos (collectstatic)"
& $venvPython manage.py collectstatic --noinput
if ($LASTEXITCODE -ne 0) { Write-Warn2 "collectstatic devolvió error (puede ser por falta de build del front; seguí con el paso 5)" } else { Write-Ok "Estáticos recolectados" }

# ----------------------------------------------------------------
# 5) Frontend (npm)
# ----------------------------------------------------------------
if ($SkipFrontend) {
    Write-Step "5/6" "Frontend (omitido)"
} else {
    Write-Step "5/6" "Frontend: npm install + build"
    & npm install
    if ($LASTEXITCODE -ne 0) { Fail "Falló npm install" }
    & npm run build
    if ($LASTEXITCODE -ne 0) { Fail "Falló npm run build" }
    Write-Ok "Front compilado (static/build). Re-ejecutá collectstatic si hace falta."
    & $venvPython manage.py collectstatic --noinput | Out-Null
}

# ----------------------------------------------------------------
# 6) Tareas programadas (Memurai semanal + autostart parking.ps1)
# ----------------------------------------------------------------
if ($SkipTasks) {
    Write-Step "6/6" "Tareas programadas (omitidas por -SkipTasks)"
} else {
    Write-Step "6/6" "Registrando tareas programadas"
    $registrar = Join-Path $PSScriptRoot "register_tasks.ps1"
    if (Test-Path $registrar) {
        & $registrar -Root $root
    } else {
        Write-Warn2 "No se encontró deploy\register_tasks.ps1; registrá las tareas a mano."
    }
}

Write-Host "`n==================================================" -ForegroundColor Green
Write-Host "  Instalación completada" -ForegroundColor Green
Write-Host "==================================================" -ForegroundColor Green
Write-Host @"

Próximos pasos:
  - Verificá el .env (SECRET_KEY, ALLOWED_HOSTS, BASE_URL, AFIP, Redis password).
  - Cargá la config del parking en el panel: /settings/setup (datos, tarifas, ticket) y /billing/fiscal-config (AFIP).
  - Arrancá los servicios: .\parking.ps1  (o se levantan solos al reiniciar, ver tarea 'Parking Autostart').
  - El servicio Memurai se reinicia solo los domingos 04:00 (tarea 'Parking Memurai Restart').
"@ -ForegroundColor White
