@echo off
REM ============================================================
REM   PEDESTAL UNIFICADO - PARKING
REM   Sirve para los tres tipos de pedestal (entrada-hora,
REM   salida-hora, abonados). El tipo se define en el install
REM   (install.ps1), que escribe exa_io_config.json.
REM
REM   Lanza, cada uno en su ventana minimizada y con auto-reinicio:
REM     1. exa_io_minimal.py -> control de la barrera (Redis -> Arduino serial)
REM     2. printer.py        -> SOLO si existe printer_config.json
REM                             (lo crea el install solo para ENTRADA)
REM   El kiosko (navegador) lo abre run_browser.bat por separado.
REM ============================================================

cd /d %~dp0

REM Despacho interno: si se invoca con argumento, corre el loop de ese proceso.
if "%~1"=="printer" goto printer_loop
if "%~1"=="barrier" goto barrier_loop

REM --- Punto de entrada: relanzar este mismo .bat para cada proceso ---
echo ============================================
echo   PEDESTAL - Iniciando servicios
echo ============================================
start /min "Pedestal - Barrera" "%~f0" barrier
if exist "%~dp0printer_config.json" (
    echo   Impresion habilitada ^(printer_config.json encontrado^).
    start /min "Pedestal - Impresora" "%~f0" printer
) else (
    echo   Sin impresion ^(no hay printer_config.json^) - solo barrera.
)
echo Procesos lanzados (minimizados, con auto-reinicio).
timeout /t 3 /nobreak >nul
exit /b 0

REM ------------------------------------------------------------
:activate_venv
if exist ".\.venv\Scripts\activate.bat" (
    call ".\.venv\Scripts\activate.bat"
) else if exist ".\env\Scripts\activate.bat" (
    call ".\env\Scripts\activate.bat"
) else (
    echo [AVISO] No se encontro .venv ni env. Se usara el Python del sistema.
)
goto :eof

REM ------------------------------------------------------------
:printer_loop
title Pedestal - Impresora
call :activate_venv
:ploop
python printer.py
echo.
echo [%date% %time%] printer.py termino (codigo %errorlevel%). Reiniciando en 5s...
timeout /t 5 /nobreak >nul
goto ploop

REM ------------------------------------------------------------
:barrier_loop
title Pedestal - Barrera
call :activate_venv
:bloop
python exa_io_minimal.py
echo.
echo [%date% %time%] exa_io_minimal.py termino (codigo %errorlevel%). Reiniciando en 5s...
echo Si fue por exa_io_config.json incompleto, completalo y volvera a intentar.
timeout /t 5 /nobreak >nul
goto bloop
