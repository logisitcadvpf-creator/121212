@echo off
echo ================================================
echo   INSTALADOR - CLIENTE DE IMPRESION
echo ================================================
echo.
echo Instalando dependencias necesarias...
echo.

pip install redis pywin32

echo.
echo ================================================
echo   Instalacion completada
echo ================================================
echo.
echo Ahora puedes ejecutar: run_printer_client.bat
echo.
pause
