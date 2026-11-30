@echo off
REM ============================================================
REM   Test del pedestal: Redis + Arduino + impresora.
REM   Lo que no tenga datos lo saltea avisando (no frena).
REM ============================================================
cd /d %~dp0
title Test del pedestal

if exist ".\.venv\Scripts\activate.bat" (
    call ".\.venv\Scripts\activate.bat"
) else if exist ".\env\Scripts\activate.bat" (
    call ".\env\Scripts\activate.bat"
) else (
    echo [AVISO] No se encontro .venv ni env. Se usara el Python del sistema.
)

python test_pedestal.py
