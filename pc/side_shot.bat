@echo off
title side view photo
cd /d "%~dp0"
set "PY=D:\Program Files\ana\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" side_shot.py %*
if errorlevel 1 (
  echo.
  echo [FAIL] side photo failed, see message above
  pause
)
