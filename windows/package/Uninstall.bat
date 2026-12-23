@echo off
rem Removes LoopMedic completely (Windows will ask for permission).
if not exist "%~dp0Install-LoopMedic.ps1" (
  echo.
  echo  LoopMedic's other files aren't next to this one.
  echo.
  echo  This usually means it was opened from inside the zip. Close this window, right-click
  echo  LoopMedic.zip, choose "Extract All", open the new folder and try again from there.
  echo.
  pause
  exit /b 1
)
set "LM_HERE=%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process powershell -Verb RunAs -ArgumentList ('-NoProfile -NoExit -ExecutionPolicy Bypass -File \"' + $env:LM_HERE + 'Install-LoopMedic.ps1\" -Uninstall')"
if errorlevel 1 (
  echo.
  echo  LoopMedic needs your permission to continue. Run this again and choose Yes when Windows asks.
  echo.
  pause
)
