@echo off
cd /d "%~dp0"
set /p APP_VER=<"..\VERSION"
set "APP_VER=%APP_VER: =%"
if "%APP_VER%"=="" set "APP_VER=1.8.2"
set "BUILDS_DIR=%~dp0..\builds"
if not exist "%BUILDS_DIR%" mkdir "%BUILDS_DIR%"
call "%~dp0gradlew.bat" assembleDebug --no-daemon
if errorlevel 1 exit /b 1
set "SRC_APK=%~dp0app\build\outputs\apk\debug\app-debug.apk"
set "OUT_APK=%BUILDS_DIR%\NGNC-Dashboard-Android-v%APP_VER%.apk"
copy /Y "%SRC_APK%" "%OUT_APK%" >nul
echo Built Android APK: "%OUT_APK%"
