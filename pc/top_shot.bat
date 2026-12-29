@echo off
title top view photo
cd /d "%~dp0"
set "PY=D:\Program Files\ana\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" top_shot.py %*
if errorlevel 1 (
  echo.
  echo [FAIL] top photo failed, see message above
  pause
)
