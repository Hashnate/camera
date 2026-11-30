@echo off
setlocal enabledelayedexpansion
title WorkSight Activity Agent - Installer

rem ===========================================================================
rem  One-click installer for the WorkSight Activity Agent (Windows).
rem  Run this from the folder that also contains worksight_agent.py.
rem  It needs Python 3 installed (python.org, with "Add python.exe to PATH").
rem  No admin rights required - it installs for the current user.
rem ===========================================================================

set "SERVER=https://worksight.hashnate.com"
set "INSTALL=%LOCALAPPDATA%\WorkSight"
set "SRC=%~dp0"
set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
set "VBS=%STARTUP%\WorkSight Activity Agent.vbs"

echo(
echo   WorkSight Activity Agent - installer
echo   ------------------------------------
echo   Server: %SERVER%
echo(

rem --- 1) the agent file must be next to this installer ---------------------
if not exist "%SRC%worksight_agent.py" (
  echo  ERROR: worksight_agent.py was not found next to this installer.
  echo  Put install-windows.bat and worksight_agent.py in the same folder.
  echo( & pause & exit /b 1
)

rem --- 2) find Python (pythonw = runs with no console window) ----------------
set "PYW="
for /f "delims=" %%P in ('where pythonw 2^>nul') do if not defined PYW set "PYW=%%~fP"
if not defined PYW for %%P in ("%LOCALAPPDATA%\Programs\Python\Python3*\pythonw.exe") do if exist "%%~fP" set "PYW=%%~fP"
if not defined PYW (
  echo  ERROR: Python 3 was not found.
  echo  Install it from https://www.python.org/downloads/ and tick
  echo  "Add python.exe to PATH" during setup, then run this installer again.
  echo( & pause & exit /b 1
)
set "PY=%PYW:pythonw.exe=python.exe%"
echo  Using Python: %PYW%
echo(

rem --- 3) ask for the device token ------------------------------------------
set "TOKEN="
set /p "TOKEN=Paste the device token from the dashboard: "
if "!TOKEN!"=="" ( echo  No token entered. Nothing installed. & echo( & pause & exit /b 1 )

rem --- 4) copy files and write the config -----------------------------------
if not exist "%INSTALL%" mkdir "%INSTALL%"
copy /y "%SRC%worksight_agent.py" "%INSTALL%\worksight_agent.py" >nul
set "INI=%INSTALL%\worksight-agent.ini"
> "%INI%" echo [agent]
>> "%INI%" echo server_url = %SERVER%
>> "%INI%" echo device_token = !TOKEN!
>> "%INI%" echo buffer_path = %INSTALL%\worksight-buffer.json
echo  Installed to: %INSTALL%
echo(

rem --- 5) one-time test so you know it works --------------------------------
echo  Testing - collecting one reading and sending it (takes about a minute)...
if exist "%PY%" (
  "%PY%" "%INSTALL%\worksight_agent.py" --config "%INI%" --once
) else (
  "%PYW%" "%INSTALL%\worksight_agent.py" --config "%INI%" --once
)
echo(

rem --- 6) auto-start at logon (hidden) + start now --------------------------
> "%VBS%" echo Set s = CreateObject("WScript.Shell")
>> "%VBS%" echo s.CurrentDirectory = "%INSTALL%"
>> "%VBS%" echo s.Run """%PYW%"" ""%INSTALL%\worksight_agent.py"" --config ""%INI%""", 0, False
wscript "%VBS%"

echo  Done. The agent is running now and will start automatically at logon.
echo  It is listed under Task Manager ^> Startup apps as a Windows Script.
echo  Open the dashboard Activity page to confirm this PC appears.
echo(
pause
endlocal
