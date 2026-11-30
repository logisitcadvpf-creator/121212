@echo off
REM ========================================================================
REM Script para ejecutar exa_io_guif.py en modo headless con auto-reinicio
REM VERSIÓN PARA PC REMOTA (C:\Users\rotte\printer)
REM
REM Si el script se cierra (por error o comando de reinicio), se reinicia automáticamente
REM Para detener: Presionar Ctrl+C dos veces o cerrar la ventana
REM ========================================================================

title EXA IO Controller - Auto Restart
cd /d "%~dp0"

echo ========================================
echo EXA IO Controller - Auto Restart Mode
echo ========================================
echo Directorio: %CD%
echo.

REM Activar entorno virtual (env en el mismo directorio)
echo Activando entorno virtual...
if exist "env\Scripts\activate.bat" (
    call env\Scripts\activate.bat
    echo Entorno virtual activado: env
) else (
    echo ADVERTENCIA: No se encontro entorno virtual en env\
    echo Usando Python del sistema
)
echo.

REM Verificar que Python está disponible
python --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python no encontrado
    echo Verifica que el entorno virtual este configurado correctamente
    pause
    exit /b 1
)

REM Verificar que el script existe
if not exist "exa_io_guif.py" (
    echo ERROR: exa_io_guif.py no encontrado en este directorio
    pause
    exit /b 1
)

echo Python encontrado:
python --version
echo.
echo Iniciando en 3 segundos...
echo Presiona Ctrl+C para cancelar
timeout /t 3 /nobreak >nul

:LOOP
    echo.
    echo ========================================
    echo [%date% %time%] Iniciando EXA IO Controller...
    echo ========================================

    REM Ejecutar el script en modo headless (sin GUI)
    python exa_io_guif.py --no-gui

    REM Guardar el código de salida
    set EXITCODE=%ERRORLEVEL%

    echo.
    echo ----------------------------------------
    echo [%date% %time%] Proceso finalizado con codigo: %EXITCODE%

    REM Si el código es 123, es un reinicio solicitado
    if %EXITCODE% == 123 (
        echo MOTIVO: Reinicio solicitado remotamente
        echo Reiniciando en 2 segundos...
        timeout /t 2 /nobreak >nul
        goto LOOP
    )

    REM Para cualquier otro código (error o cierre), también reiniciar
    echo MOTIVO: Error o cierre inesperado
    echo Reiniciando en 5 segundos...
    echo Presiona Ctrl+C para cancelar el reinicio
    timeout /t 5

    goto LOOP

REM Este punto nunca debería alcanzarse
exit /b 0
