@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%SCRIPT_DIR%ops\start-stack.ps1"
set "EXIT_CODE=%ERRORLEVEL%"
echo.
if %EXIT_CODE% neq 0 (
  echo Start failed with exit code %EXIT_CODE%.
) else (
  echo Start completed.
)
if /I "%~1"=="-pause" pause
exit /b %EXIT_CODE%
