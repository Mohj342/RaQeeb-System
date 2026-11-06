@echo off
chcp 65001 >nul
title RaQeeb - Live System Launcher
cd /d "%~dp0..\.."
set "ROOT=%CD%"

echo ============================================================
echo   RaQeeb - live system (camera -^> AI -^> server -^> dashboard)
echo ============================================================
echo   project: %ROOT%
echo.

if not exist "%ROOT%\venv\Scripts\python.exe" ( echo MISSING: venv\Scripts\python.exe  [AI venv] & pause & exit /b 1 )
if not exist "%ROOT%\venv_backend\Scripts\python.exe" ( echo MISSING: venv_backend\Scripts\python.exe  [server venv] & pause & exit /b 1 )
if not exist "%ROOT%\frontend\node_modules" ( echo MISSING: frontend\node_modules  - run: cd frontend ^&^& npm install & pause & exit /b 1 )

echo 1) On the phone: open "IP Webcam" -^> Start server. It shows an address like http://192.168.1.5:8080
echo    Phone and laptop must be on the SAME Wi-Fi.
echo.
set "CAM="
set /p CAM="   Camera address (e.g. 192.168.1.5:8080)  [Enter = last used]: "
set "BL="
set /p BL="   Demo blacklist plate GOV:PLATE to test an alert (e.g. 5:123)  [Enter = skip]: "

set "ARGS=--demo-users"
if not "%CAM%"=="" set "ARGS=%ARGS% --camera-source %CAM%"
if not "%BL%"=="" set "ARGS=%ARGS% --blacklist %BL%"

echo.
echo 2) Preparing (.env key, database, camera, users)...
"%ROOT%\venv_backend\Scripts\python.exe" "%ROOT%\tools\live_system\setup_live.py" %ARGS%
if errorlevel 1 ( echo. & echo Preparation failed - read the message above. & pause & exit /b 1 )

echo.
echo 3) Starting the server (backend) in its own window...
start "RaQeeb - Server (backend :8000)" cmd /k "cd /d "%ROOT%\backend" && "%ROOT%\venv_backend\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8000"
"%ROOT%\venv_backend\Scripts\python.exe" "%ROOT%\tools\live_system\wait_http.py" http://127.0.0.1:8000/health 40
if errorlevel 1 ( echo Server did not start - check the "RaQeeb - Server" window. & pause & exit /b 1 )

echo.
echo 4) Starting the dashboard (frontend) in its own window...
start "RaQeeb - Dashboard (frontend :5173)" cmd /k "cd /d "%ROOT%\frontend" && npm run dev"

echo.
echo 5) Starting camera + AI (edge) in its own window...
start "RaQeeb - Camera + AI (edge)" cmd /k "cd /d "%ROOT%" && "%ROOT%\venv\Scripts\python.exe" ai_engine\live\run_live.py --config tools\live_system\live_config.json"

"%ROOT%\venv_backend\Scripts\python.exe" "%ROOT%\tools\live_system\wait_http.py" http://localhost:5173 40 >nul
start "" http://localhost:5173

echo.
echo ============================================================
echo  Dashboard: http://localhost:5173
echo    security1 / DevTest123!   (live video + blacklist alerts)
echo    admin1    / DevTest123!   (live video + alerts + everything)
echo    traffic1  / DevTest123!   (plate-read feed of own zone, review panel)
echo  Stop: press q in the camera window, then close the other windows.
echo ============================================================
pause
