@echo off
title Cliente de Impresion - Parking System
color 0A
echo ================================================
echo   CLIENTE DE IMPRESION - SISTEMA DE PARKING
echo ================================================
echo.
echo Iniciando cliente...
echo.

REM Verificar si Python esta instalado
python --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python no esta instalado
    echo Por favor instala Python desde python.org
    pause
    exit /b 1
)

REM Ejecutar el cliente
python printer_client.py

REM Si hubo error, pausar
if errorlevel 1 (
    echo.
    echo ================================================
    echo   El script finalizo con errores
    echo ================================================
    pause
) else (
    echo.
    echo ================================================
    echo   El script ha finalizado correctamente
    echo ================================================
    pause
)
