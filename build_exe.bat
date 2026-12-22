@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0pc"
set "APPNAME=老张的屏幕拓展工具"

set "PY=py -3.14"
%PY% -c "import aiohttp, mss, PIL, qrcode, zeroconf, PyInstaller" >nul 2>nul
if errorlevel 1 (
    echo [屏幕拓展] 安装打包依赖...
    %PY% -m pip install -r requirements.txt pyinstaller
    if errorlevel 1 (
        echo [错误] 依赖安装失败，请确认 Python 3.14（含 tkinter）可用。
        pause
        exit /b 1
    )
)

rem adb 三件套：优先用 ANDROID_HOME，其次用本机测过的默认路径
set "ADB_DIR=%ANDROID_HOME%\platform-tools"
if not exist "%ADB_DIR%\adb.exe" set "ADB_DIR=C:\Users\Administrator\AndroidDev\sdk\platform-tools"

set "ADB_ARGS="
if exist "%ADB_DIR%\adb.exe" (
    set "ADB_ARGS=--add-binary "%ADB_DIR%\adb.exe;adb" --add-binary "%ADB_DIR%\AdbWinApi.dll;adb" --add-binary "%ADB_DIR%\AdbWinUsbApi.dll;adb""
) else (
    echo [警告] 未找到 adb，exe 将不内嵌 adb；USB 隧道会回退到系统 PATH 中的 adb。
)

%PY% -m PyInstaller --noconfirm --clean --onefile --windowed --name "%APPNAME%" ^
    --icon assets/icon.ico --version-file version_info.txt ^
    --add-data "web;web" --add-data "assets;assets" --add-data "drivers;drivers" ^
    %ADB_ARGS% ^
    --collect-submodules zeroconf --collect-submodules ifaddr ^
    --exclude-module numpy --exclude-module pytest --exclude-module unittest ^
    app.py
if errorlevel 1 (
    echo [错误] 打包失败。
    pause
    exit /b 1
)

if not exist "%~dp0..\dist" mkdir "%~dp0..\dist"
copy /y "dist\%APPNAME%.exe" "%~dp0..\dist\%APPNAME%.exe" >nul
echo.
echo 打包完成: %~dp0..\dist\%APPNAME%.exe
endlocal
