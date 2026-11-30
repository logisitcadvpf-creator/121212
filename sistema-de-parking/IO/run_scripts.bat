@echo off
echo Iniciando scripts en ventanas separadas...

start "Printer Script" cmd /k "call ..\env\Scripts\activate.bat && python printer.py"

start "EXA IO GUI Script" cmd /k "call ..\env\Scripts\activate.bat && python exa_io_guif.py"

echo.
echo Scripts lanzados en ventanas separadas.
pause
