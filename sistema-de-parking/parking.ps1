#Requires -Version 3
<#
.SYNOPSIS
    Lanzador unificado de servicios Parking.
    Ctrl+C o cerrar esta ventana detiene TODOS los servicios.
.SERVICES
    1. Django / Waitress  puerto 8000   → logs\server.log             (oculto)
    2. Pedestal Frecuentes standalone   → logs\pedestal_frecuentes.log (minimizado)
    3. Auto Exit Barrier  management    → logs\auto_exit_barrier.log  (minimizado)
    4. Celery Worker                    → logs\celery-worker.log      (oculto)
    5. Celery Beat                      → logs\celery-beat.log        (oculto)
#>

$host.UI.RawUI.WindowTitle = "PARKING - Servicios"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

# ----------------------------------------------------------------
# Auto-elevación: SIEMPRE correr como Administrador.
# Motivo: si esta corrida no está elevada, no puede matar un waitress
# ELEVADO viejo aferrado a :8000 (taskkill da "acceso denegado" en silencio),
# y el server arranca duplicado sirviendo CÓDIGO VIEJO. Relanzarse elevado
# garantiza que Clear-OldServices siempre pueda limpiar la instancia previa,
# sin importar cómo se lanzó la anterior. Si ya está elevado, no hace nada.
# ----------------------------------------------------------------
$isAdmin = ([Security.Principal.WindowsPrincipal] `
            [Security.Principal.WindowsIdentity]::GetCurrent()
           ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    Write-Host "Elevando privilegios (UAC)..." -ForegroundColor Yellow
    $selfPath = $PSCommandPath
    if (-not $selfPath) { $selfPath = $MyInvocation.MyCommand.Path }
    try {
        Start-Process -FilePath "powershell.exe" `
            -ArgumentList @("-NoExit", "-ExecutionPolicy", "Bypass", "-File", "`"$selfPath`"") `
            -Verb RunAs | Out-Null
    } catch {
        Write-Host "ERROR: No se pudo elevar. Abri PowerShell como Administrador y volve a correr .\parking.ps1" -ForegroundColor Red
        Read-Host "Presiona Enter para salir"
    }
    exit
}

$env:DEBUG            = "False"
$env:PYTHONUNBUFFERED = "1"

# ----------------------------------------------------------------
# Verificaciones previas
# ----------------------------------------------------------------
$pythonExe = $null
if (Test-Path ".venv\Scripts\python.exe") {
    $pythonExe = ".venv\Scripts\python.exe"
} elseif (Test-Path "env\Scripts\python.exe") {
    $pythonExe = "env\Scripts\python.exe"
} else {
    Write-Host "ERROR: No se encontro el entorno virtual (.venv o env)" -ForegroundColor Red
    Read-Host "Presiona Enter para salir"
    exit 1
}
if (-not (Test-Path "logs")) { New-Item -ItemType Directory -Path "logs" | Out-Null }

# ----------------------------------------------------------------
# Gestión de procesos
# ----------------------------------------------------------------
$script:procs   = [System.Collections.Generic.List[System.Diagnostics.Process]]::new()
$script:pidFile = "$root\logs\.parking_pids"
$script:selfPidFile = "$root\logs\.parking_self_pid"

# ----------------------------------------------------------------
# Job Object con KILL_ON_JOB_CLOSE.
# Garantiza que al morir esta ventana (Ctrl+C, cerrar la X, o taskkill de
# este propio PowerShell) el SO mate TODOS los hijos asignados y libere el
# puerto 8000. Es la única vía confiable en Windows: finally y
# PowerShell.Exiting NO corren de forma garantizada al cerrar la consola,
# y waitress quedaba huérfano ocupando :8000. Best-effort: si Add-Type
# falla, el resto del script sigue con los taskkill de respaldo.
# ----------------------------------------------------------------
$script:job = [IntPtr]::Zero
try {
    if (-not ("Win32JobKill" -as [type])) {
        Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class Win32JobKill {
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode)]
    static extern IntPtr CreateJobObject(IntPtr a, string name);
    [DllImport("kernel32.dll")]
    static extern bool SetInformationJobObject(IntPtr hJob, int infoClass, IntPtr info, uint len);
    [DllImport("kernel32.dll", SetLastError=true)]
    static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
    [StructLayout(LayoutKind.Sequential)]
    struct JOBOBJECT_BASIC_LIMIT_INFORMATION {
        public long PerProcessUserTimeLimit; public long PerJobUserTimeLimit;
        public uint LimitFlags; public UIntPtr MinimumWorkingSetSize;
        public UIntPtr MaximumWorkingSetSize; public uint ActiveProcessLimit;
        public UIntPtr Affinity; public uint PriorityClass; public uint SchedulingClass;
    }
    [StructLayout(LayoutKind.Sequential)]
    struct IO_COUNTERS {
        public ulong a; public ulong b; public ulong c;
        public ulong d; public ulong e; public ulong f;
    }
    [StructLayout(LayoutKind.Sequential)]
    struct JOBOBJECT_EXTENDED_LIMIT_INFORMATION {
        public JOBOBJECT_BASIC_LIMIT_INFORMATION BasicLimitInformation;
        public IO_COUNTERS IoInfo; public UIntPtr ProcessMemoryLimit;
        public UIntPtr JobMemoryLimit; public UIntPtr PeakProcessMemoryUsed;
        public UIntPtr PeakJobMemoryUsed;
    }
    const int ExtendedLimit = 9;
    const uint KILL_ON_JOB_CLOSE = 0x2000;
    public static IntPtr Create() {
        IntPtr job = CreateJobObject(IntPtr.Zero, null);
        if (job == IntPtr.Zero) return IntPtr.Zero;
        var info = new JOBOBJECT_EXTENDED_LIMIT_INFORMATION();
        info.BasicLimitInformation.LimitFlags = KILL_ON_JOB_CLOSE;
        int len = Marshal.SizeOf(info);
        IntPtr p = Marshal.AllocHGlobal(len);
        Marshal.StructureToPtr(info, p, false);
        SetInformationJobObject(job, ExtendedLimit, p, (uint)len);
        Marshal.FreeHGlobal(p);
        return job;
    }
    public static void Assign(IntPtr job, IntPtr process) {
        if (job != IntPtr.Zero && process != IntPtr.Zero) AssignProcessToJobObject(job, process);
    }
}
"@
    }
    $script:job = [Win32JobKill]::Create()
} catch {
    $script:job = [IntPtr]::Zero
}

function Add-ToJob {
    # Asigna un proceso al Job Object para que muera junto con esta ventana.
    param([System.Diagnostics.Process]$Proc)
    if ($null -eq $Proc) { return }
    if ($script:job -eq [IntPtr]::Zero) { return }
    try { [Win32JobKill]::Assign($script:job, $Proc.Handle) } catch { }
}

function Save-Pids {
    # Escribe todos los PIDs vivos al archivo para que Stop-AllServices
    # pueda leerlos aunque corra en un runspace diferente (evento Exiting)
    $script:procs |
        Where-Object { $null -ne $_ -and -not $_.HasExited } |
        ForEach-Object { $_.Id } |
        Set-Content $script:pidFile -ErrorAction SilentlyContinue
}

function Get-Port8000Pids {
    $found = [System.Collections.Generic.HashSet[int]]::new()

    # Preferido: cmdlet nativo, independiente del idioma de Windows.
    try {
        Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction Stop |
            ForEach-Object {
                if ($_.OwningProcess -gt 0) { [void]$found.Add([int]$_.OwningProcess) }
            }
        return $found
    } catch { }

    # Fallback: netstat SIN depender del texto de estado (localizado: en Windows
    # en español es "ESCUCHANDO", no "LISTENING"). Matcheamos cualquier línea TCP
    # cuya dirección LOCAL termine en :8000 y tomamos el PID de la última columna.
    $netLines = & netstat -ano 2>$null
    foreach ($line in $netLines) {
        if ($line -match '^\s*TCP\s+\S+:8000\s+\S+\s+\S+\s+(\d+)\s*$') {
            $n = 0
            if ([int]::TryParse($Matches[1], [ref]$n) -and $n -gt 0) {
                [void]$found.Add($n)
            }
        }
    }
    return $found
}

function Clear-OldServices {
    # Limpia procesos huérfanos de una ejecución anterior antes de arrancar
    $cleaned = $false

    # Fuente 0: instancia anterior de parking.ps1 (PowerShell padre)
    # Hay que matarla PRIMERO para evitar que su watchdog reesucite los hijos
    if (Test-Path $script:selfPidFile) {
        $oldSelfPid = 0
        $rawPid = (Get-Content $script:selfPidFile -ErrorAction SilentlyContinue | Select-Object -First 1)
        if ([int]::TryParse(($rawPid -replace '\s',''), [ref]$oldSelfPid) -and $oldSelfPid -gt 0 -and $oldSelfPid -ne $PID) {
            & taskkill /T /F /PID $oldSelfPid 2>$null | Out-Null
            $cleaned = $true
        }
        Remove-Item $script:selfPidFile -Force -ErrorAction SilentlyContinue
    }
    # Pausa breve para que el watchdog de la instancia anterior no reesucite hijos
    if ($cleaned) { Start-Sleep -Seconds 2 }

    # Fuente 1: archivo de PIDs de la sesión anterior
    if (Test-Path $script:pidFile) {
        Get-Content $script:pidFile | ForEach-Object {
            $n = 0
            if ([int]::TryParse($_.Trim(), [ref]$n) -and $n -gt 0) {
                & taskkill /T /F /PID $n 2>$null | Out-Null
                $cleaned = $true
            }
        }
        Remove-Item $script:pidFile -Force -ErrorAction SilentlyContinue
    }

    # Fuente 2: cualquier proceso escuchando en :8000
    foreach ($p in (Get-Port8000Pids)) {
        & taskkill /T /F /PID $p 2>$null | Out-Null
        $cleaned = $true
    }

    # Fuente 3: procesos Python con "celery" en la línea de comando (huérfanos
    # de sesiones previas que no dejaron PID file, o de servicios NSSM).
    # Usamos WMI para leer la command line real de cada proceso.
    $celeryOrphans = Get-WmiObject Win32_Process -Filter "Name='python.exe'" |
        Where-Object { $_.CommandLine -match 'celery' }
    foreach ($proc in $celeryOrphans) {
        & taskkill /T /F /PID $proc.ProcessId 2>$null | Out-Null
        $cleaned = $true
    }

    if ($cleaned) {
        Write-Host "  [limpieza] Procesos anteriores eliminados." -ForegroundColor DarkGray
        Start-Sleep -Seconds 1
    }
}

function Stop-AllServices {
    Write-Host ""
    Write-Host "Deteniendo servicios..." -ForegroundColor Yellow

    $pidsToKill = [System.Collections.Generic.HashSet[int]]::new()

    # Fuente 1: lista en memoria (funciona si corremos en el scope original)
    foreach ($p in $script:procs) {
        if ($null -ne $p) { [void]$pidsToKill.Add($p.Id) }
    }

    # Fuente 2: archivo de PIDs (fallback para el runspace del evento Exiting)
    if (Test-Path $script:pidFile) {
        Get-Content $script:pidFile | ForEach-Object {
            $n = 0
            if ([int]::TryParse($_.Trim(), [ref]$n)) { [void]$pidsToKill.Add($n) }
        }
        Remove-Item $script:pidFile -Force -ErrorAction SilentlyContinue
    }

    # Fuente 3: escaneo de puerto :8000 (captura huérfanos si finally fue interrumpido)
    foreach ($p in (Get-Port8000Pids)) { [void]$pidsToKill.Add($p) }

    foreach ($procId in $pidsToKill) {
        & taskkill /T /F /PID $procId 2>$null | Out-Null
    }

    Write-Host "Servicios detenidos." -ForegroundColor Green
    Start-Sleep -Seconds 1
}

# El evento Exiting corre en otro runspace → usa el archivo de PIDs + escaneo de puerto
Register-EngineEvent PowerShell.Exiting -Action {
    $pidsToKill = [System.Collections.Generic.HashSet[int]]::new()

    # Fuente 1: archivo de PIDs
    $pf = [System.IO.Path]::Combine($using:root, "logs", ".parking_pids")
    if (Test-Path $pf) {
        Get-Content $pf | ForEach-Object {
            $n = 0
            if ([int]::TryParse($_.Trim(), [ref]$n) -and $n -gt 0) { [void]$pidsToKill.Add($n) }
        }
        Remove-Item $pf -Force -ErrorAction SilentlyContinue
    }

    # Fuente 2: procesos en :8000 que hayan quedado vivos. netstat localizado:
    # matcheamos por dirección LOCAL :8000 y PID final, sin la palabra de estado.
    try {
        Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction Stop |
            ForEach-Object {
                if ($_.OwningProcess -gt 0) { [void]$pidsToKill.Add([int]$_.OwningProcess) }
            }
    } catch {
        $netLines = & netstat -ano 2>$null
        foreach ($line in $netLines) {
            if ($line -match '^\s*TCP\s+\S+:8000\s+\S+\s+\S+\s+(\d+)\s*$') {
                $n = 0
                if ([int]::TryParse($Matches[1], [ref]$n) -and $n -gt 0) { [void]$pidsToKill.Add($n) }
            }
        }
    }

    foreach ($procId in $pidsToKill) {
        & taskkill /T /F /PID $procId 2>$null | Out-Null
    }
} | Out-Null

# ----------------------------------------------------------------
# Helpers — NOTA: NO usar $Args como nombre de parámetro,
# es variable automática de PowerShell y llega null.
# ----------------------------------------------------------------
function Start-MinService {
    param([string]$Label, [string]$Cmd)
    Write-Host "  $Label" -ForegroundColor White
    $p = Start-Process "cmd" `
        -ArgumentList $Cmd `
        -WorkingDirectory $root `
        -WindowStyle Minimized `
        -PassThru
    $script:procs.Add($p)
    Add-ToJob $p   # muere junto con esta ventana (kill-on-close)
    Save-Pids   # actualiza el archivo de PIDs en cada inicio/restart
    return $p
}

# ----------------------------------------------------------------
# Banner
# ----------------------------------------------------------------
Write-Host ""
Write-Host "================================================================" -ForegroundColor Cyan
Write-Host "  PARKING - Iniciando servicios" -ForegroundColor Cyan
Write-Host "================================================================" -ForegroundColor Cyan
Write-Host ""

try {
    # Limpia procesos huérfanos de sesiones anteriores. DEBE correr ANTES de
    # escribir nuestro propio PID: Clear-OldServices lee el selfPidFile esperando
    # el PID de la instancia ANTERIOR para matarla (y su watchdog). Si escribiéramos
    # nuestro PID primero, leería el nuestro, se saltearía por ser == $PID y el
    # parking.ps1 viejo sobreviviría revivendo el waitress en :8000.
    Clear-OldServices

    # Recién ahora guardamos el PID de esta instancia, para que la SIGUIENTE
    # corrida pueda matarnos a nosotros.
    $PID | Set-Content $script:selfPidFile -ErrorAction SilentlyContinue

    # Guard: tras la limpieza, :8000 DEBE quedar libre. Si sigue ocupado (p.ej.
    # un proceso que ni siquiera elevados pudimos matar), abortar con un mensaje
    # claro en vez de arrancar un waitress que no podrá bindear y quedará
    # "reiniciándose" en loop mientras el viejo sigue sirviendo código viejo.
    $stuck = Get-Port8000Pids
    if ($stuck.Count -gt 0) {
        Write-Host ""
        Write-Host "  [ERROR] El puerto 8000 sigue ocupado por PID(s): $($stuck -join ', ')" -ForegroundColor Red
        Write-Host "          No se pudo liberar automaticamente. Cerra ese proceso y reintenta." -ForegroundColor Red
        foreach ($p in $stuck) {
            Write-Host "            taskkill /T /F /PID $p" -ForegroundColor Yellow
        }
        Read-Host "Presiona Enter para salir"
        exit 1
    }

    # 1. Django / Waitress — sin ventana, stdout/stderr a archivo via PowerShell
    # PARKING_PROC separa los archivos de log por proceso (evita el WinError 32
    # de RotatingFileHandler al rotar un log compartido entre los 5 servicios).
    Write-Host "  [1/5] Django / Waitress  (puerto 8000, oculto)..." -ForegroundColor White
    $env:PARKING_PROC = "server"
    $pSrv = Start-Process $pythonExe `
        -ArgumentList @("-u", "-m", "waitress",
                        "--host=0.0.0.0", "--port=8000", "--threads=16",
                        "--channel-timeout=300", "--asyncore-use-poll",
                        "core.wsgi:application") `
        -WorkingDirectory $root `
        -WindowStyle Hidden `
        -RedirectStandardOutput "logs\server.log" `
        -RedirectStandardError  "logs\server_errors.log" `
        -PassThru
    $script:procs.Add($pSrv)
    Add-ToJob $pSrv   # muere junto con esta ventana (libera :8000)
    Save-Pids

    # 2. Pedestal Frecuentes — verificación de clientes frecuentes por OCR en las
    #    entradas (ruteo por device_id desde la BD). No interviene en la salida.
    $env:PARKING_PROC = "pedestal"
    $pPed = Start-MinService `
        "[2/5] Pedestal Frecuentes..." `
        "/k `"$pythonExe`" -u pedestal_frecuentes.py"

    # 3. Auto Exit Barrier
    $env:PARKING_PROC = "barrier"
    $pBar = Start-MinService `
        "[3/5] Auto Exit Barrier..." `
        "/k `"$pythonExe`" -u manage.py auto_exit_barrier --daemon"

    # 4. Celery Worker
    Write-Host "  [4/5] Celery Worker..." -ForegroundColor White
    $env:PARKING_PROC = "celery-worker"
    $pCeleryWorker = Start-Process $pythonExe `
        -ArgumentList @("-u", "-m", "celery", "-A", "core", "worker", "--loglevel=info", "--pool=solo") `
        -WorkingDirectory $root `
        -WindowStyle Hidden `
        -RedirectStandardOutput "logs\celery-worker.log" `
        -RedirectStandardError  "logs\celery-worker-error.log" `
        -PassThru
    $script:procs.Add($pCeleryWorker)
    Add-ToJob $pCeleryWorker   # muere junto con esta ventana
    Save-Pids

    # 5. Celery Beat
    Write-Host "  [5/5] Celery Beat..." -ForegroundColor White
    $env:PARKING_PROC = "celery-beat"
    $pCeleryBeat = Start-Process $pythonExe `
        -ArgumentList @(
            "-u", "-m", "celery", "-A", "core", "beat",
            "--loglevel=info",
            "--scheduler", "django_celery_beat.schedulers:DatabaseScheduler"
        ) `
        -WorkingDirectory $root `
        -WindowStyle Hidden `
        -RedirectStandardOutput "logs\celery-beat.log" `
        -RedirectStandardError  "logs\celery-beat-error.log" `
        -PassThru
    $script:procs.Add($pCeleryBeat)
    Add-ToJob $pCeleryBeat   # muere junto con esta ventana
    Save-Pids

    Start-Sleep -Seconds 2

    Write-Host ""
    Write-Host "================================================================" -ForegroundColor Green
    Write-Host "  Servicios activos" -ForegroundColor Green
    Write-Host "================================================================" -ForegroundColor Green
    Write-Host ""
    Write-Host "  Django Server    (oculto)     → logs\server.log"
    Write-Host "  Pedestal Frec.   (minimizado) → logs\pedestal_frecuentes.log"
    Write-Host "  Exit Barrier     (minimizado) → logs\auto_exit_barrier.log"
    Write-Host "  Celery Worker    (oculto)     → logs\celery-worker.log"
    Write-Host "  Celery Beat      (oculto)     → logs\celery-beat.log"
    Write-Host ""
    Write-Host "  Ctrl+C o cerrar esta ventana detiene todo." -ForegroundColor Yellow
    Write-Host ""
    Write-Host "  Ver logs en vivo (otra terminal):" -ForegroundColor DarkGray
    Write-Host "    .\logs.ps1                → todos juntos con color" -ForegroundColor DarkGray
    Write-Host "    .\logs.ps1 pedestal       → solo Pedestal Abonados" -ForegroundColor DarkGray
    Write-Host "    .\logs.ps1 barrier        → solo Auto Exit Barrier" -ForegroundColor DarkGray
    Write-Host "    .\logs.ps1 server         → solo Django / Waitress" -ForegroundColor DarkGray
    Write-Host ""

    # Loop de vigilancia + auto-restart si algún servicio cae solo
    while ($true) {
        Start-Sleep -Seconds 10

        if ($pPed.HasExited) {
            Write-Host "  [AVISO] Pedestal Frecuentes se detuvo. Reiniciando..." -ForegroundColor Yellow
            $env:PARKING_PROC = "pedestal"
            $pPed = Start-MinService "Pedestal Frecuentes (reinicio)..." `
                "/k `"$pythonExe`" -u pedestal_frecuentes.py"
        }
        if ($pBar.HasExited) {
            Write-Host "  [AVISO] Auto Exit Barrier se detuvo. Reiniciando..." -ForegroundColor Yellow
            $env:PARKING_PROC = "barrier"
            $pBar = Start-MinService "Auto Exit Barrier (reinicio)..." `
                "/k `"$pythonExe`" -u manage.py auto_exit_barrier --daemon"
        }
        if ($pSrv.HasExited) {
            Write-Host "  [AVISO] Django Server se detuvo. Reiniciando..." -ForegroundColor Yellow
            $env:PARKING_PROC = "server"
            $pSrv = Start-Process $pythonExe `
                -ArgumentList @("-u", "-m", "waitress",
                                "--host=0.0.0.0", "--port=8000", "--threads=16",
                                "--channel-timeout=300", "--asyncore-use-poll",
                                "core.wsgi:application") `
                -WorkingDirectory $root `
                -WindowStyle Hidden `
                -RedirectStandardOutput "logs\server.log" `
                -RedirectStandardError  "logs\server_errors.log" `
                -PassThru
            $script:procs.Add($pSrv)
            Add-ToJob $pSrv   # el reinicio también muere con esta ventana
            Save-Pids
        }
        if ($pCeleryWorker.HasExited) {
            Write-Host "  [AVISO] Celery Worker se detuvo. Reiniciando..." -ForegroundColor Yellow
            $env:PARKING_PROC = "celery-worker"
            $pCeleryWorker = Start-Process $pythonExe `
                -ArgumentList @("-u", "-m", "celery", "-A", "core", "worker", "--loglevel=info", "--pool=solo") `
                -WorkingDirectory $root `
                -WindowStyle Hidden `
                -RedirectStandardOutput "logs\celery-worker.log" `
                -RedirectStandardError  "logs\celery-worker-error.log" `
                -PassThru
            $script:procs.Add($pCeleryWorker)
            Add-ToJob $pCeleryWorker   # el reinicio también muere con esta ventana
            Save-Pids
        }
        if ($pCeleryBeat.HasExited) {
            Write-Host "  [AVISO] Celery Beat se detuvo. Reiniciando..." -ForegroundColor Yellow
            $env:PARKING_PROC = "celery-beat"
            $pCeleryBeat = Start-Process $pythonExe `
                -ArgumentList @(
                    "-u", "-m", "celery", "-A", "core", "beat",
                    "--loglevel=info",
                    "--scheduler", "django_celery_beat.schedulers:DatabaseScheduler"
                ) `
                -WorkingDirectory $root `
                -WindowStyle Hidden `
                -RedirectStandardOutput "logs\celery-beat.log" `
                -RedirectStandardError  "logs\celery-beat-error.log" `
                -PassThru
            $script:procs.Add($pCeleryBeat)
            Add-ToJob $pCeleryBeat   # el reinicio también muere con esta ventana
            Save-Pids
        }
    }

} finally {
    Remove-Item $script:selfPidFile -Force -ErrorAction SilentlyContinue
    Stop-AllServices
}
