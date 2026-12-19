@echo off
setlocal EnableDelayedExpansion
title Novabot Desktop
cd /d "%~dp0"

set "VENV=%~dp0.venv"
set "PY=%VENV%\Scripts\python.exe"
set "PYW=%VENV%\Scripts\pythonw.exe"
set "READY=%VENV%\.novabot-ready"
set "MIRROR=https://pypi.tuna.tsinghua.edu.cn/simple"
rem Prefer dedicated desktop venv (Python 3.12 + working pywebview/clr) if present.
if exist "%~dp0.venv-desktop\Scripts\pythonw.exe" (
    "%~dp0.venv-desktop\Scripts\python.exe" -c "import webview, clr" >nul 2>nul
    if not errorlevel 1 set "PYW=%~dp0.venv-desktop\Scripts\pythonw.exe"
)
if /i "%PYW%"=="%VENV%\Scripts\pythonw.exe" if exist "%LOCALAPPDATA%\Novabot\desktop-venv\Scripts\pythonw.exe" (
    "%LOCALAPPDATA%\Novabot\desktop-venv\Scripts\python.exe" -c "import webview, clr" >nul 2>nul
    if not errorlevel 1 set "PYW=%LOCALAPPDATA%\Novabot\desktop-venv\Scripts\pythonw.exe"
)

if exist "%PY%" if exist "%READY%" goto ensure_cfg

if exist "%VENV%" (
    if not exist "%PY%" (
        echo [warn] .venv looks incomplete, recreating ...
        rmdir /s /q "%VENV%"
    )
)

if not exist "%VENV%" (
    call :find_python
    if "!SYS_PY!"=="" (
        echo [setup] Python 3.11+ not found. Trying automatic install via winget ...
        where winget >nul 2>nul
        if not errorlevel 1 (
            winget install --id Python.Python.3.12 -e --source winget --accept-package-agreements --accept-source-agreements
            call :find_python
        )
    )
    if "!SYS_PY!"=="" (
        echo [error] Could not find or install Python 3.11+.
        echo Please install Python 3.11+ from https://www.python.org/ and add it to PATH.
        echo Or see INSTALL.md / AGENT_INSTALL.md for AI-assisted installation.
        pause
        exit /b 1
    )
    echo [setup] Creating virtual environment .venv using !SYS_PY! ...
    "!SYS_PY!" -m venv "%VENV%"
    if not exist "%PY%" (
        echo [error] Failed to create .venv.
        pause
        exit /b 1
    )
)

"%PY%" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"
if errorlevel 1 (
    echo [error] Python 3.11+ is required. Delete .venv, install Python 3.11+, and run again.
    pause
    exit /b 1
)

echo [setup] Installing Novabot dependencies, first run may take 1-3 minutes ...
"%PY%" -m pip install --disable-pip-version-check --upgrade pip >nul 2>nul
"%PY%" -m pip install --disable-pip-version-check -e .
if errorlevel 1 (
    echo [setup] Default PyPI failed, retrying with Tsinghua mirror ...
    "%PY%" -m pip install --disable-pip-version-check -i "%MIRROR%" --trusted-host pypi.tuna.tsinghua.edu.cn -e .
)
if errorlevel 1 (
    "%PY%" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 14) else 1)"
    if not errorlevel 1 (
        where winget >nul 2>nul
        if not errorlevel 1 (
            echo [setup] Dependency install failed on Python 3.14+. Installing recommended Python 3.12 via winget ...
            winget install --id Python.Python.3.12 -e --source winget --accept-package-agreements --accept-source-agreements
            rmdir /s /q "%VENV%"
            call :find_python
            if not "!SYS_PY!"=="" (
                echo [setup] Recreating .venv using !SYS_PY! ...
                "!SYS_PY!" -m venv "%VENV%"
                "%PY%" -m pip install --disable-pip-version-check --upgrade pip >nul 2>nul
                "%PY%" -m pip install --disable-pip-version-check -i "%MIRROR%" --trusted-host pypi.tuna.tsinghua.edu.cn -e .
            )
        )
    )
)
if errorlevel 1 (
    echo [error] Dependency install failed. Check your network and try again.
    pause
    exit /b 1
)

"%PY%" scripts\setup_env.py --check
> "%READY%" echo ready

:ensure_cfg
if not exist "%~dp0config\local.toml" (
    if exist "%~dp0config\default.toml" (
        copy /y "%~dp0config\default.toml" "%~dp0config\local.toml" >nul
        echo [setup] Created config\local.toml from config\default.toml
    )
)

:launch
if "%NOVABOT_BAT_DRYRUN%"=="1" (
    echo [dryrun] PY=%PY%
    echo [dryrun] PYW=%PYW%
    exit /b 0
)
echo [start] Launching Novabot ...
if exist "%PYW%" (
    start "" "%PYW%" "%~dp0desktop.py"
) else (
    start "" "%PY%" "%~dp0desktop.py"
)
exit /b 0

:find_python
set "SYS_PY="
where py >nul 2>nul
if not errorlevel 1 (
    for %%V in (3.12 3.13 3.11) do (
        if "!SYS_PY!"=="" (
            for /f "delims=" %%I in ('py -%%V -c "import sys; print(sys.executable)" 2^>nul') do (
                if not "%%I"=="" set "SYS_PY=%%I"
            )
        )
    )
)
if not "!SYS_PY!"=="" exit /b 0
for %%V in (312 313 311) do (
    if "!SYS_PY!"=="" if exist "%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe" (
        set "SYS_PY=%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe"
    )
    if "!SYS_PY!"=="" if exist "C:\Program Files\Python%%V\python.exe" (
        set "SYS_PY=C:\Program Files\Python%%V\python.exe"
    )
)
if not "!SYS_PY!"=="" exit /b 0
for /d %%D in ("%APPDATA%\uv\python\cpython-3.12*" "%APPDATA%\uv\python\cpython-3.13*" "%APPDATA%\uv\python\cpython-3.11*") do (
    if "!SYS_PY!"=="" if exist "%%D\python.exe" set "SYS_PY=%%D\python.exe"
)
if not "!SYS_PY!"=="" exit /b 0
where py >nul 2>nul
if not errorlevel 1 (
    for /f "delims=" %%I in ('py -3 -c "import sys; print(sys.executable if sys.version_info >= (3, 11) else '')" 2^>nul') do (
        if not "%%I"=="" set "SYS_PY=%%I"
    )
)
if not "!SYS_PY!"=="" exit /b 0
where python >nul 2>nul
if not errorlevel 1 (
    for /f "delims=" %%I in ('python -c "import sys; print(sys.executable if sys.version_info >= (3, 11) else '')" 2^>nul') do (
        if not "%%I"=="" set "SYS_PY=%%I"
    )
)
exit /b 0
