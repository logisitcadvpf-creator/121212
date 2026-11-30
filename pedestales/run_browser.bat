@echo off
REM ============================================================
REM   Kiosko del pedestal (unificado).
REM   La URL se arma desde exa_io_config.json (una sola fuente
REM   de verdad): redis_host + server_port + kiosk_path.
REM   El kiosk_path lo define el install segun el tipo de pedestal:
REM     entrada-hora -> /entrada-por-hora
REM     salida-hora  -> /salida-por-hora
REM     abonados     -> /abonados
REM ============================================================
cd /d %~dp0

set "HOST="
set "PORT="
set "KPATH="
for /f "delims=" %%i in ('powershell -NoProfile -Command "(Get-Content exa_io_config.json -Raw | ConvertFrom-Json).redis_host" 2^>nul') do set "HOST=%%i"
for /f "delims=" %%i in ('powershell -NoProfile -Command "(Get-Content exa_io_config.json -Raw | ConvertFrom-Json).server_port" 2^>nul') do set "PORT=%%i"
for /f "delims=" %%i in ('powershell -NoProfile -Command "(Get-Content exa_io_config.json -Raw | ConvertFrom-Json).kiosk_path" 2^>nul') do set "KPATH=%%i"

REM Fallbacks por si el config no tiene el campo
if not defined HOST  set "HOST=192.168.1.100"
if not defined PORT  set "PORT=8000"
if not defined KPATH set "KPATH=/"

set "KIOSK_URL=http://%HOST%:%PORT%%KPATH%"

echo Abriendo navegador Edge en modo kiosko: %KIOSK_URL%
timeout /t 5 /nobreak >nul
start "" msedge --kiosk "%KIOSK_URL%" --edge-kiosk-type=fullscreen --no-first-run --no-default-browser-check
if exist "%~dp0focus_browser.vbs" start "" wscript.exe "%~dp0focus_browser.vbs"
exit /b 0
