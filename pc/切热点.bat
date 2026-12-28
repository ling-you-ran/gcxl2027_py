@echo off
chcp 65001 >nul
setlocal

rem 切到热点 Linght（需要管理员权限，脚本会自动请求）
set SSID=Linght
set PW=576981268

net session >nul 2>&1
if %errorlevel% neq 0 (
    echo 需要管理员权限，正在请求...
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)

echo === 当前无线网络 ===
netsh wlan show interfaces | findstr /i "SSID"

echo.
echo === 查找 %SSID% 的配置 ===
netsh wlan show profiles | findstr /i "%SSID%" >nul
if %errorlevel% neq 0 (
    echo 没有配置，正在创建...
    set XML=%TEMP%\_wlan_linght.xml
    > "%XML%" echo ^<?xml version="1.0"?^>
    >>"%XML%" echo ^<WLANProfile xmlns="http://www.microsoft.com/networking/WLAN/profile/v1"^>
    >>"%XML%" echo   ^<name^>%SSID%^</name^>
    >>"%XML%" echo   ^<SSIDConfig^>^<SSID^>^<name^>%SSID%^</name^>^</SSID^>^</SSIDConfig^>
    >>"%XML%" echo   ^<connectionType^>ESS^</connectionType^>
    >>"%XML%" echo   ^<connectionMode^>auto^</connectionMode^>
    >>"%XML%" echo   ^<MSM^>^<security^>
    >>"%XML%" echo     ^<authEncryption^>
    >>"%XML%" echo       ^<authentication^>WPA2PSK^</authentication^>
    >>"%XML%" echo       ^<encryption^>AES^</encryption^>
    >>"%XML%" echo       ^<useOneX^>false^</useOneX^>
    >>"%XML%" echo     ^</authEncryption^>
    >>"%XML%" echo     ^<sharedKey^>
    >>"%XML%" echo       ^<keyType^>passPhrase^</keyType^>
    >>"%XML%" echo       ^<protected^>false^</protected^>
    >>"%XML%" echo       ^<keyMaterial^>%PW%^</keyMaterial^>
    >>"%XML%" echo     ^</sharedKey^>
    >>"%XML%" echo   ^</security^>^</MSM^>
    >>"%XML%" echo ^</WLANProfile^>
    netsh wlan add profile filename="%XML%" user=all
    del "%XML%" >nul 2>&1
)

echo.
echo === 连接 %SSID% ===
netsh wlan connect name="%SSID%" ssid="%SSID%"

echo.
echo 等 12 秒后查看结果...
timeout /t 12 /nobreak >nul
netsh wlan show interfaces | findstr /i "SSID"

echo.
echo === 找板子 ===
python "%~dp0net.py" find

echo.
pause
