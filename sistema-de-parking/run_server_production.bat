@echo off
REM ================================================================
REM Parking Server - Modo Producción
REM ================================================================
REM Este script está optimizado para evitar bloqueos en Windows:
REM - Minimiza escrituras a consola (evita QuickEdit Mode freeze)
REM - Redirige logs a archivo
REM - Configuración optimizada de Waitress
REM ================================================================

echo.
echo ====================================
echo   PARKING SERVER - PRODUCCION
echo ====================================
echo.
echo Puerto: 8000
echo URL: http://localhost:8000
echo.
echo Logs del servidor: logs\server.log
echo Logs de errores: logs\errors.log
echo Logs de pedestal: logs\pedestal.log
echo.
echo Presiona Ctrl+C para detener
echo ====================================
echo.

cd /d %~dp0

REM Crear directorio de logs si no existe
if not exist logs mkdir logs

REM Verificar que el entorno virtual existe
if not exist .venv\Scripts\python.exe (
    echo ERROR: No se encontro el entorno virtual en .venv
    echo Por favor, ejecuta: python -m venv .venv
    pause
    exit /b 1
)

REM Configurar variables de entorno para producción
set DEBUG=False
set PYTHONUNBUFFERED=1

REM Ejecutar servidor con logs redirigidos
REM -u: unbuffered (escritura inmediata a logs)
REM --threads=16: 16 threads para manejar requests concurrentes
REM --channel-timeout=300: timeout de 5 minutos para requests lentos
REM --log-untrusted-proxy-headers: log headers de proxy
REM 2>&1: redirigir stderr a stdout
REM >> logs\server.log: append a archivo de log

.venv\Scripts\python.exe -u -m waitress ^
  --host=0.0.0.0 ^
  --port=8000 ^
  --threads=16 ^
  --channel-timeout=300 ^
  --asyncore-use-poll ^
  core.wsgi:application >> logs\server.log 2>&1

REM Si el servidor se detiene, mostrar mensaje
echo.
echo Servidor detenido.
pause
