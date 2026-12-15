@echo off
title Build Standalone WTBetty.exe for Friends
cd /d "%~dp0"

echo [WT Betty] Checking PyInstaller...
python -c "import PyInstaller" 2>nul
if errorlevel 1 (
    echo [WT Betty] Installing PyInstaller...
    python -m pip install pyinstaller
)

echo [WT Betty] Building dist\WTBetty\WTBetty.exe ...
python -m PyInstaller --noconfirm --clean --onedir --name WTBetty --icon=assets\icon.ico main.py
if errorlevel 1 (
    echo [WT Betty] Build failed!
    pause
    exit /b 1
)

echo [WT Betty] Copying config, static UI, icon assets, and pre-generated voice packs...
xcopy /E /I /Y assets dist\WTBetty\assets >nul
xcopy /E /I /Y config dist\WTBetty\config >nul
xcopy /E /I /Y static dist\WTBetty\static >nul
xcopy /E /I /Y voice_packs dist\WTBetty\voice_packs >nul

echo.
echo [WT Betty] DONE!
echo Zip the entire "dist\WTBetty" folder and send it to your friends.
echo They just unzip and double-click WTBetty.exe (no Python install needed!).
pause
