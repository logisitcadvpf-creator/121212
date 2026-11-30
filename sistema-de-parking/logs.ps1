<#
.SYNOPSIS
    Visor de logs en vivo del sistema Parking.

.USAGE
    .\logs.ps1               → todos los servicios juntos (con color por fuente)
    .\logs.ps1 pedestal      → solo Pedestal Frecuentes
    .\logs.ps1 barrier       → solo Auto Exit Barrier
    .\logs.ps1 server        → solo Django / Waitress
#>

param(
    [string]$Service = "all"
)

# Deshabilitar Quick Edit Mode para que hacer clic en la ventana
# no pause la salida (causa el "freeze" al acumular output sin mostrarlo)
try {
    $sig = '[DllImport("kernel32.dll")]public static extern bool SetConsoleMode(IntPtr h,uint m);
            [DllImport("kernel32.dll")]public static extern bool GetConsoleMode(IntPtr h,out uint m);
            [DllImport("kernel32.dll")]public static extern IntPtr GetStdHandle(int n);'
    $k = Add-Type -MemberDefinition $sig -Name K32 -Namespace W -PassThru
    $h = $k::GetStdHandle(-10)  # STD_INPUT_HANDLE
    $m = 0
    $k::GetConsoleMode($h, [ref]$m) | Out-Null
    $k::SetConsoleMode($h, ($m -band -bnot 0x40)) | Out-Null  # quita ENABLE_QUICK_EDIT_MODE
} catch { }

$root = Split-Path -Parent $MyInvocation.MyCommand.Path

$LOG_FILES = @{
    pedestal = "$root\logs\pedestal_frecuentes.log"
    barrier  = "$root\logs\auto_exit_barrier.log"
    server   = "$root\logs\server.log"
}

$COLORS = @{
    pedestal = "Cyan"
    barrier  = "Green"
    server   = "Yellow"
}

$LABELS = @{
    pedestal = "PEDESTAL"
    barrier  = "BARRIER "
    server   = "SERVER  "
}

# ----------------------------------------------------------------
# Modo individual: delega a Get-Content -Wait (más simple y robusto)
# ----------------------------------------------------------------
if ($Service -ne "all") {
    $key = $Service.ToLower()
    if (-not $LOG_FILES.ContainsKey($key)) {
        Write-Host "Servicio desconocido: '$Service'" -ForegroundColor Red
        Write-Host "Opciones: pedestal | barrier | server | all"
        exit 1
    }
    $file = $LOG_FILES[$key]
    if (-not (Test-Path $file)) {
        Write-Host "Log aún no existe: $file" -ForegroundColor Yellow
        Write-Host "Esperando que el servicio arranque..."
        while (-not (Test-Path $file)) { Start-Sleep -Seconds 1 }
    }
    Write-Host "[$($LABELS[$key].Trim())] $file" -ForegroundColor $COLORS[$key]
    Write-Host "Ctrl+C para salir." -ForegroundColor DarkGray
    Write-Host ""
    Get-Content $file -Wait -Tail 30
    exit 0
}

# ----------------------------------------------------------------
# Modo ALL: polling de los tres archivos, prefija cada línea con
# el nombre del servicio y lo colorea
# ----------------------------------------------------------------
Write-Host ""
Write-Host "  PARKING - Logs en vivo  (Ctrl+C para salir)" -ForegroundColor White
Write-Host ""
Write-Host "  [PEDESTAL] " -ForegroundColor Cyan    -NoNewline; Write-Host $LOG_FILES.pedestal
Write-Host "  [BARRIER ] " -ForegroundColor Green   -NoNewline; Write-Host $LOG_FILES.barrier
Write-Host "  [SERVER  ] " -ForegroundColor Yellow  -NoNewline; Write-Host $LOG_FILES.server
Write-Host ""

# Esperar a que exista al menos un log
$allMissing = $true
while ($allMissing) {
    foreach ($key in $LOG_FILES.Keys) {
        if (Test-Path $LOG_FILES[$key]) { $allMissing = $false; break }
    }
    if ($allMissing) {
        Write-Host "Esperando que arranquen los servicios..." -ForegroundColor DarkGray
        Start-Sleep -Seconds 2
    }
}

# Inicializar punteros al final de cada archivo (solo líneas nuevas)
$positions = @{}
foreach ($key in $LOG_FILES.Keys) {
    if (Test-Path $LOG_FILES[$key]) {
        $positions[$key] = (Get-Item $LOG_FILES[$key]).Length
    } else {
        $positions[$key] = 0
    }
}

# Loop de polling: lee solo los bytes nuevos desde el último puntero
try {
    while ($true) {
        foreach ($key in $LOG_FILES.Keys) {
            $file = $LOG_FILES[$key]
            if (-not (Test-Path $file)) { continue }

            $len = (Get-Item $file).Length
            if ($len -le $positions[$key]) { continue }

            try {
                $fs = [System.IO.File]::Open(
                    $file,
                    [System.IO.FileMode]::Open,
                    [System.IO.FileAccess]::Read,
                    [System.IO.FileShare]::ReadWrite
                )
                $fs.Seek($positions[$key], [System.IO.SeekOrigin]::Begin) | Out-Null
                $reader = [System.IO.StreamReader]::new($fs, [System.Text.Encoding]::UTF8)

                while (-not $reader.EndOfStream) {
                    $line = $reader.ReadLine()
                    Write-Host "[$($LABELS[$key])] " -ForegroundColor $COLORS[$key] -NoNewline
                    Write-Host $line
                }

                $positions[$key] = $fs.Position
                $reader.Close()
                $fs.Close()
            } catch {
                # Archivo temporalmente bloqueado, reintenta en el próximo ciclo
            }
        }
        Start-Sleep -Milliseconds 300
    }
} catch [System.Management.Automation.PipelineStoppedException] {
    # Ctrl+C limpio
}
