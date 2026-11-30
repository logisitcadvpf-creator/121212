@echo off
REM Script para instalar Celery como servicios de Windows
REM Soporta multiples ambientes (dev, prod)
REM Requiere NSSM (Non-Sucking Service Manager)

REM Verificar si se especifico un ambiente
if "%1"=="" (
    echo.
    echo ERROR: Debes especificar el ambiente
    echo.
    echo Uso: %0 {dev^|prod}
    echo.
    echo Ejemplos:
    echo   %0 dev   - Instala servicios para DESARROLLO
    echo   %0 prod  - Instala servicios para PRODUCCION
    echo.
    pause
    exit /b 1
)

set ENVIRONMENT=%1

REM Validar ambiente
if not "%ENVIRONMENT%"=="dev" if not "%ENVIRONMENT%"=="prod" (
    echo.
    echo ERROR: Ambiente invalido "%ENVIRONMENT%"
    echo Solo se permiten: dev o prod
    echo.
    pause
    exit /b 1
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

echo ========================================
echo  INSTALACION DE SERVICIOS CELERY
echo  Ambiente: %ENV_NAME% (%ENVIRONMENT%)
echo ========================================
echo.

REM Verificar que estamos en el directorio correcto
if not exist "manage.py" (
    echo ERROR: Ejecuta este script desde el directorio raiz del proyecto
    pause
    exit /b 1
)

REM Detectar virtualenv (busca en .venv, env, venv)
set VENV_DIR=
if exist ".venv\Scripts\activate.bat" set VENV_DIR=.venv
if exist "env\Scripts\activate.bat" set VENV_DIR=env
if exist "venv\Scripts\activate.bat" set VENV_DIR=venv

if "%VENV_DIR%"=="" (
    echo ERROR: No se encuentra el virtualenv
    echo.
    echo Buscado en:
    echo   - .venv\Scripts\
    echo   - env\Scripts\
    echo   - venv\Scripts\
    echo.
    echo Por favor crea un virtualenv o especifica la ruta correcta
    pause
    exit /b 1
)

echo [OK] Virtualenv encontrado: %VENV_DIR%
echo.

REM Verificar NSSM
where nssm >nul 2>nul
if errorlevel 1 (
    echo.
    echo ERROR: NSSM no esta instalado
    echo.
    echo Descarga NSSM desde: https://nssm.cc/download
    echo.
    echo Pasos:
    echo   1. Descargar nssm-2.24.zip
    echo   2. Extraer nssm.exe de win64 o win32 segun tu sistema
    echo   3. Copiar nssm.exe a C:\Windows\System32\
    echo.
    echo O instalar con Chocolatey: choco install nssm
    echo.
    pause
    exit /b 1
)

echo [OK] NSSM encontrado
echo.

REM Obtener ruta absoluta del proyecto
set PROJECT_DIR=%CD%
set VENV_PYTHON=%PROJECT_DIR%\%VENV_DIR%\Scripts\python.exe
set VENV_CELERY=%PROJECT_DIR%\%VENV_DIR%\Scripts\celery.exe
set LOG_DIR=%PROJECT_DIR%\logs\%LOG_SUFFIX%

echo Configuracion:
echo   Ambiente: %ENV_NAME%
echo   Proyecto: %PROJECT_DIR%
echo   Python: %VENV_PYTHON%
echo   Celery: %VENV_CELERY%
echo   Logs: %LOG_DIR%
echo   Servicio Worker: %WORKER_SERVICE%
echo   Servicio Beat: %BEAT_SERVICE%
echo.

REM Verificar que celery existe
if not exist "%VENV_CELERY%" (
    echo ERROR: Celery no encontrado en %VENV_CELERY%
    echo Instala las dependencias: pip install -r requirements.txt
    pause
    exit /b 1
)

echo.
echo IMPORTANTE: Este script creara servicios de Windows.
echo Si ya existen servicios con estos nombres, seran sobrescritos.
echo.
pause
echo.

REM Crear directorio de logs si no existe
if not exist "%LOG_DIR%" (
    echo Creando directorio de logs: %LOG_DIR%
    mkdir "%LOG_DIR%"
)

REM Instalar servicio Celery Worker
REM Usamos python.exe directamente (no celery.exe) para que NSSM gestione el
REM proceso Python y AppKillProcessTree pueda matar todo el arbol al detener.
echo [1/4] Instalando servicio: %WORKER_SERVICE%
nssm install %WORKER_SERVICE% "%VENV_PYTHON%" "-u" "-m" "celery" "-A" "core" "worker" "--loglevel=info" "--pool=solo" 2>nul
nssm set %WORKER_SERVICE% AppDirectory "%PROJECT_DIR%"
nssm set %WORKER_SERVICE% DisplayName "Parking - Celery Worker (%ENV_NAME%)"
nssm set %WORKER_SERVICE% Description "Worker de Celery para sistema de parking - Ambiente: %ENV_NAME%"
nssm set %WORKER_SERVICE% Start SERVICE_AUTO_START
nssm set %WORKER_SERVICE% AppStdout "%LOG_DIR%\celery-worker.log"
nssm set %WORKER_SERVICE% AppStderr "%LOG_DIR%\celery-worker-error.log"
nssm set %WORKER_SERVICE% AppRotateFiles 1
nssm set %WORKER_SERVICE% AppRotateBytes 10485760
REM Matar todo el arbol de procesos al detener el servicio
nssm set %WORKER_SERVICE% AppKillProcessTree 1
REM Dar tiempo a Celery para shutdown graceful antes de forzar kill
nssm set %WORKER_SERVICE% AppStopMethodConsole 5000
nssm set %WORKER_SERVICE% AppStopMethodWindow 3000
nssm set %WORKER_SERVICE% AppStopMethodThreads 3000
REM Esperar 5s entre reinicios automaticos para evitar acumulacion por crash loop
nssm set %WORKER_SERVICE% AppThrottle 5000
nssm set %WORKER_SERVICE% AppRestartDelay 5000
echo [OK] Servicio %WORKER_SERVICE% instalado
echo.

REM Instalar servicio Celery Beat
echo [2/4] Instalando servicio: %BEAT_SERVICE%
nssm install %BEAT_SERVICE% "%VENV_PYTHON%" "-u" "-m" "celery" "-A" "core" "beat" "--loglevel=info" "--scheduler" "django_celery_beat.schedulers:DatabaseScheduler" 2>nul
nssm set %BEAT_SERVICE% AppDirectory "%PROJECT_DIR%"
nssm set %BEAT_SERVICE% DisplayName "Parking - Celery Beat (%ENV_NAME%)"
nssm set %BEAT_SERVICE% Description "Scheduler de Celery para tareas programadas - Ambiente: %ENV_NAME%"
nssm set %BEAT_SERVICE% Start SERVICE_AUTO_START
nssm set %BEAT_SERVICE% AppStdout "%LOG_DIR%\celery-beat.log"
nssm set %BEAT_SERVICE% AppStderr "%LOG_DIR%\celery-beat-error.log"
nssm set %BEAT_SERVICE% AppRotateFiles 1
nssm set %BEAT_SERVICE% AppRotateBytes 10485760
nssm set %BEAT_SERVICE% AppKillProcessTree 1
nssm set %BEAT_SERVICE% AppStopMethodConsole 5000
nssm set %BEAT_SERVICE% AppStopMethodWindow 3000
nssm set %BEAT_SERVICE% AppStopMethodThreads 3000
nssm set %BEAT_SERVICE% AppThrottle 5000
nssm set %BEAT_SERVICE% AppRestartDelay 5000
echo [OK] Servicio %BEAT_SERVICE% instalado
echo.

REM Configurar dependencias (asumiendo que Redis/Memurai ya esta instalado)
echo [3/4] Configurando dependencias de servicios...
REM Nota: Cambiar "Redis" por el nombre real del servicio Redis/Memurai si es diferente
nssm set %WORKER_SERVICE% DependOnService Redis 2>nul
if errorlevel 1 (
    echo ADVERTENCIA: No se pudo configurar dependencia de Redis
    echo Asegurate de que Redis este corriendo antes de iniciar los servicios
)
nssm set %BEAT_SERVICE% DependOnService %WORKER_SERVICE%
echo [OK] Dependencias configuradas
echo.

echo [4/4] Resumen de instalacion...
echo.

echo ========================================
echo  INSTALACION COMPLETADA
echo ========================================
echo.
echo Servicios instalados para ambiente: %ENV_NAME%
echo   1. %WORKER_SERVICE%
echo   2. %BEAT_SERVICE%
echo.
echo Los servicios estan configurados para:
echo   - Iniciar automaticamente con Windows
echo   - Rotar logs automaticamente (max 10 MB)
echo.
echo Logs en: %LOG_DIR%
echo.
echo Para iniciar los servicios:
echo   scripts\manage_celery_windows.bat %ENVIRONMENT% start
echo.
echo O manualmente:
echo   net start %WORKER_SERVICE%
echo   net start %BEAT_SERVICE%
echo.
echo O desde Servicios de Windows (services.msc)
echo.
echo IMPORTANTE: Asegurate de que Redis este corriendo primero
echo.
pause
