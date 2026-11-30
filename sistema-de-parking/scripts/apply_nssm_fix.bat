@echo off
REM Aplica la configuracion correcta de NSSM a los servicios ya instalados
REM sin necesidad de reinstalar. Ejecutar como Administrador.

echo ========================================
echo  APLICANDO FIX NSSM A SERVICIOS CELERY
echo ========================================
echo.

REM Verificar NSSM
where nssm >nul 2>nul
if errorlevel 1 (
    echo ERROR: NSSM no encontrado en PATH
    pause
    exit /b 1
)

REM Verificar que estamos en el directorio correcto
if not exist "manage.py" (
    echo ERROR: Ejecuta desde el directorio raiz del proyecto
    pause
    exit /b 1
)

REM Detectar virtualenv
set VENV_DIR=
if exist ".venv\Scripts\python.exe" set VENV_DIR=.venv
if exist "env\Scripts\python.exe" set VENV_DIR=env
if exist "venv\Scripts\python.exe" set VENV_DIR=venv

if "%VENV_DIR%"=="" (
    echo ERROR: No se encuentra el virtualenv
    pause
    exit /b 1
)

set PROJECT_DIR=%CD%
set VENV_PYTHON=%PROJECT_DIR%\%VENV_DIR%\Scripts\python.exe

echo Proyecto: %PROJECT_DIR%
echo Python: %VENV_PYTHON%
echo.

REM Procesar dev y prod
for %%E in (Dev Prod) do (
    set WORKER_SERVICE=ParkingCeleryWorker-%%E
    set BEAT_SERVICE=ParkingCeleryBeat-%%E

    REM Verificar si el servicio existe
    sc query ParkingCeleryWorker-%%E >nul 2>nul
    if not errorlevel 1 (
        echo Actualizando ParkingCeleryWorker-%%E...
        nssm set ParkingCeleryWorker-%%E Application "%VENV_PYTHON%"
        nssm set ParkingCeleryWorker-%%E AppParameters "-u -m celery -A core worker --loglevel=info --pool=solo"
        nssm set ParkingCeleryWorker-%%E AppKillProcessTree 1
        nssm set ParkingCeleryWorker-%%E AppStopMethodConsole 5000
        nssm set ParkingCeleryWorker-%%E AppStopMethodWindow 3000
        nssm set ParkingCeleryWorker-%%E AppStopMethodThreads 3000
        nssm set ParkingCeleryWorker-%%E AppThrottle 5000
        nssm set ParkingCeleryWorker-%%E AppRestartDelay 5000
        echo [OK] ParkingCeleryWorker-%%E actualizado
    ) else (
        echo [SKIP] ParkingCeleryWorker-%%E no existe
    )

    sc query ParkingCeleryBeat-%%E >nul 2>nul
    if not errorlevel 1 (
        echo Actualizando ParkingCeleryBeat-%%E...
        nssm set ParkingCeleryBeat-%%E Application "%VENV_PYTHON%"
        nssm set ParkingCeleryBeat-%%E AppParameters "-u -m celery -A core beat --loglevel=info --scheduler django_celery_beat.schedulers:DatabaseScheduler"
        nssm set ParkingCeleryBeat-%%E AppKillProcessTree 1
        nssm set ParkingCeleryBeat-%%E AppStopMethodConsole 5000
        nssm set ParkingCeleryBeat-%%E AppStopMethodWindow 3000
        nssm set ParkingCeleryBeat-%%E AppStopMethodThreads 3000
        nssm set ParkingCeleryBeat-%%E AppThrottle 5000
        nssm set ParkingCeleryBeat-%%E AppRestartDelay 5000
        echo [OK] ParkingCeleryBeat-%%E actualizado
    ) else (
        echo [SKIP] ParkingCeleryBeat-%%E no existe
    )
    echo.
)

echo ========================================
echo  FIX APLICADO
echo ========================================
echo.
echo Ahora reinicia los servicios para que tomen efecto:
echo   scripts\manage_celery_windows.bat dev restart
echo.
echo O manualmente:
echo   net stop ParkingCeleryBeat-Dev
echo   net stop ParkingCeleryWorker-Dev
echo   REM (esperar que mueran todos los python.exe de celery)
echo   net start ParkingCeleryWorker-Dev
echo   net start ParkingCeleryBeat-Dev
echo.
pause
