@echo off
:: Copyright (c) 2026 Elpool95 | SPDX-License-Identifier: MIT
setlocal
cd /d "%~dp0"

:: Se richiesto esplicitamente --cli, usa l'interprete console
if "%~1"=="--cli" goto :run_cli

where pythonw >nul 2>nul
if %errorlevel%==0 (
    start "" pythonw -m modules.installer %*
    exit /b 0
)

where pyw >nul 2>nul
if %errorlevel%==0 (
    start "" pyw -3 -m modules.installer %*
    exit /b 0
)

:run_cli
where python >nul 2>nul
if %errorlevel%==0 (
    python -m modules.installer %*
    if %errorlevel% neq 0 pause
    exit /b %errorlevel%
)

where py >nul 2>nul
if %errorlevel%==0 (
    py -3 -m modules.installer %*
    if %errorlevel% neq 0 pause
    exit /b %errorlevel%
)

echo [ERRORE] Python 3.10+ non trovato nel sistema.
echo Scaricalo da https://www.python.org/downloads/ selezionando "Add Python to PATH".
pause
exit /b 1
