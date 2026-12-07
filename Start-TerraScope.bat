@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -NonInteractive -Command "$port = New-Object Net.Sockets.TcpClient; try { $port.Connect('127.0.0.1',8000) } catch { exit 0 } finally { $port.Dispose() }; try { $health = Invoke-RestMethod 'http://127.0.0.1:8000/api/health' -TimeoutSec 3; if ($null -ne $health.available_models) { exit 10 } } catch {}; exit 11"
if errorlevel 11 goto port_busy
if errorlevel 10 (
  echo TerraScope is already running on port 8000.
  start "" "http://127.0.0.1:8000/"
  exit /b 0
)
if not exist ".venv\Scripts\python.exe" (
  echo Creating the TerraScope Python environment...
  where py >nul 2>nul
  if errorlevel 1 (
    python -m venv .venv
  ) else (
    py -3 -m venv .venv
  )
  if not exist ".venv\Scripts\python.exe" goto setup_failed
)
".venv\Scripts\python.exe" -c "import fastapi, uvicorn, multipart, PIL, pyproj, rasterio, torch, torchvision, timm, psutil, argon2, reportlab" >nul 2>nul
if errorlevel 1 (
  echo Installing TerraScope dependencies. This may take several minutes...
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 goto setup_failed
)
if not defined TERRASCOPE_MYSQL_CONFIG if exist "%LOCALAPPDATA%\TerraScope MySQL\enabled" (
  set "TERRASCOPE_MYSQL_CONFIG=%LOCALAPPDATA%\TerraScope MySQL\connection.json"
)
if defined TERRASCOPE_MYSQL_CONFIG (
  ".venv\Scripts\python.exe" -c "import pymysql, sqlglot" >nul 2>nul
  if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install -r requirements-mysql.txt
    if errorlevel 1 goto setup_failed
  )
  powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "deployment\windows\Start-MySQL.ps1" -Config "%TERRASCOPE_MYSQL_CONFIG%"
  if errorlevel 1 goto setup_failed
)
if defined TERRASCOPE_EE_PROJECT (
  ".venv\Scripts\python.exe" -c "import ee, truststore" >nul 2>nul
  if errorlevel 1 (
    echo Installing the Earth Engine client for map-based analysis...
    ".venv\Scripts\python.exe" -m pip install -r requirements-earth-engine.txt
    if errorlevel 1 echo Earth Engine setup failed. Manual image upload is still available.
  )
)
".venv\Scripts\python.exe" -c "import inspect, shapely, scipy, openpyxl, docx, defusedxml; assert 'interleaved' in inspect.signature(shapely.transform).parameters" >nul 2>nul
if errorlevel 1 (
  echo Installing Dataset Studio dependencies...
  ".venv\Scripts\python.exe" -m pip install -r requirements-studio.txt
  if errorlevel 1 echo Dataset Studio setup failed. Existing satellite analysis is still available.
)
echo Starting TerraScope AI. Keep this window open while using the app.
echo When startup completes, open http://127.0.0.1:8000 in your browser.
if not exist "models\terrascope_v3_selected.pth" echo The default Philippine model file is missing. See README.md for the checkpoint location.
".venv\Scripts\python.exe" -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
pause
exit /b

:port_busy
echo Port 8000 is in use, but did not respond as TerraScope. Close the other service or change TerraScope's port, then try again.
pause
exit /b 1

:setup_failed
echo Setup failed. Check that Python and an internet connection are available.
echo See README.md for manual setup.
pause
exit /b 1
