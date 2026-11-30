@echo off
cd /d "%~dp0.."
set /p CAM=Camara a mirar (Enter = todas):
if "%CAM%"=="" (".venv\Scripts\python.exe" herramientas\ver_redis.py) else (".venv\Scripts\python.exe" herramientas\ver_redis.py "%CAM%")
pause
