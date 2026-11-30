@echo off
REM ============================================
REM Inicia el listener de barrera de SALIDA minimizado
REM Para usar en la PC de salida de abonados
REM ============================================
REM
REM Este script:
REM 1. Inicia barrier_listener.py en una ventana minimizada
REM 2. El listener escucha Redis y ejecuta open_barrier.py por cada comando
REM 3. Se cierra la conexion COM despues de cada apertura (evita cuelgues)
REM
REM Requisitos:
REM - Python instalado
REM - exa_io_config.json con device_id: PEDESTAL_ABONADOS_SALIDA
REM - Redis accesible
REM

cd /d "%~dp0"

REM Iniciar minimizado usando start /min
start /min "Barrier Listener Salida" python barrier_listener.py

echo.
echo ============================================
echo Listener de barrera SALIDA iniciado minimizado
echo Device ID: PEDESTAL_ABONADOS_SALIDA
echo ============================================
echo.
echo Para ver el log: barrier_listener.py en la barra de tareas
echo Para detener: cerrar la ventana minimizada
echo.
