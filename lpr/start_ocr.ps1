# Lanzador del OCR: activa .venv y corre src\OCR.py.
# Si el OCR se cierra, lo vuelve a abrir a los 5 segundos.
# Uso: powershell -ExecutionPolicy Bypass -File <carpeta del LPR>\start_ocr.ps1
Set-Location -Path $PSScriptRoot
. "$PSScriptRoot\.venv\Scripts\Activate.ps1"
while ($true) {
    python .\src\OCR.py
    Write-Host "OCR se cerro, reiniciando en 5s..."
    Start-Sleep -Seconds 5
}
