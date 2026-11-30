@echo off
REM Script para iniciar Celery Worker y Beat en desarrollo (Windows)
REM Abre dos ventanas de CMD separadas para Worker y Beat

echo ========================================
echo Iniciando Celery en Desarrollo
echo ========================================
echo.

REM Verificar que estamos en el directorio correcto
if not exist "manage.py" (
    echo ERROR: Ejecuta este script desde el directorio raiz del proyecto
    pause
    exit /b 1
)

REM Verificar que el virtualenv existe
if not exist "env\Scripts\activate.bat" (
    echo ERROR: No se encuentra el virtualenv en env\Scripts\
    pause
    exit /b 1
)

echo [1/3] Verificando Redis...
env\Scripts\python.exe -c "import redis; r = redis.Redis(host='localhost', port=6379, db=0); r.ping()" 2>nul
if errorlevel 1 (
    echo ERROR: Redis no esta corriendo. Inicia Redis primero.
    echo.
    echo Opciones:
    echo   - Si usas Memurai: Abre Servicios y busca "Memurai"
    echo   - Si usas WSL: wsl -e sudo service redis-server start
    pause
    exit /b 1
)
echo OK - Redis esta corriendo
echo.

echo [2/3] Iniciando Celery Worker...
start "Celery Worker" cmd /k "cd /d %CD% && env\Scripts\activate.bat && celery -A core worker --loglevel=info --pool=solo"
timeout /t 2 >nul

echo [3/3] Iniciando Celery Beat...
start "Celery Beat" cmd /k "cd /d %CD% && env\Scripts\activate.bat && celery -A core beat --loglevel=info --scheduler django_celery_beat.schedulers:DatabaseScheduler"

echo.
echo ========================================
echo Celery iniciado exitosamente!
echo ========================================
echo.
echo Se abrieron 2 ventanas:
echo   1. Celery Worker  - Ejecuta las tareas
echo   2. Celery Beat    - Programa las tareas
echo.
echo Para detener: Cierra las ventanas o presiona Ctrl+C en cada una
echo.
pause
