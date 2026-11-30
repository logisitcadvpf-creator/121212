@echo off
REM ========================================================================
REM Script para enviar comando de reinicio al EXA IO Controller via Redis
REM VERSIÓN PARA PC REMOTA (C:\Users\rotte\printer)
REM
REM Este script se ejecuta desde Django cuando el usuario presiona el botón de reinicio
REM
REM IMPORTANTE: Este script envía el comando via Redis. El proceso real debe estar
REM corriendo con start_exa_io_loop_REMOTE.bat para que se reinicie automáticamente.
REM ========================================================================

cd /d "%~dp0"

echo ========================================
echo Reinicio remoto de EXA IO Controller
echo ========================================
echo Fecha: %date% %time%
echo.

REM Activar entorno virtual (env en el mismo directorio)
if exist "env\Scripts\activate.bat" (
    call env\Scripts\activate.bat
) else (
    echo ADVERTENCIA: Entorno virtual no encontrado
)
echo.

REM Verificar que Python está disponible
python --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python no encontrado
    exit /b 1
)

REM Ejecutar el script Python helper para enviar el comando via Redis
echo Enviando comando de reinicio via Redis...
python send_restart_command.py

REM Capturar código de salida
if %ERRORLEVEL% == 0 (
    echo.
    echo ----------------------------------------
    echo Comando de reinicio enviado exitosamente
    echo El proceso se reiniciara automaticamente
    echo ----------------------------------------
    timeout /t 2 /nobreak >nul
    exit /b 0
) else (
    echo.
    echo ----------------------------------------
    echo ERROR: No se pudo enviar el comando
    echo Verifica la conexion a Redis
    echo ----------------------------------------
    timeout /t 3 /nobreak >nul
    exit /b 1
)
