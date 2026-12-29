@echo off
title both view photo
cd /d "%~dp0"
set "PY=D:\Program Files\ana\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" both_shot.py %*
if errorlevel 1 (
  echo.
  echo [FAIL] both photo failed, see message above
  pause
)
