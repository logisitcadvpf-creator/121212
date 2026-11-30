@echo off
setlocal enabledelayedexpansion

REM Configuracion de base de datos para el proyecto Parking (Windows)
REM Reinicia la BD (DROP/CREATE) y aplica migraciones sin tocar los archivos de migracion.

echo ==================================================
echo   Configuracion de Base de Datos - Parking System
echo ==================================================
echo.

REM Leer configuracion del archivo .env si existe
set DB_USER=postgres
set DB_PASSWORD=root
set DB_HOST=localhost
set DB_PORT=5432
set DB_NAME=parking

if exist ".env" (
    echo [INFO] Leyendo configuracion desde .env...
    for /f "usebackq tokens=1,* delims==" %%a in (".env") do (
        set "LINE=%%a"
        set "VALUE=%%b"
        REM Ignorar lineas vacias y comentarios
        if not "!LINE!"=="" (
            if not "!LINE:~0,1!"=="#" (
                if "!LINE!"=="DB_USER" set "DB_USER=!VALUE!"
                if "!LINE!"=="DB_PASSWORD" set "DB_PASSWORD=!VALUE!"
                if "!LINE!"=="DB_HOST" set "DB_HOST=!VALUE!"
                if "!LINE!"=="DB_PORT" set "DB_PORT=!VALUE!"
                if "!LINE!"=="DB_NAME" set "DB_NAME=!VALUE!"
            )
        )
    )
    echo [INFO] DB_NAME=%DB_NAME%, DB_HOST=%DB_HOST%, DB_PORT=%DB_PORT%, DB_USER=%DB_USER%
) else (
    echo [AVISO] No se encontro .env, usando valores por defecto
)

echo Base de datos configurada: %DB_NAME%
echo Puerto: %DB_PORT%
echo Host: %DB_HOST%
echo.
echo Este script reiniciara la base de datos '%DB_NAME%' (DROP + CREATE)
echo.
set /p continue="Continuar? (S/N) [S]: "
if /I "%continue%"=="" set continue=S
if /I not "%continue%"=="S" (
    echo Operacion cancelada.
    exit /b 0
)

echo.
echo [1/6] Verificando PostgreSQL...
pg_isready -h %DB_HOST% -p %DB_PORT% >nul 2>&1
if %errorlevel% neq 0 (
    echo ERROR: PostgreSQL no esta corriendo en %DB_HOST%:%DB_PORT%
    echo Por favor, inicia PostgreSQL primero
    pause
    exit /b 1
)
echo OK: PostgreSQL esta corriendo en %DB_HOST%:%DB_PORT%
echo.

echo [2/6] Verificando archivo .env...
if not exist ".env" (
    echo AVISO: No se encontro .env
    if exist ".env.development.example" (
        copy .env.development.example .env >nul
        echo OK: Archivo .env creado desde .env.development.example
    ) else if exist ".env.production.example" (
        copy .env.production.example .env >nul
        echo OK: Archivo .env creado desde .env.production.example
    ) else (
        echo ERROR: No se encontro archivo .env ni archivos de ejemplo
        pause
        exit /b 1
    )
) else (
    echo OK: Archivo .env encontrado
)
echo.

echo [3/6] Verificando entorno virtual de Python...
if exist ".venv\" (
    set VENV_DIR=.venv
) else if exist "venv\" (
    set VENV_DIR=venv
) else if exist "env\" (
    set VENV_DIR=env
) else (
    echo AVISO: No se encontro entorno virtual. Creando .venv...
    python -m venv .venv
    set VENV_DIR=.venv
    echo OK: Entorno virtual creado
)
echo OK: Entorno virtual encontrado: %VENV_DIR%
echo.

echo [4/6] Activando entorno virtual e instalando dependencias...
call %VENV_DIR%\Scripts\activate.bat
where uv >nul 2>&1
if %errorlevel% equ 0 (
    echo INFO: Usando uv para instalar dependencias...
    uv pip install -r requirements.txt >nul 2>&1
) else (
    echo INFO: Usando pip para instalar dependencias...
    pip install -r requirements.txt >nul 2>&1
)
echo OK: Dependencias instaladas
echo.

echo [5/6] Reiniciando base de datos (DROP + CREATE)...
echo ADVERTENCIA: Esto eliminara la base de datos '%DB_NAME%' y todos sus datos.
set /p confirm="Escriba SI para continuar: "
if /I not "%confirm%"=="SI" (
    echo Operacion cancelada.
    goto end
)
echo.
set PGPASSWORD=%DB_PASSWORD%
call :reset_db %DB_NAME%
echo.

echo [6/8] Ejecutando migraciones (sin tocar archivos existentes)...
python manage.py migrate --noinput
if %errorlevel% neq 0 (
    echo ERROR: Error al ejecutar migraciones
    pause
    exit /b 1
)
echo OK: Migraciones aplicadas
echo.

echo [7/8] Configurando grupos y permisos del sistema...
python manage.py setup_permissions_and_groups
if %errorlevel% neq 0 (
    echo ERROR: Error al configurar permisos
    pause
    exit /b 1
)
echo OK: Grupos y permisos configurados
echo.

echo [8/8] Deseas cargar datos iniciales ^(seed^)?
echo Esto creara usuarios de prueba, grupos, permisos y dispositivos OCR.
echo.
set /p run_seed="Ejecutar seed? ^(SI/NO^) [NO]: "
if /I "%run_seed%"=="SI" (
    echo.
    echo Ejecutando seed...
    python manage.py seed
    if %errorlevel% neq 0 (
        echo ERROR: Error al ejecutar seed
        pause
        exit /b 1
    )
    echo OK: Seed ejecutado exitosamente
) else (
    echo Seed omitido. Puedes ejecutarlo manualmente con: python manage.py seed
)
echo.

echo ==================================================
echo   OK: Configuracion completada exitosamente
echo ==================================================
echo.
echo Proximos pasos:
echo 1. Iniciar servidor: python manage.py runserver
echo 2. Crear superusuario: python manage.py createsuperuser
echo.
echo Comandos adicionales:
echo - Recargar seed: python manage.py seed
echo - Ver seeders disponibles: python manage.py seed --list
echo - Iniciar listener de Redis: python manage.py listen_ocr_redis
echo.
echo Base de datos creada: %DB_NAME% en %DB_HOST%:%DB_PORT%

echo.
pause
goto end

:reset_db
set "DBNAME=%~1"
echo Configurando base de datos '%DBNAME%'...

REM Verificar si la base de datos existe
psql -h %DB_HOST% -p %DB_PORT% -U %DB_USER% -lqt 2>nul | find /i "%DBNAME%" >nul
if %errorlevel% equ 0 (
    echo [INFO] Base de datos '%DBNAME%' existe, eliminando...
    psql -h %DB_HOST% -p %DB_PORT% -U %DB_USER% -c "DROP DATABASE IF EXISTS %DBNAME%;" 2>nul
    if %errorlevel% neq 0 (
        echo ERROR: No se pudo eliminar la base %DBNAME%
        echo SUGERENCIA: Verifica que no haya conexiones activas a la base de datos
        exit /b 1
    )
) else (
    echo [INFO] Base de datos '%DBNAME%' no existe, creando nueva...
)

REM Crear la base de datos
psql -h %DB_HOST% -p %DB_PORT% -U %DB_USER% -c "CREATE DATABASE %DBNAME%;" 2>nul
if %errorlevel% neq 0 (
    echo ERROR: No se pudo crear la base %DBNAME%
    echo SUGERENCIA: Verifica la conexion a PostgreSQL y los permisos del usuario
    exit /b 1
)
echo OK: Base de datos '%DBNAME%' lista
exit /b 0

:end
endlocal
