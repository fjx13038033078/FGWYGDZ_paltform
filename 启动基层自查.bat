@echo off
setlocal EnableExtensions
cd /d "%~dp0"

rem 已有 Python 3.12 及以上就直接用。没有，或版本更低，则安装 Python 3.14.11。
set "PY_VER=3.14.11"
set "PY_ROOT=%LocalAppData%\Programs\Python\Python314"
set "VETO_PYTHON="

call :find_python
if defined VETO_PYTHON goto launch

echo 本机没有 Python 3.12 或更高版本，正在从 Python 官网下载并安装 Python %PY_VER%……
echo 安装大约需要一两分钟，请不要关闭本窗口。
call :install_python
call :find_python
if defined VETO_PYTHON goto launch

echo.
echo Python 安装失败。请确认这台电脑可以打开 python.org，然后重新双击本文件。
pause
exit /b 1

:launch
"%VETO_PYTHON%" -u launch.py
if errorlevel 1 pause
endlocal
exit /b 0

:find_python
set "VETO_PYTHON="
call :try_python "%PY_ROOT%\python.exe"
if defined VETO_PYTHON exit /b 0
call :try_python "%LocalAppData%\Programs\Python\Python313\python.exe"
if defined VETO_PYTHON exit /b 0
call :try_python "%LocalAppData%\Programs\Python\Python312\python.exe"
if defined VETO_PYTHON exit /b 0
call :try_python "%ProgramFiles%\Python314\python.exe"
if defined VETO_PYTHON exit /b 0
call :try_python "%ProgramFiles%\Python313\python.exe"
if defined VETO_PYTHON exit /b 0
call :try_python "%ProgramFiles%\Python312\python.exe"
if defined VETO_PYTHON exit /b 0
call :try_python "D:\anaconda3\python.exe"
if defined VETO_PYTHON exit /b 0
where py >nul 2>&1
if not errorlevel 1 (
  for /f "delims=" %%I in ('py -3 -c "import sys; print(sys.executable)" 2^>nul') do (
    call :try_python "%%I"
    if defined VETO_PYTHON exit /b 0
  )
)
where python >nul 2>&1
if not errorlevel 1 (
  for /f "delims=" %%I in ('where python 2^>nul') do (
    call :try_python "%%I"
    if defined VETO_PYTHON exit /b 0
  )
)
exit /b 0

:try_python
if not exist "%~1" exit /b 0
echo "%~1"| findstr /I /C:"\WindowsApps\" >nul && exit /b 0
"%~1" -c "import sys; raise SystemExit(0 if sys.version_info>=(3,12) else 1)" >nul 2>&1
if errorlevel 1 exit /b 0
set "VETO_PYTHON=%~1"
exit /b 0

:install_python
set "WIN_ARCH=%PROCESSOR_ARCHITECTURE%"
if defined PROCESSOR_ARCHITEW6432 set "WIN_ARCH=%PROCESSOR_ARCHITEW6432%"
set "PY_FILE=python-%PY_VER%.exe"
if /I "%WIN_ARCH%"=="AMD64" set "PY_FILE=python-%PY_VER%-amd64.exe"
if /I "%WIN_ARCH%"=="ARM64" set "PY_FILE=python-%PY_VER%-arm64.exe"
set "PY_URL=https://www.python.org/ftp/python/%PY_VER%/%PY_FILE%"
set "PY_SETUP=%TEMP%\%PY_FILE%"
if exist "%PY_SETUP%" del /f /q "%PY_SETUP%"

where curl.exe >nul 2>&1
if not errorlevel 1 (
  curl.exe -L --fail --retry 3 --retry-delay 2 -o "%PY_SETUP%" "%PY_URL%"
) else (
  powershell -NoProfile -ExecutionPolicy Bypass -Command "try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -Uri '%PY_URL%' -OutFile '%PY_SETUP%' -UseBasicParsing; exit 0 } catch { Write-Host $_.Exception.Message; exit 1 }"
)
if errorlevel 1 exit /b 1
if not exist "%PY_SETUP%" exit /b 1
for %%A in ("%PY_SETUP%") do set "PY_SIZE=%%~zA"
if %PY_SIZE% LSS 10000000 (
  echo 安装包下载不完整。
  exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -Command "Unblock-File -LiteralPath '%PY_SETUP%'" >nul 2>&1
echo 正在安装到 %PY_ROOT% ……
"%PY_SETUP%" /quiet InstallAllUsers=0 PrependPath=1 Include_pip=1 Include_launcher=1 Include_test=0 Include_doc=0 Shortcuts=0 AssociateFiles=0 CompileAll=0 TargetDir="%PY_ROOT%"
if exist "%PY_ROOT%\python.exe" exit /b 0
exit /b 1
