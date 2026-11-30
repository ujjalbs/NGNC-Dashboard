@echo off
cd /d "%~dp0"
set /p APP_VER=<"..\VERSION"
set "APP_VER=%APP_VER: =%"
if "%APP_VER%"=="" set "APP_VER=1.8.0"
set "OUT_NAME=NGNC-Dashboard-Desktop-v%APP_VER%"
set "REL_DIR=%~dp0..\releases\v%APP_VER%"
if not exist "%REL_DIR%" mkdir "%REL_DIR%"
"%~dp0..\venv\Scripts\pyinstaller.exe" --noconfirm --onefile --windowed --name "%OUT_NAME%" --add-data "server.crt;." --add-data "..\VERSION;." --collect-all customtkinter --collect-all webview --collect-all pythonnet --collect-all clr_loader "%~dp0ngnc_desktop.py"
copy /Y "%~dp0dist\%OUT_NAME%.exe" "%REL_DIR%\%OUT_NAME%.exe" >nul
echo Built versioned executable: "%~dp0dist\%OUT_NAME%.exe"
echo Copied release artifact: "%REL_DIR%\%OUT_NAME%.exe"
