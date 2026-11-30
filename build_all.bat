@echo off
cd /d "%~dp0"
set /p APP_VER=<"VERSION"
set "APP_VER=%APP_VER: =%"
echo ======================================================
echo  NGNC-Dashboard Unified Build (v%APP_VER%)
echo  Output Folder: "%~dp0builds\"
echo ======================================================
call "%~dp0desktop_app\build_desktop.bat"
if errorlevel 1 (
    echo Desktop build failed!
    exit /b 1
)
call "%~dp0android_app\build_android.bat"
if errorlevel 1 (
    echo Android build failed!
    exit /b 1
)
echo ======================================================
echo  All builds saved in: "%~dp0builds\"
dir /B "%~dp0builds\NGNC-Dashboard-*v%APP_VER%.*"
echo ======================================================
