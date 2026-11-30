@echo off
REM Inicia el listener de Redis para comandos de barrera
REM Este script debe ejecutarse al iniciar la PC del pedestal

cd /d "%~dp0"

echo ============================================
echo BARRIER LISTENER - Iniciando...
echo ============================================
echo.

python barrier_listener.py

pause
