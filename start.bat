@echo off
setlocal DisableDelayedExpansion
pushd "%~dp0" || exit /b 1

if not exist ".venv\Scripts\python.exe" (
    >&2 echo The local Python environment is missing. Run setup.bat first.
    popd
    exit /b 1
)

echo Starting Video Transcriber. Open the local address printed by Uvicorn.
echo Keep this window open. Press Ctrl+C to stop the server.
".venv\Scripts\python.exe" -B -m app.main
set "TRANSCRIBER_EXIT_CODE=%ERRORLEVEL%"
popd
exit /b %TRANSCRIBER_EXIT_CODE%
