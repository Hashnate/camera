@echo off
setlocal
title WorkSight Activity Agent - Uninstall

rem Removes the agent from this PC. Does NOT remove the device from the
rem dashboard - do that under Activity > Office PCs if the PC is being retired.

set "INSTALL=%LOCALAPPDATA%\WorkSight"
set "VBS=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\WorkSight Activity Agent.vbs"

echo(
echo  Stopping and removing the WorkSight Activity Agent...

rem Stop the running agent (pythonw running our script). This targets python
rem processes; if other Python apps run on this PC, close them first.
taskkill /f /im pythonw.exe >nul 2>nul

if exist "%VBS%" del /q "%VBS%" && echo  - removed startup entry
if exist "%INSTALL%" rmdir /s /q "%INSTALL%" && echo  - removed %INSTALL%

echo  Done. If retiring this PC, also remove its device in the dashboard
echo  (Activity ^> Office PCs ^> Remove) so its token stops working.
echo(
pause
endlocal
