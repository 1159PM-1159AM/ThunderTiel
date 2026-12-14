@echo off
rem Double-click to build and publish a ThunderTiel release (see RELEASE.md in this folder).
rem Extra arguments are passed through, e.g.  release.bat --version 1.1.0
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY where python >nul 2>nul && set "PY=python"
if not defined PY (
  for /d %%B in ("%ProgramFiles%\Blender Foundation\Blender *") do (
    for /d %%V in ("%%B\*") do if exist "%%V\python\bin\python.exe" set "PY="%%V\python\bin\python.exe""
  )
)
if not defined PY (
  echo Python not found. Install Python 3 or Blender.
  pause
  exit /b 1
)
%PY% "%~dp0release.py" %*
echo.
pause
