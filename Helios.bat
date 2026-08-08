@echo off
REM Start Helios - daemon, HUD and browser. Double-click this file.
REM Everything here is `helios up`; this exists so starting Helios does not
REM require opening a terminal and remembering a path.

cd /d "%~dp0core"

if not exist ".venv\Scripts\helios.exe" (
  echo.
  echo   Helios is not set up in this folder yet. Run:
  echo.
  echo       cd core
  echo       python -m venv .venv
  echo       .venv\Scripts\pip install -e .
  echo.
  pause
  exit /b 1
)

start "" /b ".venv\Scripts\helios.exe" up

REM The window closes on its own. Helios keeps running behind it.
exit /b 0
