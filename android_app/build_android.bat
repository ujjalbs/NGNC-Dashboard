@echo off
cd /d "%~dp0"
set /p APP_VER=<"..\VERSION"
set "APP_VER=%APP_VER: =%"
if "%APP_VER%"=="" set "APP_VER=1.8.0"
set "REL_DIR=%~dp0..\releases\v%APP_VER%"
if not exist "%REL_DIR%" mkdir "%REL_DIR%"
call "%~dp0gradlew.bat" assembleDebug --no-daemon
if errorlevel 1 exit /b 1
set "SRC_APK=%~dp0app\build\outputs\apk\debug\app-debug.apk"
set "VER_APK=%~dp0app\build\outputs\apk\debug\NGNC-Dashboard-Android-v%APP_VER%.apk"
copy /Y "%SRC_APK%" "%VER_APK%" >nul
copy /Y "%SRC_APK%" "%REL_DIR%\NGNC-Dashboard-Android-v%APP_VER%.apk" >nul
echo Built versioned APK: "%VER_APK%"
echo Copied release artifact: "%REL_DIR%\NGNC-Dashboard-Android-v%APP_VER%.apk"
