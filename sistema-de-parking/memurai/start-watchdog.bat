@echo off
title Memurai Watchdog

echo ============================================
echo   Memurai Watchdog iniciado
echo   %DATE% %TIME%
echo ============================================

set SCRIPT_DIR=%~dp0

powershell.exe ^
 -NoProfile ^
 -ExecutionPolicy Bypass ^
 -File "%SCRIPT_DIR%memurai-watchdog.ps1"

exit /b 0
