@echo off
echo Creando accesos directos en Startup para el PEDESTAL...

powershell -Command "$WshShell = New-Object -ComObject WScript.Shell; $Shortcut = $WshShell.CreateShortcut('%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\pedestal-py.lnk'); $Shortcut.TargetPath = '%~dp0start_pedestal.bat'; $Shortcut.WorkingDirectory = '%~dp0'; $Shortcut.WindowStyle = 7; $Shortcut.Save()"

powershell -Command "$WshShell = New-Object -ComObject WScript.Shell; $Shortcut = $WshShell.CreateShortcut('%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\pedestal-browser.lnk'); $Shortcut.TargetPath = '%~dp0run_browser.bat'; $Shortcut.WorkingDirectory = '%~dp0'; $Shortcut.WindowStyle = 7; $Shortcut.Save()"

echo.
echo Accesos directos creados exitosamente.
echo Ubicacion: %APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\
pause
