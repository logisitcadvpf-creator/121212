@echo off
REM Script para gestionar servicios de Celery en Windows
REM Soporta multiples ambientes (dev, prod)

REM Verificar parametros
if "%1"=="" goto usage
if "%2"=="" goto usage

set ENVIRONMENT=%1
set ACTION=%2

REM Validar ambiente
if not "%ENVIRONMENT%"=="dev" if not "%ENVIRONMENT%"=="prod" (
    echo ERROR: Ambiente invalido "%ENVIRONMENT%"
    echo Solo se permiten: dev o prod
    goto usage
)

REM Configurar nombres segun ambiente
if "%ENVIRONMENT%"=="dev" (
    set ENV_NAME=Desarrollo
    set SERVICE_SUFFIX=Dev
    set LOG_SUFFIX=dev
) else (
    set ENV_NAME=Produccion
    set SERVICE_SUFFIX=Prod
    set LOG_SUFFIX=prod
)

set WORKER_SERVICE=ParkingCeleryWorker-%SERVICE_SUFFIX%
set BEAT_SERVICE=ParkingCeleryBeat-%SERVICE_SUFFIX%
set LOG_DIR=logs\%LOG_SUFFIX%

REM Ejecutar accion
if "%ACTION%"=="start" goto start
if "%ACTION%"=="stop" goto stop
if "%ACTION%"=="restart" goto restart
if "%ACTION%"=="status" goto status
if "%ACTION%"=="logs" goto logs
if "%ACTION%"=="uninstall" goto uninstall
goto usage

:usage
echo ========================================
echo  GESTION DE SERVICIOS CELERY
echo ========================================
echo.
echo Uso: %0 {dev^|prod} {start^|stop^|restart^|status^|logs^|uninstall}
echo.
echo Ambientes:
echo   dev   - Desarrollo
echo   prod  - Produccion
echo.
echo Comandos:
echo   start      - Inicia servicios de Celery
echo   stop       - Detiene servicios de Celery
echo   restart    - Reinicia servicios de Celery
echo   status     - Muestra estado de servicios
echo   logs       - Abre carpeta de logs
echo   uninstall  - Desinstala servicios
echo.
echo Ejemplos:
echo   %0 dev start       - Inicia servicios de desarrollo
echo   %0 prod restart    - Reinicia servicios de produccion
echo   %0 dev logs        - Abre logs de desarrollo
echo.
pause
exit /b 1

:start
echo ========================================
echo  INICIANDO SERVICIOS CELERY
echo  Ambiente: %ENV_NAME%
echo ========================================
echo.
echo Limpiando procesos Celery huerfanos...
taskkill /F /FI "IMAGENAME eq python.exe" /FI "WINDOWTITLE eq celery*" >nul 2>nul
powershell -NoProfile -Command "Get-WmiObject Win32_Process | Where-Object { $_.Name -eq 'python.exe' -and $_.CommandLine -match 'celery' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" >nul 2>nul
echo.
echo Iniciando %WORKER_SERVICE%...
net start %WORKER_SERVICE%
if errorlevel 1 (
    echo ERROR: No se pudo iniciar %WORKER_SERVICE%
    echo Verifica que el servicio este instalado: services.msc
    echo.
    pause
    exit /b 1
)
echo.
echo Iniciando %BEAT_SERVICE%...
net start %BEAT_SERVICE%
if errorlevel 1 (
    echo ERROR: No se pudo iniciar %BEAT_SERVICE%
    echo.
    pause
    exit /b 1
)
echo.
echo [OK] Servicios iniciados
echo.
goto end

:stop
echo ========================================
echo  DETENIENDO SERVICIOS CELERY
echo  Ambiente: %ENV_NAME%
echo ========================================
echo.
echo Deteniendo %BEAT_SERVICE%...
net stop %BEAT_SERVICE%
echo.
echo Deteniendo %WORKER_SERVICE%...
net stop %WORKER_SERVICE%
echo.
echo [OK] Servicios detenidos
echo.
goto end

:restart
echo ========================================
echo  REINICIANDO SERVICIOS CELERY
echo  Ambiente: %ENV_NAME%
echo ========================================
echo.
echo Deteniendo servicios...
net stop %BEAT_SERVICE% 2>nul
net stop %WORKER_SERVICE% 2>nul
echo.
echo Esperando 3 segundos...
timeout /t 3 /nobreak >nul
echo.
echo Limpiando procesos Celery huerfanos...
powershell -NoProfile -Command "Get-WmiObject Win32_Process | Where-Object { $_.Name -eq 'python.exe' -and $_.CommandLine -match 'celery' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" >nul 2>nul
echo.
echo Iniciando servicios...
net start %WORKER_SERVICE%
if errorlevel 1 (
    echo ERROR: No se pudo iniciar %WORKER_SERVICE%
    pause
    exit /b 1
)
net start %BEAT_SERVICE%
if errorlevel 1 (
    echo ERROR: No se pudo iniciar %BEAT_SERVICE%
    pause
    exit /b 1
)
echo.
echo [OK] Servicios reiniciados
echo.
goto end

:status
echo ========================================
echo  ESTADO DE SERVICIOS CELERY
echo  Ambiente: %ENV_NAME%
echo ========================================
echo.
echo %WORKER_SERVICE%:
sc query %WORKER_SERVICE% 2>nul | findstr "STATE RUNNING STOPPED"
if errorlevel 1 (
    echo   [NO INSTALADO]
)
echo.
echo %BEAT_SERVICE%:
sc query %BEAT_SERVICE% 2>nul | findstr "STATE RUNNING STOPPED"
if errorlevel 1 (
    echo   [NO INSTALADO]
)
echo.
echo Para ver detalles completos:
echo   sc query %WORKER_SERVICE%
echo   sc query %BEAT_SERVICE%
echo.
echo O abrir Servicios de Windows: services.msc
echo   Buscar: "Parking - Celery" para ver todos los ambientes
echo.
goto end

:logs
echo ========================================
echo  LOGS DE CELERY
echo  Ambiente: %ENV_NAME%
echo ========================================
echo.
if not exist "%LOG_DIR%" (
    echo ERROR: No se encuentra el directorio de logs: %LOG_DIR%
    echo.
    echo El servicio debe haberse ejecutado al menos una vez
    echo para que se creen los archivos de log.
    echo.
    goto end
)
echo Abriendo carpeta de logs: %LOG_DIR%
start explorer %LOG_DIR%
echo.
echo Archivos de log:
echo   - celery-worker.log
echo   - celery-worker-error.log
echo   - celery-beat.log
echo   - celery-beat-error.log
echo.
goto end

:uninstall
echo ========================================
echo  DESINSTALACION DE SERVICIOS CELERY
echo  Ambiente: %ENV_NAME%
echo ========================================
echo.
echo ADVERTENCIA: Esto eliminara los servicios de Windows
echo Los servicios afectados:
echo   - %WORKER_SERVICE%
echo   - %BEAT_SERVICE%
echo.
choice /C SN /M "Continuar con la desinstalacion"
if errorlevel 2 goto end
echo.
echo Deteniendo servicios...
net stop %BEAT_SERVICE% 2>nul
net stop %WORKER_SERVICE% 2>nul
echo.
echo Desinstalando %BEAT_SERVICE%...
nssm remove %BEAT_SERVICE% confirm
if errorlevel 1 (
    echo ADVERTENCIA: Error al desinstalar %BEAT_SERVICE%
    echo Puede que ya no exista
)
echo.
echo Desinstalando %WORKER_SERVICE%...
nssm remove %WORKER_SERVICE% confirm
if errorlevel 1 (
    echo ADVERTENCIA: Error al desinstalar %WORKER_SERVICE%
    echo Puede que ya no exista
)
echo.
echo [OK] Servicios desinstalados
echo.
echo Los archivos de log NO fueron eliminados: %LOG_DIR%
echo.
goto end

:end
pause
exit /b 0
