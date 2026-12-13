@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
py -3.12 -I -c "import sys" >nul 2>nul
if errorlevel 1 goto portable
py -3.12 -E -s -B -m installer %*
set "result=%errorlevel%"
goto finish

:portable
echo Descargando Python 3.12.16 temporal para el asistente...
set "runtime=%TEMP%\voxmancer-%RANDOM%-%RANDOM%-%RANDOM%"
mkdir "%runtime%" || exit /b 1
set "result=1"
curl.exe -fsSL --proto "=https" --max-time 300 -o "%runtime%\python.tar.gz" "https://github.com/astral-sh/python-build-standalone/releases/download/20261201/cpython-3.12.16%%2B20261201-x86_64-pc-windows-msvc-install_only_stripped.tar.gz" || goto cleanup
powershell.exe -NoProfile -NonInteractive -Command "$ErrorActionPreference='Stop'; if ((Get-FileHash -LiteralPath (Join-Path $env:runtime 'python.tar.gz') -Algorithm SHA256).Hash -ne '952f83b16f7e8023bac5e1c48dba9e4c1b9a14d63341eb5433c05869093acb97') { throw 'Python SHA256 mismatch' }" || goto cleanup
tar.exe -xzf "%runtime%\python.tar.gz" -C "%runtime%" || goto cleanup
"%runtime%\python\python.exe" -E -s -B -m installer %*
set "result=%errorlevel%"
:cleanup
rmdir /s /q "%runtime%"
:finish
popd
if not "%result%"=="0" if "%~1"=="" pause
exit /b %result%
