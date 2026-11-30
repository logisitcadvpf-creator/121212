@echo off
REM Script para limpiar buffer de impresora térmica
REM Ejecuta el limpiador de impresora Python

echo ========================================
echo   LIMPIADOR DE IMPRESORA TERMICA
echo ========================================
echo.

REM Buscar el ejecutable de Python
if exist "env\Scripts\python.exe" (
    env\Scripts\python.exe limpiar_impresora.py
) else if exist ".venv\Scripts\python.exe" (
    .venv\Scripts\python.exe limpiar_impresora.py
) else (
    python limpiar_impresora.py
)

pause
