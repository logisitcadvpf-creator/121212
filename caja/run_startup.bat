@echo off
echo ============================================
echo   CAJA PARKING - Iniciando servicios
echo ============================================
echo.

cd /d %~dp0

echo Iniciando cliente de impresion (minimizado)...
start /min "Printer Client" cmd /k "call .\.venv\Scripts\activate.bat && python printer_client.py"

timeout /t 3 /nobreak >nul

echo Abriendo navegador Edge en modo kiosko...
start msedge --kiosk "http://192.168.1.100:8000/ticket/" --edge-kiosk-type=fullscreen --no-first-run --no-default-browser-check

exit
