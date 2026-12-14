@echo off
rem Double-click to build the portable "Update Release.exe" (window version of release.bat)
rem into this @tools folder. The .exe runs without Python. Rebuild after changing the release scripts.
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PY="
py -3 -c "import tkinter" >nul 2>nul && set "PY=py -3"
if not defined PY python -c "import tkinter" >nul 2>nul && set "PY=python"
if not defined PY (
  echo ไม่พบ Python ที่ใช้ได้ ติดตั้ง Python 3 จาก https://www.python.org/downloads/
  echo ^(ตอนติดตั้งติ๊ก "Add python.exe to PATH"^) แล้วดับเบิลคลิกไฟล์นี้อีกครั้ง
  pause
  exit /b 1
)
%PY% "%~dp0build_exe.py"
echo.
pause
