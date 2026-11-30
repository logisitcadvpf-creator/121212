@echo off
echo Creando acceso directo en Startup para CAJA PARKING...

powershell -Command "$WshShell = New-Object -ComObject WScript.Shell; $Shortcut = $WshShell.CreateShortcut('%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\caja-parking.lnk'); $Shortcut.TargetPath = '%~dp0run_startup.bat'; $Shortcut.WorkingDirectory = '%~dp0'; $Shortcut.WindowStyle = 7; $Shortcut.Save()"

echo.
echo Acceso directo creado exitosamente.
echo Ubicacion: %APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\caja-parking.lnk
pause
