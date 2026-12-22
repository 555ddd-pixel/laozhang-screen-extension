@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

rem 优先启动已打包的桌面程序（原生窗口，免装 Python）
if exist "%~dp0dist\老张的屏幕拓展工具.exe" (
    start "" "%~dp0dist\老张的屏幕拓展工具.exe" %*
    exit /b 0
)

cd /d "%~dp0pc"

rem 首次运行自动安装依赖
python -c "import aiohttp, mss, PIL, qrcode" 2>nul
if errorlevel 1 (
    echo [屏幕拓展] 首次运行，正在安装依赖 aiohttp mss Pillow qrcode ...
    python -m pip install -r requirements.txt
    if errorlevel 1 (
        echo.
        echo [错误] 依赖安装失败。请确认已安装 Python 3.9+ 并加入 PATH。
        pause
        exit /b 1
    )
)

rem 未打包时回退到源码启动：有 tkinter 弹桌面窗口，没有则打开本机网页控制台
python server.py --open-panel %*
if errorlevel 1 pause
endlocal
