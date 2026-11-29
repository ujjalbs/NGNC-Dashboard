@echo off
cd /d "%~dp0"
"%~dp0..\venv\Scripts\pyinstaller.exe" --noconfirm --onefile --windowed --name "NGNC-Dashboard-Desktop" --collect-all customtkinter "%~dp0ngnc_desktop.py"
echo Built executable at: "%~dp0dist\NGNC-Dashboard-Desktop.exe"
