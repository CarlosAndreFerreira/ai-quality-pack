@echo off
setlocal
set "ROOT=%~dp0.."
rem The guard blocks each call when this script fails (no Python, or an old one). A project that does not use the pack must not notice that.
set "PROJECT=%CLAUDE_PROJECT_DIR%"
if not defined PROJECT set "PROJECT=."
if "%~1"=="guard" if not exist "%PROJECT%\.agent-memory\" exit /b 0
rem A name on PATH is not sufficient: on Windows, python3 or python can be the Microsoft Store alias.
call python3 -c "import sys" >nul 2>nul
if not errorlevel 1 goto :use_python3
call python -c "import sys" >nul 2>nul
if not errorlevel 1 goto :use_python
call py -3 -c "import sys" >nul 2>nul
if not errorlevel 1 goto :use_py
echo aqp-hook: no python3, python or py on PATH that runs 1>&2
exit /b 1

:use_python3
python3 "%ROOT%\hooks\aqp_hook.py" %*
exit /b %errorlevel%

:use_python
python "%ROOT%\hooks\aqp_hook.py" %*
exit /b %errorlevel%

:use_py
py -3 "%ROOT%\hooks\aqp_hook.py" %*
exit /b %errorlevel%
