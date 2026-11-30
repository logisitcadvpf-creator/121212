@echo off
echo Abriendo navegador Edge en modo kiosko...

timeout /t 5 /nobreak >nul

start msedge --kiosk "http://192.168.1.100:8000/pedestal" --edge-kiosk-type=fullscreen --no-first-run --no-default-browser-check

exit
