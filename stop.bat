@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%SCRIPT_DIR%ops\stop-stack.ps1" %*
set "EXIT_CODE=%ERRORLEVEL%"
echo.
if %EXIT_CODE% neq 0 (
  echo Stop failed with exit code %EXIT_CODE%.
) else (
  echo Stop completed.
)
if /I "%~1"=="-pause" pause
exit /b %EXIT_CODE%
