# =====================================================================
#  DEBUG RELES - prueba directa del Arduino (pedestal_io.ino)
# =====================================================================
#  Manda R1, R2 y R3 al Arduino y muestra cual responde "ACK:Rn".
#  Sirve para saber que rele/barrera contesta y cual NO, sin depender
#  de Python, Redis ni del config. Cada Rn que responda DA UN PULSO
#  fisico en su rele (la barrera se mueve si R1 esta cableado a ella).
#
#  Protocolo (igual que test_pedestal.py):
#     Rn   -> pulso del rele n + responde "ACK:Rn"
#     PING -> "OK"   ;  al bootear el Arduino manda "READY"
#
#  Uso:
#     .\debug_reles.ps1                 (usa COM6 a 9600)
#     .\debug_reles.ps1 -Port COM4
#     .\debug_reles.ps1 -Port COM4 -Baud 9600 -Reles R1,R2,R3
#     .\debug_reles.ps1 -Port COM4 -Baud 115200 -Reles R1,R2,R3
#     .\debug_reles.ps1 -Port COM4 -Loop      (repite hasta Ctrl+C)
#
#  Para ver que COM hay:  .\debug_reles.ps1 -List
# =====================================================================

param(
    [string]   $Port  = "COM6",
    [int]      $Baud  = 9600,
    [string[]] $Reles = @("R1", "R2", "R3"),
    [switch]   $Loop,
    [switch]   $List
)

# --- Listar puertos disponibles y salir ---
if ($List) {
    Write-Host "Puertos COM detectados:" -ForegroundColor Cyan
    $ports = [System.IO.Ports.SerialPort]::GetPortNames() | Sort-Object
    if ($ports) { $ports | ForEach-Object { Write-Host "  $_" } }
    else        { Write-Host "  (ninguno)" -ForegroundColor Yellow }
    return
}

# --- Mandar un comando y esperar una linea que empiece con $expect ---
function Send-Cmd {
    param($sp, [string]$Cmd, [string]$Expect, [int]$TimeoutMs = 2000)

    try { $sp.DiscardInBuffer() } catch {}
    $sp.WriteLine($Cmd)              # WriteLine agrega el "\n" (NewLine)

    $deadline = (Get-Date).AddMilliseconds($TimeoutMs)
    $last = ""
    while ((Get-Date) -lt $deadline) {
        try {
            $line = $sp.ReadLine().Trim()
        } catch [System.TimeoutException] {
            continue
        }
        if ($line) {
            $last = $line
            if ($line.StartsWith($Expect)) {
                return [pscustomobject]@{ Ok = $true; Resp = $line }
            }
        }
    }
    if ($last) { return [pscustomobject]@{ Ok = $false; Resp = $last } }
    return [pscustomobject]@{ Ok = $false; Resp = "(sin respuesta)" }
}

# --- Abrir el puerto SIN resetear el Arduino (DTR/RTS apagados) ---
Write-Host ""
Write-Host "Abriendo $Port a $Baud baud..." -ForegroundColor Cyan
try {
    $sp = New-Object System.IO.Ports.SerialPort($Port, $Baud)
    $sp.NewLine     = "`n"
    $sp.ReadTimeout = 2000
    $sp.DtrEnable   = $false   # no resetea ni abre la barrera al conectar
    $sp.RtsEnable   = $false
    $sp.Open()
} catch {
    Write-Host "x No se pudo abrir ${Port}: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "  Proba '.\debug_reles.ps1 -List' para ver los COM disponibles." -ForegroundColor Yellow
    return
}

Start-Sleep -Seconds 2   # margen por si reseteo igual al abrir

# --- Sondeo inicial: esta vivo? ---
$ping = Send-Cmd $sp "PING" "OK" 3000
if ($ping.Ok -or $ping.Resp -eq "READY") {
    Write-Host "OK Arduino vivo en $Port  (PING -> $($ping.Resp))" -ForegroundColor Green
} else {
    Write-Host "! $Port no respondio PING (recibido: '$($ping.Resp)')." -ForegroundColor Yellow
    Write-Host "  Esta flasheado pedestal_io.ino en este Arduino? Sigo igual..." -ForegroundColor Yellow
}

# --- Probar cada rele ---
function Test-Reles {
    param($sp, [string[]]$Reles)
    foreach ($r in $Reles) {
        $r = $r.ToUpper()
        Write-Host ("  -> {0,-3} ..." -f $r) -NoNewline
        $res = Send-Cmd $sp $r "ACK:$r" 2000
        if ($res.Ok) {
            Start-Sleep -Milliseconds 600   # esperar el pulso
            $alive = Send-Cmd $sp "PING" "OK" 2000
            if ($alive.Ok) {
                Write-Host " RESPONDE  ($($res.Resp), Arduino vivo)" -ForegroundColor Green
            } else {
                Write-Host " RESPONDE  ($($res.Resp)) pero NO contesto PING despues (revisar alimentacion)" -ForegroundColor Yellow
            }
        } else {
            Write-Host " SIN ACK   (recibido: '$($res.Resp)')" -ForegroundColor Red
        }
    }
}

Write-Host ""
Write-Host "Probando reles: $($Reles -join ', ')" -ForegroundColor Cyan
do {
    Test-Reles $sp $Reles
    if ($Loop) {
        Write-Host "  (Ctrl+C para cortar)" -ForegroundColor DarkGray
        Start-Sleep -Seconds 2
    }
} while ($Loop)

$sp.Close()
Write-Host ""
Write-Host "Listo. Lo que diga RESPONDE = ese rele contesta; SIN ACK = no responde." -ForegroundColor Cyan
