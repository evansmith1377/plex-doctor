@echo off
rem Double-click or run from a terminal. Extra arguments are passed through, e.g.:  plexdoctor check --deep
setlocal
where python >nul 2>nul || (echo Python 3.8+ is required: https://www.python.org/downloads/ & pause & exit /b 1)
python "%~dp0plexdoctor-run.py" %*
if "%~1"=="" pause
