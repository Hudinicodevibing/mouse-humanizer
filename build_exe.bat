@echo off
setlocal EnableExtensions EnableDelayedExpansion

echo ============================================================
echo   MouseHumanizer v1.0 - Automated Windows 11 Build Pipeline
echo ============================================================
echo.

cd /d "%~dp0"

:: Resolve Python interpreter (prefer local .venv if available)
if exist ".venv\Scripts\python.exe" (
    set "PYTHON_EXE=.venv\Scripts\python.exe"
) else (
    set "PYTHON_EXE=python"
)

echo [1/3] Checking Python environment...
"%PYTHON_EXE%" --version
if errorlevel 1 (
    echo [ERROR] Python 3.11+ was not found. Install Python or activate your venv.
    goto :error
)

if not exist "assets\app_icon.ico" (
    echo [ERROR] Missing assets\app_icon.ico!
    goto :error
)

echo.
echo [2/3] Cleaning previous build artifacts...
if exist "build" rmdir /s /q "build"
if exist "dist\MouseHumanizer" rmdir /s /q "dist\MouseHumanizer"

echo.
echo [3/3] Building standalone Windows bundle via PyInstaller (--onedir)...
"%PYTHON_EXE%" -m PyInstaller ^
    --noconsole ^
    --onedir ^
    --clean ^
    --noconfirm ^
    --name "MouseHumanizer" ^
    --icon="assets/app_icon.ico" ^
    --add-data "assets;assets" ^
    --collect-all customtkinter ^
    --hidden-import pynput.keyboard._win32 ^
    --hidden-import pynput.mouse._win32 ^
    main.py

if errorlevel 1 (
    echo.
    echo [ERROR] PyInstaller build failed!
    goto :error
)

echo.
echo [SUCCESS] PyInstaller bundle ready at: dist\MouseHumanizer\MouseHumanizer.exe

:: Optional automatic Inno Setup compilation if ISCC.exe is installed
set "ISCC_EXE="
where iscc >nul 2>&1
if not errorlevel 1 (
    for /f "delims=" %%I in ('where iscc') do set "ISCC_EXE=%%I"
)
if not defined ISCC_EXE (
    if exist "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" set "ISCC_EXE=C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
)
if not defined ISCC_EXE (
    if exist "C:\Program Files\Inno Setup 6\ISCC.exe" set "ISCC_EXE=C:\Program Files\Inno Setup 6\ISCC.exe"
)
if not defined ISCC_EXE (
    if exist "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" set "ISCC_EXE=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
)

if defined ISCC_EXE (
    echo.
    echo [OPTIONAL] Found Inno Setup Compiler: "!ISCC_EXE!"
    echo Compiling Windows 11 Installer: dist\MouseHumanizer_Setup_v1.0.exe ...
    "!ISCC_EXE!" "installer.iss"
    if not errorlevel 1 (
        echo [SUCCESS] Installer generated at: dist\MouseHumanizer_Setup_v1.0.exe
    ) else (
        echo [WARNING] Inno Setup compilation returned a non-zero exit code.
    )
) else (
    echo.
    echo [INFO] Inno Setup 6 ^(ISCC.exe^) not found on PATH.
    echo        Open installer.iss in Inno Setup Compiler or run:
    echo        "C:\Program Files ^(x86^)\Inno Setup 6\ISCC.exe" installer.iss
)

echo.
echo Build pipeline finished successfully.
if /i "%~1" NEQ "--nopause" pause
exit /b 0

:error
echo.
echo Build pipeline aborted with errors.
if /i "%~1" NEQ "--nopause" pause
exit /b 1
