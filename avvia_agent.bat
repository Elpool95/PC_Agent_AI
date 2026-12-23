@echo off
:: Copyright (c) 2026 Elpool95 | SPDX-License-Identifier: MIT
cd /d "%~dp0"

if exist "%~dp0.venv\Scripts\pythonw.exe" (
    start "" "%~dp0.venv\Scripts\pythonw.exe" -m modules.agent_win11 %*
    exit /b 0
)

for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*" "C:\Program Files\Python3*" "C:\Python3*") do (
    if exist "%%~D\pythonw.exe" (
        start "" "%%~D\pythonw.exe" -m modules.agent_win11 %*
        exit /b 0
    )
)

where pyw >nul 2>nul
if %errorlevel%==0 (
    pyw -3 -c "import sys" >nul 2>nul
    if %errorlevel%==0 (
        start "" pyw -3 -m modules.agent_win11 %*
        exit /b 0
    )
)

for /f "delims=" %%P in ('where pythonw 2^>nul') do (
    echo "%%~P" | findstr /I "\\Microsoft\\WindowsApps\\" >nul
    if errorlevel 1 (
        start "" "%%~P" -m modules.agent_win11 %*
        exit /b 0
    )
)

echo Python non trovato nel sistema. Esegui prima install.bat o installa Python 3.10+.
pause
