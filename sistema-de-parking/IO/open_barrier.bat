@echo off
REM Script batch para ejecutar la apertura de barrera
REM Se ejecuta desde cero cada vez que se necesita abrir

cd /d "%~dp0"
python open_barrier.py R1

REM Código de salida del script Python se propaga automáticamente
exit /b %ERRORLEVEL%
