#!/usr/bin/env bash
# macOS / Linux 启动脚本（Linux 下输入注入需自行安装 pynput）
set -e
cd "$(dirname "$0")/pc"
python3 -c "import aiohttp, mss, PIL, qrcode" 2>/dev/null || python3 -m pip install -r requirements.txt
exec python3 server.py --open-panel "$@"
