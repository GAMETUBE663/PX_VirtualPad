@echo off
cd /d "%~dp0"
echo ============================================
echo  Building PX_VirtualPad.exe + PX_VirtualPad_Setup.exe
echo ============================================

python --version >nul 2>&1
if errorlevel 1 (
    echo.
    echo Python was not found.
    echo Install it from https://www.python.org/downloads/
    echo IMPORTANT: tick "Add Python to PATH" in the installer, then run this file again.
    pause
    exit /b 1
)

python -m pip install --upgrade pip pygame vgamepad pyinstaller pillow pystray
if errorlevel 1 goto fail

python -m PyInstaller --onefile --windowed --name PX_VirtualPad --icon px_icon.ico --collect-all vgamepad --collect-all pygame --hidden-import pystray._win32 px_virtualpad_v1.py
if errorlevel 1 goto fail

rem ---------- the virtual gamepad driver (ViGEmBus) comes inside the vgamepad package: copy it for the installer
if not exist vigem mkdir vigem
python -c "import importlib.util,os,shutil; d=os.path.dirname(importlib.util.find_spec('vgamepad').origin); shutil.copy(os.path.join(d,'win','vigem','install','x64','ViGEmBusSetup_x64.msi'),'vigem')"
if errorlevel 1 goto fail
if not exist setup_v1.iss (
    echo.
    echo setup_v1.iss is missing - put it in this folder next to the .bat file.
    goto fail
)

rem ---------- the Next / Next / Finish installer (needs Inno Setup, free)
set "ISCC="
for %%P in ("%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" "%ProgramFiles%\Inno Setup 6\ISCC.exe") do if exist %%P set "ISCC=%%~P"
if not defined ISCC (
    echo.
    echo Inno Setup was not found - trying to install it with winget...
    winget install --id JRSoftware.InnoSetup -e --silent --accept-package-agreements --accept-source-agreements
    for %%P in ("%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" "%ProgramFiles%\Inno Setup 6\ISCC.exe") do if exist %%P set "ISCC=%%~P"
)
if not defined ISCC (
    echo.
    echo Could not find Inno Setup. Install it from https://jrsoftware.org/isdl.php
    echo then run this file again. PX_VirtualPad.exe itself was built here: %~dp0dist\PX_VirtualPad.exe
    pause
    exit /b 1
)

"%ISCC%" /DMyAppVersion=1 setup_v1.iss
if errorlevel 1 goto fail

echo.
echo ============================================
echo  Done!
echo  Installer to upload to GitHub:
echo  %~dp0installer_output\PX_VirtualPad_Setup.exe
echo ============================================
pause
exit /b 0

:fail
echo.
echo Build failed. Copy the error above and send it to me.
pause
exit /b 1
