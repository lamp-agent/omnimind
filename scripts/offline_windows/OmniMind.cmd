@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
where.exe py.exe >nul 2>&1
if errorlevel 1 (
    python.exe -I -B -X utf8 "run.py" %*
) else (
    py.exe -3.12 -I -B -X utf8 "run.py" %*
)
set "STATUS=%ERRORLEVEL%"
popd
if "%~1"=="" if not "%STATUS%"=="0" (
    echo See README.txt. This package needs 64-bit Python 3.12 on Windows.
    pause
)
exit /b %STATUS%
