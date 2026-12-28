@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PY=python"
where python >nul 2>nul
if errorlevel 1 set "PY=py"
echo.
echo   智能分拣 · 单件
echo   会先回原点，然后只做一件。机器会动！
echo.
choice /C YN /M "开始"
if errorlevel 2 goto :eof
"%PY%" run_flow.py once --send --home %*
echo.
pause
