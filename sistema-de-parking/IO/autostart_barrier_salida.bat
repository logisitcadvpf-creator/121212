@echo off
REM ============================================
REM AUTOSTART - Barrier Listener Salida
REM ============================================
REM
REM Este script debe copiarse a la carpeta de Startup de Windows:
REM   shell:startup
REM   o
REM   C:\Users\{usuario}\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Startup
REM
REM Tambien puede crear un acceso directo a este archivo en esa carpeta.
REM
REM IMPORTANTE: Ajustar la ruta IO_PATH segun donde este instalado el proyecto
REM

REM ============================================
REM CONFIGURAR RUTA DEL PROYECTO
REM ============================================
set IO_PATH=C:\Users\rotte\io

REM ============================================
REM NO MODIFICAR DEBAJO DE ESTA LINEA
REM ============================================

REM Esperar 10 segundos para que Windows termine de iniciar
timeout /t 10 /nobreak > nul

REM Cambiar al directorio del proyecto
cd /d "%IO_PATH%"

REM Verificar que existe el archivo
if not exist "barrier_listener.py" (
    echo ERROR: No se encontro barrier_listener.py en %IO_PATH%
    echo Verificar la ruta IO_PATH en este archivo
    pause
    exit /b 1
)

REM Iniciar minimizado
start /min "Barrier Listener Salida" python barrier_listener.py

REM Log de inicio (opcional)
echo [%date% %time%] Barrier Listener Salida iniciado >> "%IO_PATH%\autostart.log"
