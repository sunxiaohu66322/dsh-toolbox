@echo off
setlocal EnableExtensions
title Publish Helper 9199

set "HERE=%~dp0"
set "PY=F:\pyenvs\douyin\Scripts\pythonw.exe"
if not exist "%PY%" set "PY=pythonw.exe"

echo.
echo ============================================
echo   Publish Helper  (127.0.0.1:9199)
echo ============================================
echo.

rem --- already listening? ---
netstat -ano | findstr /R /C:"127.0.0.1:9199 .*LISTENING" >nul
if not errorlevel 1 goto ALREADY

echo [..] Not running. Starting it now...
start "" "%PY%" "%HERE%发布助手.py"

rem wait up to 20s for the port to come up
set /a TRY=0
:WAIT
set /a TRY+=1
>nul timeout /t 1 /nobreak 2>nul || >nul ping -n 2 127.0.0.1
netstat -ano | findstr /R /C:"127.0.0.1:9199 .*LISTENING" >nul
if not errorlevel 1 goto STARTED
if %TRY% LSS 20 goto WAIT
echo [ER] Start timed out after 20s.
echo      Check log:  "%HERE%logs\发布助手.log"
echo.
pause
exit /b 1

:STARTED
echo [OK] Started. Port 9199 is listening.
goto VERIFY

:ALREADY
echo [OK] Already running - nothing to do.
echo      (This window did nothing on purpose: 9199 was already alive.)

:VERIFY
echo.
echo [..] Self-check...
curl -s -m 6 --noproxy "*" "http://127.0.0.1:9199/api/ping"
echo.
echo.
echo   Ping    : http://127.0.0.1:9199/api/ping
echo   Ports   : http://127.0.0.1:9199/api/ports
echo   Nav 9180: http://127.0.0.1:9180/health
echo.
echo Opening the self-check page in your browser...
start "" "http://127.0.0.1:9199/api/ping"
echo.
echo This window closes in 8 seconds.
timeout /t 8 >nul 2>nul || ping -n 9 127.0.0.1 >nul
exit /b 0