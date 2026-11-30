#Requires -Version 5
<#
.SYNOPSIS
    Instalador / puesta en marcha del sistema OCR en una PC nueva (Windows).

.DESCRIPTION
    Automatiza lo que el INSTALACION.md describe a mano:
      1. Verifica/instala Python compatible (>= 3.10, ideal 3.11 64-bit).
      2. Crea el entorno virtual .venv y actualiza pip.
      3. Instala PyTorch PRIMERO (paso crítico): rueda CUDA si hay GPU NVIDIA,
         o CPU si no hay (o si se fuerza con -Cpu).
      4. Instala el resto de dependencias (pip install -r requirements.txt).
      5. Verifica la instalación (check_gpu.py + py_compile de src\OCR.py).

    Idempotente en lo posible: se puede re-ejecutar. NO toca camera_config.json
    ni los modelos ya descargados.

.NOTES
    A diferencia de parking-rottec, el OCR no tiene base de datos, frontend ni
    tareas programadas: se integra con el parking por Redis (ver CONFIGURACION.md).
    No requiere admin salvo que haya que instalar Python (winget/instalador).

.EXAMPLE
    .\install.ps1
        Autodetecta GPU. Si hay NVIDIA -> torch CUDA (cu121); si no -> torch CPU.

.EXAMPLE
    .\install.ps1 -Cpu
        Fuerza torch CPU (PC sin GPU o para pruebas).

.EXAMPLE
    .\install.ps1 -TorchIndex cu124
        Usa otra versión de CUDA para torch (driver muy nuevo, etc.).
#>

[CmdletBinding()]
param(
    [switch]$Cpu,                 # Forzar torch CPU (ignora GPU)
    [switch]$SkipTorch,           # No instalar torch (asumir ya instalado)
    [switch]$SkipVerify,          # No correr check_gpu.py / py_compile
    [string]$TorchIndex = 'cu121' # Sufijo del index-url de PyTorch para GPU
)

$ErrorActionPreference = 'Stop'

# Raíz del proyecto = carpeta donde está este script (OCR\)
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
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
    $ErrorActionPreference = 'SilentlyContinue'
    try {
        $v = & $exe -c "import sys;print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($LASTEXITCODE -ne 0 -or -not $v) { return $null }
        $p = ([string]$v).Trim().Split('.')
        if ([int]$p[0] -ne 3) { return $null }
        return [int]$p[1]
    } catch { return $null }
}

function Test-Py64($exe) {
    # EasyOCR/torch necesitan Python 64-bit. Devuelve $true si lo es.
    $ErrorActionPreference = 'SilentlyContinue'
    try {
        $bits = & $exe -c "import struct;print(struct.calcsize('P')*8)" 2>$null
        return ([string]$bits).Trim() -eq '64'
    } catch { return $false }
}

function Find-CompatiblePython {
    # Devuelve la ruta a un python.exe 64-bit con versión >= 3.10 (ideal 3.11), o $null.
    # Orden de preferencia 3.11 -> 3.10 -> 3.12 -> 3.13 (3.11 es la versión probada del OCR).
    $ErrorActionPreference = 'SilentlyContinue'
    $candidates = New-Object System.Collections.Generic.List[string]
    if (Test-Cmd 'py') {
        foreach ($ver in '3.11','3.10','3.12','3.13') {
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
    foreach ($d in 'Python311','Python310','Python312','Python313') {
        $candidates.Add("C:\Program Files\$d\python.exe")
    }
    foreach ($c in $candidates) {
        if (-not $c -or -not (Test-Path $c)) { continue }
        $m = Get-PyMinor $c
        if ($m -ne $null -and $m -ge 10 -and (Test-Py64 $c)) { return $c }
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

function Install-Python311 {
    # Instala Python 3.11 64-bit (winget con fallback a descarga directa de python.org).
    if (-not (Test-Admin)) {
        Fail "No hay Python compatible y falta instalarlo: abrí PowerShell COMO ADMINISTRADOR y re-ejecutá, o instalá Python 3.11 64-bit a mano (ver INSTALACION.md §2)."
    }
    if (Test-Cmd 'winget') {
        Write-Host "  Instalando Python 3.11 con winget..." -ForegroundColor Yellow
        & winget install -e --id Python.Python.3.11 --scope machine `
            --accept-source-agreements --accept-package-agreements
        if ($LASTEXITCODE -eq 0) { Update-ProcessPath; return }
        Write-Warn2 "winget falló (código $LASTEXITCODE); intento con descarga directa."
    } else {
        Write-Warn2 "winget no está disponible; uso descarga directa."
    }

    $url       = "https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe"
    $installer = Join-Path $env:TEMP "python-3.11.9-amd64.exe"
    Write-Host "  Descargando Python 3.11 desde python.org..." -ForegroundColor Yellow
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -Uri $url -OutFile $installer -UseBasicParsing
    } catch {
        Fail "No se pudo descargar el instalador de Python: $($_.Exception.Message)"
    }
    Write-Host "  Instalando Python 3.11 (silencioso, para todos los usuarios)..." -ForegroundColor Yellow
    $proc = Start-Process -FilePath $installer -Wait -PassThru -ArgumentList `
        '/quiet','InstallAllUsers=1','PrependPath=1','Include_launcher=1','Include_pip=1'
    Remove-Item $installer -ErrorAction SilentlyContinue
    if ($proc.ExitCode -ne 0) { Fail "El instalador de Python devolvió el código $($proc.ExitCode)." }
    Update-ProcessPath
}

function Test-HasNvidiaGpu {
    # Detecta GPU NVIDIA vía nvidia-smi (si está el driver). $true/$false.
    $ErrorActionPreference = 'SilentlyContinue'
    if (Test-Cmd 'nvidia-smi') {
        try {
            & nvidia-smi | Out-Null
            if ($LASTEXITCODE -eq 0) { return $true }
        } catch { }
    }
    return $false
}

Write-Host "==================================================" -ForegroundColor White
Write-Host "  Instalador OCR" -ForegroundColor White
Write-Host "  Raíz: $root" -ForegroundColor White
Write-Host "==================================================" -ForegroundColor White

$reqPath = Join-Path $root "requirements.txt"
if (-not (Test-Path $reqPath)) {
    Fail "No se encontró requirements.txt en $root. ¿Estás ejecutando el script desde la carpeta OCR\?"
}

# ----------------------------------------------------------------
# 1) Python compatible
# ----------------------------------------------------------------
Write-Step "1/5" "Verificando Python (>= 3.10, 64-bit; ideal 3.11)"
$PythonExe = Find-CompatiblePython
if (-not $PythonExe) {
    Write-Warn2 "No se encontró Python >= 3.10 64-bit. Instalando Python 3.11..."
    Install-Python311
    $PythonExe = Find-CompatiblePython
    if (-not $PythonExe) {
        Fail "Python 3.11 se instaló pero no se detecta en esta sesión. Cerrá y reabrí PowerShell y re-ejecutá el instalador."
    }
}
Write-Ok ("python -> " + (& $PythonExe --version 2>&1) + "  [$PythonExe]")

# ----------------------------------------------------------------
# 2) Entorno virtual + pip
# ----------------------------------------------------------------
Write-Step "2/5" "Entorno virtual de Python (.venv)"
$venvPython = Join-Path $root ".venv\Scripts\python.exe"
# Si ya existe un venv pero quedó con Python incompatible (instalación previa fallida), lo recreamos.
if (Test-Path $venvPython) {
    $m = Get-PyMinor $venvPython
    if ($m -eq $null -or $m -lt 10 -or -not (Test-Py64 $venvPython)) {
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
Write-Ok "pip actualizado"

# ----------------------------------------------------------------
# 3) PyTorch (PRIMERO, antes de requirements.txt) — GPU vs CPU
# ----------------------------------------------------------------
if ($SkipTorch) {
    Write-Step "3/5" "PyTorch (omitido por -SkipTorch)"
} else {
    Write-Step "3/5" "Instalando PyTorch (paso crítico)"
    $useGpu = $false
    if ($Cpu) {
        Write-Ok "Forzado CPU (-Cpu): instalo torch sin CUDA"
    } elseif (Test-HasNvidiaGpu) {
        $useGpu = $true
        Write-Ok "GPU NVIDIA detectada (nvidia-smi): instalo torch CUDA ($TorchIndex)"
    } else {
        Write-Warn2 "No se detectó GPU NVIDIA: instalo torch CPU (más lento). Para forzar GPU usá -TorchIndex e instalá el driver NVIDIA."
    }

    if ($useGpu) {
        & $venvPython -m pip install torch torchvision torchaudio --index-url "https://download.pytorch.org/whl/$TorchIndex"
    } else {
        & $venvPython -m pip install torch torchvision torchaudio
    }
    if ($LASTEXITCODE -ne 0) {
        Fail "Falló la instalación de PyTorch. Si la GPU/driver es muy nuevo, probá otro CUDA: .\install.ps1 -TorchIndex cu124 (ver INSTALACION.md §3)."
    }
    Write-Ok "PyTorch instalado"
}

# ----------------------------------------------------------------
# 4) Resto de dependencias
# ----------------------------------------------------------------
Write-Step "4/5" "Instalando dependencias (requirements.txt)"
& $venvPython -m pip install -r $reqPath
if ($LASTEXITCODE -ne 0) { Fail "Falló pip install -r requirements.txt" }
Write-Ok "Dependencias instaladas (fast-alpr, ultralytics, opencv, PyQt5, ...)"
Write-Warn2 "Motor de patente = fast-alpr (default). En la 1ª ejecución descarga sus modelos ONNX (detector + OCR) a ~\.cache (necesita internet una vez); después arranca offline."
if ((Test-HasNvidiaGpu) -and (-not $Cpu)) {
    Write-Warn2 "GPU NVIDIA: para que fast-alpr use la GPU, editá requirements.txt y cambiá 'fast-alpr[onnx]' por 'fast-alpr[onnx-gpu]', después re-corré: .venv\Scripts\python.exe -m pip install -r requirements.txt"
}

# ----------------------------------------------------------------
# 5) Verificación
# ----------------------------------------------------------------
if ($SkipVerify) {
    Write-Step "5/5" "Verificación (omitida por -SkipVerify)"
} else {
    Write-Step "5/5" "Verificando instalación"
    $checkGpu = Join-Path $root "check_gpu.py"
    if (Test-Path $checkGpu) {
        & $venvPython $checkGpu
        if ($LASTEXITCODE -ne 0) { Write-Warn2 "check_gpu.py devolvió error/CPU. Si esperabas GPU, revisá driver y -TorchIndex (INSTALACION.md §3/§5)." }
        else { Write-Ok "check_gpu.py OK" }
    } else {
        Write-Warn2 "No se encontró check_gpu.py; salto la verificación de GPU."
    }

    $ocrMain = Join-Path $root "src\OCR.py"
    if (Test-Path $ocrMain) {
        & $venvPython -m py_compile $ocrMain
        if ($LASTEXITCODE -ne 0) { Write-Warn2 "py_compile de src\OCR.py falló (revisá el error)." }
        else { Write-Ok "src\OCR.py compila (sintaxis OK)" }
    }
}

Write-Host "`n==================================================" -ForegroundColor Green
Write-Host "  Instalación completada" -ForegroundColor Green
Write-Host "==================================================" -ForegroundColor Green
Write-Host @"

Próximos pasos (ver INSTALACION.md / CONFIGURACION.md):
  - Si todavía no existe camera_config.json, copiá el ejemplo:
        Copy-Item camera_config.example.json camera_config.json
  - Editá camera_config.json (en la raíz del proyecto): url RTSP, device (gpu/cpu), role y enabled de cada cámara.
  - Verificá Redis alcanzable desde esta PC:  Test-NetConnection <host_redis> -Port 6379
  - Arrancá el sistema:
        .venv\Scripts\activate
        python src\OCR.py
  - (Opcional) Arranque automático con auto-reinicio: ver INSTALACION.md §8 (start_ocr.bat + shell:startup).
"@ -ForegroundColor White
