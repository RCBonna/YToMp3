@echo off
setlocal
cd /d "%~dp0"

set "PYTHONW="

if exist "%~dp0.venv\Scripts\pythonw.exe" (
    set "PYTHONW=%~dp0.venv\Scripts\pythonw.exe"
)

if not defined PYTHONW if exist "C:\Users\%USERNAME%\AppData\Local\Python\pythoncore-3.14-64\pythonw.exe" (
    set "PYTHONW=C:\Users\%USERNAME%\AppData\Local\Python\pythoncore-3.14-64\pythonw.exe"
)

if not defined PYTHONW (
    for /f "delims=" %%I in ('where pythonw 2^>nul') do (
        echo %%I | find /I "WindowsApps" >nul
        if errorlevel 1 if not defined PYTHONW set "PYTHONW=%%I"
    )
)

if defined PYTHONW (
    start "" "%PYTHONW%" "%~dp0main.py"
) else (
    python "%~dp0main.py"
)
endlocal
