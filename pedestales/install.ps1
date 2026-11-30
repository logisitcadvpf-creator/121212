#Requires -Version 5
<#
.SYNOPSIS
    Install + configuracion de una PC de pedestal nueva (Windows), unificado
    para los TRES tipos: entrada por hora, salida por hora y abonados.

.DESCRIPTION
    Pensado para una Windows recien formateada. De forma idempotente:
      1. Instala Chocolatey (gestor de paquetes) si falta.
      2. Instala Python 3.12 (misma linea que el server) via Chocolatey si falta.
      3. Crea el entorno virtual .venv e instala las dependencias.
      4. Te PREGUNTA, en este orden:
           a) Que tipo de pedestal es (define la pantalla/kiosko y el device_id).
           b) La IP del SERVER (parking-rottec: Django + Redis).
           c) Las credenciales de Redis (puerto, password, db).
           d) El puerto COM del Arduino.
         y completa exa_io_config.json con eso + los valores comunes.
      5. Si el tipo es ENTRADA, ademas configura la impresion (printer_config.json).
         Los otros tipos NO imprimen: se asegura de que no quede printer_config.json.
      6. Genera focus_browser.vbs apuntando al host configurado.

    El pedestal es un CLIENTE: se conecta por red al Redis del SERVER (parking-rottec).
    Aca solo hace falta Python + las libs + el Arduino conectado por USB.

    Requiere PowerShell COMO ADMINISTRADOR (para instalar Chocolatey/Python) y
    conexion a internet. Se puede re-ejecutar sin romper nada.

.EXAMPLE
    .\install.ps1
#>

[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'

# Linea de Python fija, igual a la del server (parking-rottec) por consistencia.
$Pin = @{ PythonPackage = 'python312' }

function Write-Head($t) { Write-Host "`n=== $t ===" -ForegroundColor Cyan }
function Write-Ok($t)   { Write-Host "  OK: $t" -ForegroundColor Green }
function Write-Warn2($t){ Write-Host "  AVISO: $t" -ForegroundColor Yellow }
function Fail($t)       { Write-Host "  ERROR: $t" -ForegroundColor Red; exit 1 }

function Test-Admin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    return ([Security.Principal.WindowsPrincipal]$id).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Refresh-Path {
    $env:Path = [System.Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' +
                [System.Environment]::GetEnvironmentVariable('Path', 'User')
}

function Has-Cmd($name) { return [bool](Get-Command $name -ErrorAction SilentlyContinue) }

# Devuelve la ruta de un Python REAL 3.x, o $null.
# Ignora el "stub" de Microsoft Store (vive en ...\WindowsApps\ y no ejecuta de
# verdad: solo abre la tienda), que es lo que confunde a Get-Command/Has-Cmd.
function Get-RealPython {
    foreach ($name in @('python', 'python3')) {
        foreach ($c in @(Get-Command $name -All -ErrorAction SilentlyContinue)) {
            $src = $c.Source
            if (-not $src) { continue }
            if ($src -like '*\WindowsApps\*') { continue }   # stub de la Store
            try {
                $v = & $src --version 2>&1
                if ("$v" -match 'Python\s+3') { return $src }
            } catch { }
        }
    }
    # Rutas tipicas donde Chocolatey deja python312
    foreach ($p in @(
        "$env:SystemDrive\Python312\python.exe",
        "$env:SystemDrive\tools\python312\python.exe",
        "$env:ProgramData\chocolatey\bin\python.exe"
    )) {
        if (Test-Path $p) {
            try {
                $v = & $p --version 2>&1
                if ("$v" -match 'Python\s+3') { return $p }
            } catch { }
        }
    }
    return $null
}

# Read-Host con valor por defecto (ENTER acepta el default).
# Bypass: escribir '-' deja el campo VACIO (para saltear datos que todavia no tenes).
function Ask($prompt, $default) {
    if ([string]::IsNullOrEmpty($default)) {
        $ans = Read-Host "$prompt ('-' para dejar vacio)"
    } else {
        $ans = Read-Host "$prompt [$default]  ('-' para dejar vacio)"
        if ([string]::IsNullOrWhiteSpace($ans)) { $ans = $default }
    }
    $ans = $ans.Trim()
    if ($ans -eq '-') { return '' }
    return $ans
}

# Convierte a int si es un numero; si esta vacio o no es numero, devuelve $null.
function AsIntOrNull($v) {
    if ($v -match '^\d+$') { return [int]$v }
    return $null
}

# Escribe texto como UTF-8 SIN BOM. (Set-Content -Encoding UTF8 en PS 5.1 agrega
# un BOM que rompe json.load de Python: "Unexpected UTF-8 BOM".)
function Write-Utf8NoBom($path, $content) {
    [System.IO.File]::WriteAllText($path, $content, (New-Object System.Text.UTF8Encoding($false)))
}

Write-Host "==================================================" -ForegroundColor White
Write-Host "  Install pedestal (PC nueva) - UNIFICADO" -ForegroundColor White
Write-Host "==================================================" -ForegroundColor White

if (-not (Test-Admin)) {
    Fail "Abri PowerShell COMO ADMINISTRADOR y volve a ejecutar."
}

$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectDir
Write-Ok "Carpeta: $ProjectDir"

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
# 2) Python (linea fija 3.12, ver $Pin)
# ----------------------------------------------------------------
Write-Head "2) Python"
$pythonExe = Get-RealPython
if ($pythonExe) {
    Write-Ok "Python ya estaba instalado"
} else {
    Write-Warn2 "Python real no detectado (puede estar solo el stub de Microsoft Store). Instalando via Chocolatey..."
    choco install $Pin.PythonPackage -y --no-progress
    Refresh-Path
    $pythonExe = Get-RealPython
}

if (-not $pythonExe) {
    Fail @"
No se pudo obtener un Python real.
Casi siempre es el 'alias de ejecucion' de la Microsoft Store interceptando 'python'.
Solucion:
  1) Configuracion > Aplicaciones > Configuracion avanzada de aplicaciones >
     Alias de ejecucion de aplicaciones  ->  APAGA python.exe y python3.exe
  2) Cerra y reabri PowerShell (como admin) y volve a correr install.ps1
"@
}
Write-Ok ("python: " + (& $pythonExe --version 2>&1) + "  [$pythonExe]")

# ----------------------------------------------------------------
# 3) Entorno virtual + dependencias
# ----------------------------------------------------------------
Write-Head "3) Entorno virtual (.venv) + dependencias"
$venvPy = Join-Path $ProjectDir '.venv\Scripts\python.exe'
if (-not (Test-Path $venvPy)) {
    & $pythonExe -m venv .venv
    Write-Ok ".venv creado"
} else {
    Write-Ok ".venv ya existia"
}

& $venvPy -m pip install --upgrade pip --quiet
& $venvPy -m pip install -r (Join-Path $ProjectDir 'requirements.txt')
Write-Ok "Dependencias instaladas"

# ----------------------------------------------------------------
# 4) CONFIGURACION INTERACTIVA
# ----------------------------------------------------------------
Write-Head "4) Configuracion del pedestal"

# --- 4a) Tipo de pedestal -> define kiosko, device_id y si imprime ---
$Types = @{
    '1' = @{ Key='entrada-hora'; DeviceId='PEDESTAL_ENTRADA_HORA'; Kiosk='/entrada-por-hora'; Printer=$true;  DefCom='COM6' }
    '2' = @{ Key='salida-hora';  DeviceId='PEDESTAL_SALIDA_HORA';  Kiosk='/salida-por-hora';  Printer=$false; DefCom='COM6' }
    '3' = @{ Key='abonados';     DeviceId='PEDESTAL_ABONADOS';     Kiosk='/abonados';         Printer=$false; DefCom='COM5' }
}

Write-Host ""
Write-Host "  Que tipo de pedestal es esta PC?" -ForegroundColor White
Write-Host "    1) Entrada por hora   (imprime ticket -> pantalla /entrada-por-hora)"
Write-Host "    2) Salida por hora    (sin impresion  -> pantalla /salida-por-hora)"
Write-Host "    3) Abonados           (sin impresion  -> pantalla /abonados)"
Write-Host "    (ENTER para saltear: deja el tipo sin definir; lo completas despues)" -ForegroundColor DarkGray
do {
    $sel = Read-Host "  Elegi 1, 2 o 3"
    $sel = $sel.Trim()
} until ($Types.ContainsKey($sel) -or $sel -eq '')

if ($sel -eq '') {
    Write-Warn2 "Tipo no definido (bypass). device_id/kiosk_path/impresion quedan vacios; volve a correr install.ps1 cuando lo sepas."
    $T = @{ Key=''; DeviceId=''; Kiosk=''; Printer=$false; DefCom='COM6' }
} else {
    $T = $Types[$sel]
    Write-Ok "Tipo: $($T.Key)  (device_id=$($T.DeviceId), pantalla=$($T.Kiosk), imprime=$($T.Printer))"
}

# --- 4b) IP del server (parking-rottec) ---
Write-Host ""
Write-Host "  El SERVER es la PC que corre parking-rottec (Django + Redis)." -ForegroundColor White
$redisHost = Ask "  IP del server" "192.168.1.100"
$serverPort = Ask "  Puerto del server web (Django)" "8000"

# --- 4c) Credenciales Redis ---
Write-Host ""
Write-Host "  Credenciales de Redis (en el server)." -ForegroundColor White
$redisPort = Ask "  Puerto Redis" "6379"
$redisDb   = Ask "  Base de datos Redis (db)" "1"
$redisPassRaw = Read-Host "  Password de Redis (ENTER si no tiene)"
$redisPass = if ([string]::IsNullOrWhiteSpace($redisPassRaw)) { $null } else { $redisPassRaw.Trim() }

# --- 4d) Puerto COM del Arduino ---
Write-Host ""
$detected = @()
try { $detected = @(Get-CimInstance Win32_SerialPort -ErrorAction SilentlyContinue | Select-Object -ExpandProperty DeviceID) } catch {}
if ($detected.Count -gt 0) {
    Write-Host "  Puertos COM detectados: $($detected -join ', ')" -ForegroundColor White
} else {
    Write-Host "  (No se detectaron puertos COM. Revisa el Administrador de dispositivos.)" -ForegroundColor Yellow
}
$serialPort = Ask "  Puerto COM del Arduino" $T.DefCom

# ----------------------------------------------------------------
# 5) Escribir exa_io_config.json
# ----------------------------------------------------------------
Write-Head "5) Escribiendo exa_io_config.json"
$cfg = [ordered]@{
    pedestal_type   = $T.Key
    device_id       = $T.DeviceId
    kiosk_path      = $T.Kiosk
    serial_port     = $serialPort
    serial_baudrate = 115200
    redis_host      = $redisHost
    redis_port      = (AsIntOrNull $redisPort)
    redis_password  = $redisPass
    redis_db        = (AsIntOrNull $redisDb)
    relay_count     = 3
    autoconnect     = $true
    server_port     = (AsIntOrNull $serverPort)
}
$cfgPath = Join-Path $ProjectDir 'exa_io_config.json'
Write-Utf8NoBom $cfgPath ($cfg | ConvertTo-Json -Depth 5)
Write-Ok "exa_io_config.json escrito"

# ----------------------------------------------------------------
# 6) Impresion (solo ENTRADA)
# ----------------------------------------------------------------
Write-Head "6) Impresion de ticket"
$printerCfgPath = Join-Path $ProjectDir 'printer_config.json'
if ($T.Printer) {
    Write-Host "  Este pedestal IMPRIME el ticket. Configuracion de la impresora:" -ForegroundColor White
    $printers = @()
    try { $printers = @(Get-Printer -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Name) } catch {}
    if ($printers.Count -gt 0) {
        Write-Host "  Impresoras instaladas:" -ForegroundColor White
        foreach ($p in $printers) { Write-Host "    - $p" }
    }
    $defaultPrinter = Ask "  Nombre EXACTO de la impresora termica" "TERMICA"
    $stationId      = Ask "  station_id (igual al del server)" $T.DeviceId

    $pcfg = [ordered]@{
        redis_host      = $redisHost
        redis_port      = (AsIntOrNull $redisPort)
        redis_password  = $redisPass
        redis_db        = (AsIntOrNull $redisDb)
        station_id      = $stationId
        default_printer = $defaultPrinter
        auto_cut        = $true
        copies          = 1
    }
    Write-Utf8NoBom $printerCfgPath ($pcfg | ConvertTo-Json -Depth 5)
    Write-Ok "printer_config.json escrito (start_pedestal.bat lanzara printer.py)"
} else {
    if (Test-Path $printerCfgPath) {
        Remove-Item $printerCfgPath -Force
        Write-Warn2 "Se elimino printer_config.json (este tipo no imprime)."
    }
    Write-Ok "Sin impresion (correcto para $($T.Key))"
}

# ----------------------------------------------------------------
# 7) focus_browser.vbs apuntando al host
# ----------------------------------------------------------------
Write-Head "7) focus_browser.vbs"
$vbs = @"
Set WshShell = WScript.CreateObject("WScript.Shell")
WScript.Sleep 3000
WshShell.AppActivate "$redisHost"
WScript.Sleep 500
WshShell.SendKeys " "
"@
$vbs | Set-Content -Path (Join-Path $ProjectDir 'focus_browser.vbs') -Encoding ASCII
Write-Ok "focus_browser.vbs generado (host=$redisHost)"

# ----------------------------------------------------------------
# Cierre
# ----------------------------------------------------------------
Write-Host "`n==================================================" -ForegroundColor Green
Write-Host "  Install completado - tipo: $($T.Key)" -ForegroundColor Green
Write-Host "==================================================" -ForegroundColor Green
Write-Host @"

Resumen:
  Pantalla (kiosko): http://${redisHost}:${serverPort}$($T.Kiosk)
  device_id        : $($T.DeviceId)
  Arduino          : $serialPort
  Redis            : ${redisHost}:${redisPort}/db${redisDb}
  Imprime ticket   : $($T.Printer)

Para arrancar ahora:
  .\start_pedestal.bat      (barrera + impresion si corresponde)
  .\run_browser.bat         (kiosko en Edge)

Para que arranque solo con Windows:
  .\instalar_startup.bat

Si algun dato quedo mal, volve a correr .\install.ps1 (es idempotente).
"@ -ForegroundColor White

# ----------------------------------------------------------------
# 8) Test opcional
# ----------------------------------------------------------------
Write-Head "8) Test del pedestal"
Write-Host "  El test prueba: Redis, el Arduino (PING por el COM) y la impresora." -ForegroundColor White
Write-Host "  Lo que no tenga datos lo SALTEA avisando (no frena)." -ForegroundColor White
$runTest = Read-Host "  Ejecutar el test ahora? (S/N)"
if ($runTest.Trim().ToUpper() -in @('S','SI','Y','YES')) {
    $testPy = Join-Path $ProjectDir 'test_pedestal.py'
    if (Test-Path $testPy) {
        & $venvPy $testPy
    } else {
        Write-Warn2 "No se encontro test_pedestal.py en la carpeta."
    }
} else {
    Write-Host "  Podes correrlo cuando quieras con:  .\test_pedestal.bat" -ForegroundColor White
}
