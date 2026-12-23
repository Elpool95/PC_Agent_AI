@echo off
:: Copyright (c) 2026 Elpool95 | SPDX-License-Identifier: MIT
setlocal EnableExtensions
cd /d "%~dp0"

set "USE_CLI=0"
if /I "%~1"=="--cli" set "USE_CLI=1"

call :detect_python
if defined PY_GUI goto :launch_installer
if defined PY_CLI goto :launch_installer

echo.
echo [INFO] Python 3.10+ non rilevato nel sistema.
echo [INFO] Avvio download e installazione automatica dell'ultima versione ufficiale di Python (con Add Python to PATH)...
echo.

powershell -NoProfile -ExecutionPolicy Bypass -Command "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; $ProgressPreference = 'SilentlyContinue'; try { $rels = Invoke-RestMethod -Uri 'https://www.python.org/api/v2/downloads/release/?is_published=true&pre_release=false&version=3' -TimeoutSec 25 -Headers @{ 'User-Agent' = 'PC_Agent_AI_Installer' }; $cands = @($rels | Where-Object { $_.is_published -and -not $_.pre_release -and $_.name -match '^Python (\d+\.\d+\.\d+)$' }); $sel = $cands | Where-Object { $_.is_latest } | Sort-Object { [version]($_.name -replace '^Python ', '') } -Descending | Select-Object -First 1; if (-not $sel) { $sel = $cands | Sort-Object { [version]($_.name -replace '^Python ', '') } -Descending | Select-Object -First 1 }; if (-not $sel) { throw 'Nessuna release Python 3 trovata.' }; $ver = ($sel.name -replace '^Python ', '').Trim(); $arch = if ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64') { 'arm64' } else { 'amd64' }; $url = 'https://www.python.org/ftp/python/' + $ver + '/python-' + $ver + '-' + $arch + '.exe'; if ($url -notmatch '^https://www\.python\.org/ftp/python/[0-9.]+/python-[0-9.]+-(amd64|arm64)\.exe$') { throw 'URL installer Python non valido.' }; $tmp = Join-Path $env:TEMP ('python-' + $ver + '-installer.exe'); Write-Host ('Download Python ' + $ver + ' (' + $arch + ') da ' + $url + '...'); Invoke-WebRequest -Uri $url -OutFile $tmp -TimeoutSec 120; Write-Host 'Installazione di Python in corso (PrependPath=1)...'; $proc = Start-Process -FilePath $tmp -ArgumentList '/passive','PrependPath=1','Include_pip=1','Include_tcltk=1','Include_test=0' -Wait -PassThru; Remove-Item $tmp -Force -ErrorAction SilentlyContinue; if ($proc.ExitCode -ne 0) { exit $proc.ExitCode } } catch { Write-Warning ('Download diretto da python.org non riuscito: ' + $_); if (Get-Command winget -ErrorAction SilentlyContinue) { Write-Host 'Tentativo installazione tramite winget (Python.Python.3.13)...'; winget install -e --id Python.Python.3.13 --accept-package-agreements --accept-source-agreements; exit $LASTEXITCODE } else { Write-Error $_; exit 1 } }"

if errorlevel 1 (
    echo.
    echo [ERRORE] Installazione automatica di Python non riuscita.
    echo Scarica manualmente l'ultima versione da https://www.python.org/downloads/windows/ selezionando "Add Python to PATH".
    pause
    exit /b 1
)

for /f "usebackq delims=" %%P in (`powershell -NoProfile -Command "[Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User')"`) do set "PATH=%%P"
call :detect_python
if defined PY_GUI goto :launch_installer
if defined PY_CLI goto :launch_installer

echo [ERRORE] Python installato ma non ancora rilevabile nel PATH corrente. Chiudi e riapri install.bat.
pause
exit /b 1

:launch_installer
if "%USE_CLI%"=="1" goto :launch_cli
if defined PY_GUI (
    start "" %PY_GUI% -m modules.installer %*
    exit /b 0
)

:launch_cli
if defined PY_CLI (
    %PY_CLI% -m modules.installer %*
    if errorlevel 1 pause
    exit /b %errorlevel%
)
echo [ERRORE] Impossibile avviare l'installer Python.
pause
exit /b 1

:detect_python
set "PY_GUI="
set "PY_CLI="

:: 1. Controlla prima le cartelle di installazione standard (evita lo stub Microsoft Store in WindowsApps)
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*" "C:\Program Files\Python3*" "C:\Python3*") do (
    if not defined PY_CLI if exist "%%~D\python.exe" (
        "%%~D\python.exe" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
        if not errorlevel 1 set PY_CLI="%%~D\python.exe"
    )
    if not defined PY_GUI if exist "%%~D\pythonw.exe" (
        "%%~D\pythonw.exe" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
        if not errorlevel 1 set PY_GUI="%%~D\pythonw.exe"
    )
)
if defined PY_GUI exit /b 0
if defined PY_CLI exit /b 0

:: 2. Controlla il Python Launcher ufficiale (py / pyw)
where pyw >nul 2>nul
if %errorlevel%==0 (
    pyw -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
    if %errorlevel%==0 set "PY_GUI=pyw -3"
)
where py >nul 2>nul
if %errorlevel%==0 (
    py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
    if %errorlevel%==0 set "PY_CLI=py -3"
)
if defined PY_GUI exit /b 0
if defined PY_CLI exit /b 0

:: 3. Controlla il PATH ignorando esplicitamente gli alias Microsoft Store (WindowsApps)
for /f "delims=" %%P in ('where pythonw 2^>nul') do (
    if not defined PY_GUI (
        echo "%%~P" | findstr /I "\\Microsoft\\WindowsApps\\" >nul
        if errorlevel 1 (
            "%%~P" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
            if not errorlevel 1 set PY_GUI="%%~P"
        )
    )
)
for /f "delims=" %%P in ('where python 2^>nul') do (
    if not defined PY_CLI (
        echo "%%~P" | findstr /I "\\Microsoft\\WindowsApps\\" >nul
        if errorlevel 1 (
            "%%~P" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
            if not errorlevel 1 set PY_CLI="%%~P"
        )
    )
)
exit /b 0
