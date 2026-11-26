@echo off
setlocal DisableDelayedExpansion
pushd "%~dp0" || exit /b 1

set "SETUP_MODE="
if not "%~2"=="" goto usage
if "%~1"=="" goto find_python
if /i not "%~1"=="--offline" goto usage
set "SETUP_MODE=--offline"

:find_python
set "PYTHON_CHECK=import sysconfig, sys; sys.exit(not (sys.version_info[:2] == (3, 12) and sysconfig.get_platform() == 'win-amd64'))"
if exist ".venv\Scripts\python.exe" goto check_environment
if exist ".venv" goto invalid_environment
if defined TRANSCRIBER_PYTHON goto configured_python
if exist ".python312\python.exe" goto bundled_python

py -3.12 -I -B -c "%PYTHON_CHECK%" >nul 2>&1
if errorlevel 1 goto path_python
py -3.12 -I -B -m venv ".venv"
goto after_creation

:path_python
python -I -B -c "%PYTHON_CHECK%" >nul 2>&1
if errorlevel 1 goto missing_python
python -I -B -m venv ".venv"
goto after_creation

:configured_python
"%TRANSCRIBER_PYTHON%" -I -B -c "%PYTHON_CHECK%" >nul 2>&1
if errorlevel 1 goto missing_python
"%TRANSCRIBER_PYTHON%" -I -B -m venv ".venv"
goto after_creation

:bundled_python
".python312\python.exe" -I -B -c "%PYTHON_CHECK%" >nul 2>&1
if errorlevel 1 goto missing_python
".python312\python.exe" -I -B -m venv ".venv"

:after_creation
if errorlevel 1 goto setup_failed

:check_environment
".venv\Scripts\python.exe" -I -B -c "%PYTHON_CHECK%" >nul 2>&1
if errorlevel 1 goto invalid_environment
".venv\Scripts\python.exe" -B "%~dp0scripts\setup_environment.py" %SETUP_MODE%
if errorlevel 1 goto setup_failed
popd
exit /b 0

:missing_python
>&2 echo Install 64-bit CPython 3.12 for Windows, or set TRANSCRIBER_PYTHON to its python.exe path.
goto setup_failed

:invalid_environment
>&2 echo The existing .venv cannot run Windows x64 Python 3.12. Rename it, then rerun setup.bat.
goto setup_failed

:usage
>&2 echo Usage: setup.bat [--offline]

:setup_failed
popd
exit /b 1
